import json
import logging
import os
import statistics
import sys
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import Boolean, Float, ForeignKey, Integer, String, Text, delete, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from starlette.exceptions import HTTPException as StarletteHTTPException

try:
    from analyze import analyze_dataframe, analyze_field  # Railway: backend/ is root
except ImportError:
    from backend.analyze import analyze_dataframe, analyze_field  # local: run from project root

try:
    from connectors.security_onion import SecurityOnionConnector, SecurityOnionError
except ModuleNotFoundError as exc:
    if exc.name != "connectors":
        raise
    from backend.connectors.security_onion import SecurityOnionConnector, SecurityOnionError

def get_app_data_dir() -> Path:
    if os.name == "nt":
        app_data = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        data_dir = app_data / "DimSense"
    else:  # Mac/Linux for future
        data_dir = Path.home() / ".dimsense"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def get_db_path() -> Path:
    return get_app_data_dir() / "dimsense.db"


BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = get_app_data_dir() / "uploads"

if getattr(sys, "frozen", False):
    # PyInstaller --onefile extracts bundled data under sys._MEIPASS at
    # runtime; main.py no longer sits next to frontend/ on disk once frozen.
    FRONTEND_DIST = Path(sys._MEIPASS) / "frontend" / "dist"
else:
    FRONTEND_DIST = BASE_DIR.parent / "frontend" / "dist"

SESSION_TTL_SECONDS = 60 * 60
WINDOW_SIZE = 8192
ROLLING_WINDOW = 20
ROLLING_MIN_PERIODS = 5
TOP_N_SURROGATE = 10
ANOMALY_FLAG_THRESHOLD = 10
MAX_UPLOAD_ROWS = 500_000

LOCAL_TENANT_ID = "local"
LOCAL_CONNECTOR_ID = "local"

logger = logging.getLogger("dimsense")

sessions: dict[str, dict] = {}


class Base(DeclarativeBase):
    pass


class RetainedField(Base):
    __tablename__ = "retained_fields"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(Text, nullable=False)
    connector_id: Mapped[str] = mapped_column(Text, nullable=False)
    field_name: Mapped[str] = mapped_column(Text, nullable=False)
    n_nonempty: Mapped[int] = mapped_column(Integer, nullable=False)
    n_unique: Mapped[int] = mapped_column(Integer, nullable=False)
    n_max: Mapped[int] = mapped_column(Integer, nullable=False)
    total_records: Mapped[int] = mapped_column(Integer, nullable=False)
    passed_filter: Mapped[bool] = mapped_column(Boolean, nullable=False)
    algorithm_recommended: Mapped[bool] = mapped_column(Boolean, nullable=False)
    user_selected: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    confirmed_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    computed_at: Mapped[str] = mapped_column(Text, nullable=False)
    plain_english_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class AnalysisWindow(Base):
    __tablename__ = "analysis_windows"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(Text, nullable=False)
    connector_id: Mapped[str] = mapped_column(Text, nullable=False)
    window_start: Mapped[str] = mapped_column(Text, nullable=False)
    window_end: Mapped[str] = mapped_column(Text, nullable=False)
    event_count: Mapped[int] = mapped_column(Integer, nullable=False)
    event_rate_per_hour: Mapped[float] = mapped_column(Float, nullable=False)
    anomaly_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_flagged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)


class WindowFieldStat(Base):
    __tablename__ = "window_field_stats"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    window_id: Mapped[int] = mapped_column(ForeignKey("analysis_windows.id"), nullable=False)
    tenant_id: Mapped[str] = mapped_column(Text, nullable=False)
    field_name: Mapped[str] = mapped_column(Text, nullable=False)
    n_unique: Mapped[int] = mapped_column(Integer, nullable=False)
    n_max: Mapped[int] = mapped_column(Integer, nullable=False)
    n_unique_baseline_median: Mapped[float | None] = mapped_column(Float, nullable=True)
    n_unique_sigma_surrogate: Mapped[float | None] = mapped_column(Float, nullable=True)
    n_max_baseline_median: Mapped[float | None] = mapped_column(Float, nullable=True)
    n_max_sigma_surrogate: Mapped[float | None] = mapped_column(Float, nullable=True)
    n_unique_anomalous: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    n_max_anomalous: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)


class AnomalyAlert(Base):
    __tablename__ = "anomaly_alerts"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(Text, nullable=False)
    window_id: Mapped[int] = mapped_column(ForeignKey("analysis_windows.id"), nullable=False)
    severity: Mapped[str] = mapped_column(Text, nullable=False)
    anomaly_score: Mapped[int] = mapped_column(Integer, nullable=False)
    interpretation_text: Mapped[str] = mapped_column(Text, nullable=False)
    spiked_metrics: Mapped[str | None] = mapped_column(Text, nullable=True)
    acknowledged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    acknowledged_at: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(Text, nullable=False)


DB_PATH = get_db_path()
engine = create_async_engine(f"sqlite+aiosqlite:///{DB_PATH.as_posix()}")
async_session = async_sessionmaker(engine, expire_on_commit=False)


def _severity_for_score(score: int) -> str:
    if score >= 20:
        return "critical"
    if score >= 15:
        return "high"
    return "medium"


def _purge_expired_sessions() -> None:
    now = time.time()
    expired = [sid for sid, s in sessions.items() if now - s["created_at"] > SESSION_TTL_SECONDS]
    for sid in expired:
        session = sessions.pop(sid)
        csv_path = session.get("csv_path")
        if csv_path and Path(csv_path).exists():
            Path(csv_path).unlink(missing_ok=True)


def _get_session(session_id: str) -> dict:
    _purge_expired_sessions()
    session = sessions.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found or has expired")
    return session


@asynccontextmanager
async def lifespan(app: FastAPI):
    UPLOAD_DIR.mkdir(exist_ok=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield


app = FastAPI(title="DimSense API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def log_requests(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    duration_ms = (time.perf_counter() - start) * 1000
    timestamp = datetime.now(timezone.utc).isoformat()
    print(f"[{timestamp}] {request.method} {request.url.path} -> {response.status_code} ({duration_ms:.1f}ms)")
    return response


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    messages = "; ".join(
        f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()
    )
    return JSONResponse(status_code=422, content={"error": f"Invalid request: {messages}"})


@app.exception_handler(SecurityOnionError)
async def security_onion_error_handler(request: Request, exc: SecurityOnionError):
    return JSONResponse(status_code=exc.status_code, content={"error": exc.message})


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    return JSONResponse(status_code=500, content={"error": f"Internal server error: {exc}"})


class ConfirmFieldsRequest(BaseModel):
    selected_fields: list[str]


class SOConnectionRequest(BaseModel):
    host: str = Field(..., min_length=1, description="Security Onion Elasticsearch host, e.g. 192.168.1.100")
    port: int = Field(9200, ge=1, le=65535)
    username: str
    password: str
    verify_ssl: bool = False


class SOPreviewFieldsRequest(SOConnectionRequest):
    index_pattern: str = Field(..., min_length=1, description="e.g. logs-zeek.conn-*")
    sample_size: int = Field(1000, ge=1, le=10_000)


class SOQueryRequest(SOConnectionRequest):
    index_pattern: str = Field(..., min_length=1, description="e.g. logs-zeek.conn-*")
    start_time: str = Field(..., description="ISO 8601, e.g. 2024-01-01T00:00:00 (UTC if no offset given)")
    end_time: str = Field(..., description="ISO 8601, e.g. 2024-01-02T00:00:00 (UTC if no offset given)")
    max_rows: int = Field(100_000, ge=1, le=MAX_UPLOAD_ROWS)
    time_field: str = Field("@timestamp", min_length=1)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/upload-csv")
async def upload_csv(file: UploadFile = File(...)):
    _purge_expired_sessions()

    contents = await file.read()
    if not contents:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")

    session_id = str(uuid.uuid4())
    csv_path = UPLOAD_DIR / f"{session_id}.csv"
    csv_path.write_bytes(contents)

    try:
        df = pd.read_csv(csv_path, dtype=str, na_filter=False)
    except Exception as exc:
        csv_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=f"Could not parse CSV: {exc}")

    if len(df.columns) == 0:
        csv_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="CSV has no columns")

    row_count = len(df)
    if row_count > MAX_UPLOAD_ROWS:
        csv_path.unlink(missing_ok=True)
        del df
        raise HTTPException(
            status_code=413,
            detail=(
                f"File too large. Maximum {MAX_UPLOAD_ROWS:,} rows supported. "
                f"Your file has {row_count:,} rows. For larger datasets use the desktop app."
            ),
        )

    sessions[session_id] = {
        "created_at": time.time(),
        "csv_path": str(csv_path),
        "df": df,
        "analysis": None,
        "confirmed_fields": None,
    }

    return {
        "session_id": session_id,
        "row_count": len(df),
        "field_count": len(df.columns),
        "preview": df.head(5).to_dict(orient="records"),
    }


@app.post("/analyze/{session_id}")
async def analyze(session_id: str):
    session = _get_session(session_id)
    df = session["df"]
    total_records = len(df)

    # Revised MIT formula: per-field stats (incl. n1 / max_val), the three
    # retention filters, primary key detection and timestamp selection.
    fields = analyze_dataframe(df)

    session["analysis"] = fields

    computed_at = datetime.now(timezone.utc).isoformat()
    async with async_session() as db:
        await db.execute(
            delete(RetainedField).where(
                RetainedField.tenant_id == LOCAL_TENANT_ID,
                RetainedField.connector_id == LOCAL_CONNECTOR_ID,
            )
        )
        db.add_all(
            RetainedField(
                tenant_id=LOCAL_TENANT_ID,
                connector_id=LOCAL_CONNECTOR_ID,
                field_name=f["field_name"],
                n_nonempty=f["n_nonempty"],
                n_unique=f["n_unique"],
                n_max=f["n_max"],
                total_records=f["total_records"],
                passed_filter=f["passed_filter"],
                algorithm_recommended=f["algorithm_recommended"],
                user_selected=None,
                confirmed_at=None,
                computed_at=computed_at,
                plain_english_reason=f["plain_english_reason"],
            )
            for f in fields
        )
        await db.commit()

    csv_path = session.get("csv_path")
    if csv_path and Path(csv_path).exists():
        Path(csv_path).unlink(missing_ok=True)
    session["csv_path"] = None

    return {
        "session_id": session_id,
        "total_records": total_records,
        "total_fields": len(df.columns),
        "fields": fields,
    }


def _quantile_baseline_series(values: pd.Series, metric_name: str = "metric") -> tuple[pd.Series, pd.Series, pd.Series]:
    """Robust baseline for heavy-tailed telemetry: median as center, and the
    median of the top 10 prior values (sigma_surrogate) as a stand-in for
    spread. A window is anomalous when its value exceeds sigma_surrogate —
    genuinely unusual rather than just a busy period. Baseline is built from
    the prior ROLLING_WINDOW windows only (current window excluded) so a
    spike can't inflate its own baseline. Scoring starts once 5 windows total
    have been observed, i.e. 4 prior windows.
    """
    n = len(values)
    baseline_median = [float("nan")] * n
    sigma_surrogate = [float("nan")] * n
    anomalous = [False] * n

    for i in range(n):
        prior = values.iloc[max(0, i - ROLLING_WINDOW):i].tolist()
        if len(prior) < ROLLING_MIN_PERIODS - 1:
            continue
        if len(set(prior)) <= 1:
            logger.warning(
                "Skipping anomaly scoring for %s at window %d: prior baseline values are all zero/identical",
                metric_name, i,
            )
            continue

        top_n = sorted(prior, reverse=True)[:TOP_N_SURROGATE]
        surrogate = statistics.median(top_n)

        baseline_median[i] = statistics.median(prior)
        sigma_surrogate[i] = surrogate
        anomalous[i] = values.iloc[i] > surrogate

    return (
        pd.Series(baseline_median, index=values.index, dtype="float64"),
        pd.Series(sigma_surrogate, index=values.index, dtype="float64"),
        pd.Series(anomalous, index=values.index, dtype="bool"),
    )


def _top_value(series: pd.Series) -> tuple[str | None, int]:
    nonempty = series[series != ""]
    if len(nonempty) == 0:
        return None, 0
    counts = nonempty.value_counts()
    return str(counts.idxmax()), int(counts.max())


FIELD_LABELS = {
    "SrcIP": "source IP",
    "DstIP": "destination IP",
    "DstPort": "destination port",
    "SrcPort": "source port",
    "EventType": "event type",
    "BytesSent": "bytes sent",
    "BytesReceived": "bytes received",
    "SrcProcName": "source process name",
    "SrcProcCmdLine": "source process command line",
    "SrcProcUser": "source process user",
    "TgtProcName": "target process name",
    "TgtProcPID": "target process PID",
    "AgentName": "agent",
    "AgentID": "agent ID",
    "SiteName": "site",
    "GroupName": "group",
    "OSType": "OS type",
    "OSVersion": "OS version",
    "UserName": "user",
    "UserSID": "user SID",
    "LogonType": "logon type",
    "DNSDomain": "DNS domain",
    "DNSResponseIP": "DNS response IP",
    "FilePath": "file path",
    "FileExtension": "file extension",
    "RegistryKeyPath": "registry key path",
    "ThreatName": "threat name",
    "IndicatorCategory": "indicator category",
}


def _field_label(field_name: str) -> str:
    return FIELD_LABELS.get(field_name, field_name)


def _human_time_range(start: pd.Timestamp, end: pd.Timestamp) -> str:
    if start.date() == end.date():
        return f"{start.strftime('%B %d, %Y')} between {start.strftime('%H:%M')} and {end.strftime('%H:%M')} UTC"
    return f"{start.strftime('%B %d, %Y %H:%M')} UTC to {end.strftime('%B %d, %Y %H:%M')} UTC"


def _field_observation(
    field_name: str,
    top_value: str | None,
    top_value_pct: float,
    baseline_pct: float,
    n_unique: int,
    baseline_n_unique: float,
    n_max_anomalous: bool,
) -> str:
    label = _field_label(field_name)
    if top_value is None:
        return f"{label} had no populated values in this window"
    if n_max_anomalous:
        return (
            f"{label} {top_value} accounted for {top_value_pct}% of observed events in this window, "
            f"compared to a typical peak baseline of {round(baseline_pct, 1)}%"
        )
    return (
        f"{label} broadened to {n_unique} distinct values in this window (typical baseline ~"
        f"{baseline_n_unique:.0f}), though the most common value {top_value} still only accounted for "
        f"{top_value_pct}% of events"
    )


def _pattern_clause(event_rate_spiked: bool, n_max_spiked: bool, n_unique_spiked: bool, rate_multiplier: float) -> str:
    if event_rate_spiked and n_max_spiked and n_unique_spiked:
        return (
            f"this pattern is consistent with coordinated activity across multiple dimensions "
            f"simultaneously — event volume rose to {rate_multiplier}x the typical rate while activity "
            f"both concentrated around dominant entities and broadened across more sources, consistent "
            f"with command-and-control callbacks or coordinated lateral movement"
        )
    if n_max_spiked and not n_unique_spiked:
        return (
            "this pattern is consistent with concentrated activity, where a small number of entities "
            "account for a disproportionate share of activity while overall participation stayed normal "
            "— potentially beaconing, focused reconnaissance, or abuse of a specific account or host"
        )
    if n_unique_spiked and not n_max_spiked:
        return (
            "this pattern is consistent with broad participation across more distinct entities than "
            "normal without a single dominant entity — potentially scanning activity, worm-like spread, "
            "or a coordinated callback from multiple infected hosts"
        )
    if event_rate_spiked and not n_max_spiked and not n_unique_spiked:
        return (
            f"this pattern is consistent with a volume spike without a distributional shift — event "
            f"volume rose to {rate_multiplier}x the typical rate but concentration and diversity stayed "
            f"normal, potentially a scheduled batch job, backup process, or benign workload spike"
        )
    if n_max_spiked and not event_rate_spiked:
        return (
            "this pattern is consistent with quiet, low-and-slow concentration designed to avoid "
            "volume-based detection"
        )
    return "this pattern combines multiple anomalous dimensional metrics that don't fit a single category"


def _build_interpretation(
    window_start_ts: pd.Timestamp,
    window_end_ts: pd.Timestamp,
    window_start_iso: str,
    window_end_iso: str,
    contributing_field_stats: list[dict],
    baseline_pct_by_field: dict[str, float],
    baseline_nunique_by_field: dict[str, float],
    event_rate_spiked: bool,
    n_max_spiked: bool,
    n_unique_spiked: bool,
    rate_multiplier: float,
) -> str:
    time_range = _human_time_range(window_start_ts, window_end_ts)

    def _severity(fs: dict) -> float:
        ratios = []
        for value_key, surrogate_key, anomalous_key in (
            ("n_unique", "n_unique_sigma_surrogate", "n_unique_anomalous"),
            ("n_max", "n_max_sigma_surrogate", "n_max_anomalous"),
        ):
            surrogate = fs.get(surrogate_key)
            if fs.get(anomalous_key) and surrogate:
                ratios.append((fs[value_key] - surrogate) / surrogate)
        return max(ratios) if ratios else 0.0

    ranked = sorted(contributing_field_stats, key=_severity, reverse=True)
    sentences = []
    for fs in ranked[:2]:
        field_name = fs["field_name"]
        sentence = _field_observation(
            field_name,
            fs.get("top_value"),
            fs.get("top_value_pct"),
            baseline_pct_by_field.get(field_name, 0.0),
            fs["n_unique"],
            baseline_nunique_by_field.get(field_name, 0),
            fs["n_max_anomalous"],
        )
        sentences.append(sentence[0].upper() + sentence[1:] + ".")
    observation_text = " ".join(sentences)

    pattern_clause = _pattern_clause(event_rate_spiked, n_max_spiked, n_unique_spiked, rate_multiplier)

    return (
        f"During {time_range}, {observation_text} {pattern_clause[0].upper()}{pattern_clause[1:]}. "
        f"Verify with your team whether any scheduled task, software deployment, or authorized "
        f"maintenance explains this activity between {window_start_iso} and {window_end_iso}. If no "
        f"expected activity accounts for this pattern, treat as a potential incident and initiate your "
        f"IR process per your organization's SOPs."
    )


@app.post("/confirm-fields/{session_id}")
async def confirm_fields(session_id: str, body: ConfirmFieldsRequest):
    session = _get_session(session_id)
    if session.get("analysis") is None:
        raise HTTPException(status_code=400, detail="Run /analyze on this session before confirming fields")

    selected_fields = body.selected_fields
    if not selected_fields:
        raise HTTPException(status_code=400, detail="selected_fields must not be empty")

    df = session["df"]
    unknown = [f for f in selected_fields if f not in df.columns]
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown field(s): {', '.join(unknown)}")
    if "EventTime" not in df.columns:
        raise HTTPException(status_code=400, detail="CSV has no EventTime column required for windowing")

    try:
        event_time = pd.to_datetime(df["EventTime"])
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Could not parse EventTime column: {exc}")

    ordered = df.assign(_event_time=event_time).sort_values("_event_time").reset_index(drop=True)
    total_records = len(ordered)
    total_windows = total_records // WINDOW_SIZE

    if total_windows == 0:
        raise HTTPException(
            status_code=400,
            detail=f"Not enough records ({total_records}) to form a single window of {WINDOW_SIZE}",
        )

    window_meta = []
    field_unique_series: dict[str, list[int]] = {f: [] for f in selected_fields}
    field_max_series: dict[str, list[int]] = {f: [] for f in selected_fields}
    event_rate_values = []

    for w in range(total_windows):
        start = w * WINDOW_SIZE
        end = start + WINDOW_SIZE
        chunk = ordered.iloc[start:end]
        window_start = chunk["_event_time"].iloc[0]
        window_end = chunk["_event_time"].iloc[-1]

        duration_hours = max((window_end - window_start).total_seconds() / 3600, 1e-9)
        event_rate = WINDOW_SIZE / duration_hours

        window_meta.append({
            "window_index": w,
            "window_start_ts": window_start,
            "window_end_ts": window_end,
            "window_start": window_start.isoformat(),
            "window_end": window_end.isoformat(),
            "event_rate_per_hour": event_rate,
        })
        event_rate_values.append(event_rate)

        for field_name in selected_fields:
            _, n_unique, n_max = analyze_field(chunk[field_name])
            field_unique_series[field_name].append(n_unique)
            field_max_series[field_name].append(n_max)

    event_rate_baseline_median, event_rate_sigma_surrogate, event_rate_anomalous = _quantile_baseline_series(
        pd.Series(event_rate_values), "event_rate"
    )

    field_unique_baseline_median = {}
    field_unique_sigma_surrogate = {}
    field_unique_anomalous = {}
    field_max_baseline_median = {}
    field_max_sigma_surrogate = {}
    field_max_anomalous = {}
    for field_name in selected_fields:
        u_median, u_surrogate, u_anom = _quantile_baseline_series(
            pd.Series(field_unique_series[field_name]), f"{field_name}.n_unique"
        )
        field_unique_baseline_median[field_name] = u_median
        field_unique_sigma_surrogate[field_name] = u_surrogate
        field_unique_anomalous[field_name] = u_anom

        m_median, m_surrogate, m_anom = _quantile_baseline_series(
            pd.Series(field_max_series[field_name]), f"{field_name}.n_max"
        )
        field_max_baseline_median[field_name] = m_median
        field_max_sigma_surrogate[field_name] = m_surrogate
        field_max_anomalous[field_name] = m_anom

    windows = []
    flagged_indices = []
    window_spike_flags = {}
    for w in range(total_windows):
        field_stats = []
        n_max_spiked = False
        n_unique_spiked = False
        anomaly_score = int(bool(event_rate_anomalous.iloc[w]))

        for field_name in selected_fields:
            u_anom = bool(field_unique_anomalous[field_name].iloc[w])
            m_anom = bool(field_max_anomalous[field_name].iloc[w])
            anomaly_score += int(u_anom) + int(m_anom)
            n_unique_spiked = n_unique_spiked or u_anom
            n_max_spiked = n_max_spiked or m_anom

            u_baseline = field_unique_baseline_median[field_name].iloc[w]
            u_surrogate = field_unique_sigma_surrogate[field_name].iloc[w]
            m_baseline = field_max_baseline_median[field_name].iloc[w]
            m_surrogate = field_max_sigma_surrogate[field_name].iloc[w]
            field_stats.append({
                "field_name": field_name,
                "n_unique": field_unique_series[field_name][w],
                "n_max": field_max_series[field_name][w],
                "n_unique_baseline_median": None if pd.isna(u_baseline) else float(u_baseline),
                "n_unique_sigma_surrogate": None if pd.isna(u_surrogate) else float(u_surrogate),
                "n_unique_anomalous": u_anom,
                "n_max_baseline_median": None if pd.isna(m_baseline) else float(m_baseline),
                "n_max_sigma_surrogate": None if pd.isna(m_surrogate) else float(m_surrogate),
                "n_max_anomalous": m_anom,
            })

        is_flagged = anomaly_score >= ANOMALY_FLAG_THRESHOLD
        window = {
            "window_index": w,
            "window_start": window_meta[w]["window_start"],
            "window_end": window_meta[w]["window_end"],
            "event_rate_per_hour": window_meta[w]["event_rate_per_hour"],
            "anomaly_score": anomaly_score,
            "is_flagged": is_flagged,
            "field_stats": field_stats,
        }
        windows.append(window)

        if is_flagged:
            flagged_indices.append(w)
            window_spike_flags[w] = (bool(event_rate_anomalous.iloc[w]), n_max_spiked, n_unique_spiked)

    non_flagged = [w for w in range(total_windows) if w not in flagged_indices] or list(range(total_windows))
    baseline_event_rate = statistics.median(event_rate_values[w] for w in non_flagged)
    baseline_pct_by_field = {
        f: statistics.median(field_max_series[f][w] for w in non_flagged) / WINDOW_SIZE * 100
        for f in selected_fields
    }
    baseline_nunique_by_field = {
        f: statistics.median(field_unique_series[f][w] for w in non_flagged)
        for f in selected_fields
    }

    flagged_windows = []
    for window in windows:
        if not window["is_flagged"]:
            continue
        w = window["window_index"]
        chunk = ordered.iloc[w * WINDOW_SIZE:w * WINDOW_SIZE + WINDOW_SIZE]
        event_rate_spiked, n_max_spiked, n_unique_spiked = window_spike_flags[w]

        flagged_event_rate = window["event_rate_per_hour"]
        rate_multiplier = round(flagged_event_rate / baseline_event_rate, 1)

        enriched_field_stats = []
        contributing = []
        for fs in window["field_stats"]:
            fs_copy = dict(fs)
            if fs["n_max_anomalous"] or fs["n_unique_anomalous"]:
                top_value, top_value_count = _top_value(chunk[fs["field_name"]])
                fs_copy["top_value"] = top_value
                fs_copy["top_value_count"] = top_value_count
                fs_copy["top_value_pct"] = round(top_value_count / WINDOW_SIZE * 100, 1)
                contributing.append(fs_copy)
            enriched_field_stats.append(fs_copy)

        interpretation = _build_interpretation(
            window_meta[w]["window_start_ts"],
            window_meta[w]["window_end_ts"],
            window_meta[w]["window_start"],
            window_meta[w]["window_end"],
            contributing,
            baseline_pct_by_field,
            baseline_nunique_by_field,
            event_rate_spiked,
            n_max_spiked,
            n_unique_spiked,
            rate_multiplier,
        )

        w_baseline_median = event_rate_baseline_median.iloc[w]
        w_sigma_surrogate = event_rate_sigma_surrogate.iloc[w]

        flagged_windows.append({
            **window,
            "field_stats": enriched_field_stats,
            "baseline_event_rate": baseline_event_rate,
            "baseline_median_event_rate": None if pd.isna(w_baseline_median) else float(w_baseline_median),
            "sigma_surrogate_event_rate": None if pd.isna(w_sigma_surrogate) else float(w_sigma_surrogate),
            "flagged_event_rate": flagged_event_rate,
            "rate_multiplier": rate_multiplier,
            "interpretation": interpretation,
        })

    session["confirmed_fields"] = selected_fields

    now_iso = datetime.now(timezone.utc).isoformat()
    async with async_session() as db:
        for window in windows:
            w = window["window_index"]
            aw = AnalysisWindow(
                tenant_id=LOCAL_TENANT_ID,
                connector_id=LOCAL_CONNECTOR_ID,
                window_start=window["window_start"],
                window_end=window["window_end"],
                event_count=WINDOW_SIZE,
                event_rate_per_hour=window["event_rate_per_hour"],
                anomaly_score=window["anomaly_score"],
                is_flagged=window["is_flagged"],
                created_at=now_iso,
            )
            db.add(aw)
            await db.flush()

            for fs in window["field_stats"]:
                db.add(
                    WindowFieldStat(
                        window_id=aw.id,
                        tenant_id=LOCAL_TENANT_ID,
                        field_name=fs["field_name"],
                        n_unique=fs["n_unique"],
                        n_max=fs["n_max"],
                        n_unique_baseline_median=fs["n_unique_baseline_median"],
                        n_unique_sigma_surrogate=fs["n_unique_sigma_surrogate"],
                        n_max_baseline_median=fs["n_max_baseline_median"],
                        n_max_sigma_surrogate=fs["n_max_sigma_surrogate"],
                        n_unique_anomalous=fs["n_unique_anomalous"],
                        n_max_anomalous=fs["n_max_anomalous"],
                        created_at=now_iso,
                    )
                )

            if window["is_flagged"]:
                flagged_window = next(
                    fw for fw in flagged_windows if fw["window_index"] == w
                )
                event_rate_spiked, n_max_spiked, n_unique_spiked = window_spike_flags[w]
                spiked_metrics = [
                    fs["field_name"]
                    for fs in window["field_stats"]
                    if fs["n_max_anomalous"] or fs["n_unique_anomalous"]
                ]
                if event_rate_spiked:
                    spiked_metrics.append("event_rate")
                db.add(
                    AnomalyAlert(
                        tenant_id=LOCAL_TENANT_ID,
                        window_id=aw.id,
                        severity=_severity_for_score(window["anomaly_score"]),
                        anomaly_score=window["anomaly_score"],
                        interpretation_text=flagged_window["interpretation"],
                        spiked_metrics=json.dumps(spiked_metrics),
                        acknowledged=False,
                        acknowledged_at=None,
                        created_at=now_iso,
                    )
                )

        await db.execute(
            update(RetainedField)
            .where(
                RetainedField.tenant_id == LOCAL_TENANT_ID,
                RetainedField.connector_id == LOCAL_CONNECTOR_ID,
                RetainedField.field_name.in_(selected_fields),
            )
            .values(user_selected=True, confirmed_at=now_iso)
        )
        await db.execute(
            update(RetainedField)
            .where(
                RetainedField.tenant_id == LOCAL_TENANT_ID,
                RetainedField.connector_id == LOCAL_CONNECTOR_ID,
                RetainedField.field_name.not_in(selected_fields),
            )
            .values(user_selected=False)
        )
        await db.commit()

    return {
        "session_id": session_id,
        "window_size": WINDOW_SIZE,
        "total_windows": total_windows,
        "windows": windows,
        "flagged_windows": flagged_windows,
    }


# --------------------------------------------------------------------------- #
# Security Onion data source                                                  #
#                                                                             #
# These endpoints are plain ``def`` (not ``async def``) on purpose: the       #
# Elasticsearch client is blocking and may wait up to 30s on a slow or dead   #
# host, so FastAPI runs them in its threadpool instead of the event loop.     #
# --------------------------------------------------------------------------- #

def _so_connector(body: SOConnectionRequest) -> SecurityOnionConnector:
    return SecurityOnionConnector(
        host=body.host,
        port=body.port,
        username=body.username,
        password=body.password,
        verify_ssl=body.verify_ssl,
    )


def _validate_so_time_range(start_time: str, end_time: str) -> None:
    try:
        start = pd.Timestamp(start_time)
        end = pd.Timestamp(end_time)
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=f"start_time and end_time must be ISO 8601 timestamps (e.g. 2024-01-01T00:00:00): {exc}",
        )
    if pd.isna(start) or pd.isna(end):
        raise HTTPException(status_code=400, detail="start_time and end_time must be ISO 8601 timestamps")
    try:
        if start >= end:
            raise HTTPException(status_code=400, detail="start_time must be earlier than end_time")
    except TypeError:
        # One timestamp is timezone-aware and the other naive; let Elasticsearch judge.
        pass


@app.post("/so/test-connection")
def so_test_connection(body: SOConnectionRequest):
    connector = _so_connector(body)
    try:
        return connector.test_connection()
    finally:
        connector.close()


@app.post("/so/list-indices")
def so_list_indices(body: SOConnectionRequest):
    connector = _so_connector(body)
    try:
        return {"indices": connector.list_indices()}
    finally:
        connector.close()


@app.post("/so/preview-fields")
def so_preview_fields(body: SOPreviewFieldsRequest):
    connector = _so_connector(body)
    try:
        fields = connector.get_field_sample(body.index_pattern, body.sample_size)
    finally:
        connector.close()
    return {"fields": fields, "sample_size": body.sample_size}


@app.post("/so/query")
def so_query(body: SOQueryRequest):
    """Pull events from Security Onion into a new session. The session is
    stored exactly like a CSV upload so /analyze and /confirm-fields work
    unchanged."""
    _purge_expired_sessions()
    _validate_so_time_range(body.start_time, body.end_time)

    connector = _so_connector(body)
    try:
        df = connector.query_events(
            index_pattern=body.index_pattern,
            start_time=body.start_time,
            end_time=body.end_time,
            max_rows=body.max_rows,
            time_field=body.time_field,
        )
    finally:
        connector.close()

    if df.empty:
        message = df.attrs.get("message") or "Query returned no events"
        raise HTTPException(status_code=404 if df.attrs.get("not_found") else 400, detail=message)

    session_id = str(uuid.uuid4())
    sessions[session_id] = {
        "created_at": time.time(),
        "csv_path": None,
        "df": df,
        "analysis": None,
        "confirmed_fields": None,
    }

    return {
        "session_id": session_id,
        "row_count": len(df),
        "field_count": len(df.columns),
        "preview": df.head(5).to_dict(orient="records"),
        "source": "security_onion",
    }


if FRONTEND_DIST.is_dir():
    app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="frontend-assets")

    @app.get("/{full_path:path}")
    async def serve_frontend(full_path: str):
        candidate = FRONTEND_DIST / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(FRONTEND_DIST / "index.html")


def _exit_when_parent_dies() -> None:
    """Linux/macOS counterpart of the Windows job object in the Tauri shell.

    When the desktop app that spawned this sidecar goes away for any reason,
    exit so we never linger as an orphan holding port 8000.

    PyInstaller's one-file layout runs this Python process as a child of its
    own bootloader (the same executable re-executed), so the desktop shell is
    our grandparent, not our parent. Watching getppid() alone would miss the
    shell dying: only the bootloader gets reparented, and our parent stays
    the bootloader. Instead we anchor on the first ancestor that is a
    different program and exit when that process is gone, checking its start
    time so a reused PID is not mistaken for it still being alive.

    On Windows the job object handles this and /proc does not exist, so this
    is POSIX-only. Without /proc (macOS) it degrades to the getppid() check.
    """
    import threading

    def _stat_fields(pid: int) -> list[str] | None:
        try:
            with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as fh:
                data = fh.read()
            return data.rsplit(")", 1)[1].split()   # fields after the (comm) entry
        except (OSError, IndexError):
            return None

    def _parent_of(pid: int) -> int | None:
        fields = _stat_fields(pid)
        return int(fields[1]) if fields else None     # ppid

    def _start_time(pid: int) -> str | None:
        fields = _stat_fields(pid)
        return fields[19] if fields else None        # starttime (clock ticks since boot)

    def _exe(pid: int) -> str | None:
        try:
            return os.readlink(f"/proc/{pid}/exe")
        except OSError:
            return None

    anchor = os.getppid()
    me = _exe(os.getpid())
    if me is not None:
        while anchor > 1 and _exe(anchor) == me:
            nxt = _parent_of(anchor)
            if nxt is None:
                break
            anchor = nxt
    if anchor <= 1:
        return  # launched by init/systemd or already orphaned: nothing to track

    anchor_start = _start_time(anchor)

    def _watch() -> None:
        while True:
            time.sleep(2)
            if anchor_start is not None:
                alive = _start_time(anchor) == anchor_start
            else:  # no /proc: fall back to parent change
                alive = os.getppid() == anchor
            if not alive:
                os._exit(0)

    threading.Thread(target=_watch, name="parent-watchdog", daemon=True).start()


if __name__ == "__main__":
    # Entry point for the frozen (PyInstaller) executable, which has no
    # separate `uvicorn` CLI process to import this module and serve it.
    import uvicorn

    if os.name != "nt":
        _exit_when_parent_dies()

    uvicorn.run(app, host="127.0.0.1", port=8000)

#!/usr/bin/env bash
# Verifies the Linux packages in a clean Ubuntu 22.04 container:
#   1. .deb installs with apt (so its declared dependencies resolve)
#   2. the installed sidecar starts, serves /health and the bundled frontend,
#      and runs the full CSV analysis flow (upload -> analyze -> confirm)
#   3. the sidecar exits on its own when its parent process dies
#   4. the .AppImage extracts and contains the same app + sidecar
#   5. the .rpm metadata is readable
#
# Run from the repo root on the host:
#   docker run --rm -v "$PWD/dist-linux:/pkgs:ro" -v "$PWD/data:/data:ro" \
#       -v "$PWD/linux/verify-packages.sh:/verify.sh:ro" ubuntu:22.04 bash /verify.sh
set -uo pipefail

export DEBIAN_FRONTEND=noninteractive
PKGS=/pkgs
PASS=0; FAIL=0
ok()   { echo "[PASS] $*"; PASS=$((PASS+1)); }
bad()  { echo "[FAIL] $*"; FAIL=$((FAIL+1)); }

echo "== packages =="
ls -la "$PKGS"
(cd "$PKGS" && sha256sum -c SHA256SUMS.txt) && ok "checksums match" || bad "checksum mismatch"

echo; echo "== 1. install .deb with apt =="
apt-get update -qq
apt-get install -y -qq --no-install-recommends curl python3 rpm file binutils >/dev/null
DEB=$(ls "$PKGS"/*.deb | head -1)
dpkg-deb -I "$DEB" | sed -n '1,20p'
if apt-get install -y -qq "$DEB" >/tmp/apt.log 2>&1; then ok "deb installed: $(basename "$DEB")"; else bad "deb install failed"; tail -20 /tmp/apt.log; fi
echo "-- installed files --"; dpkg -L dim-sense | grep -vE '/usr/share/icons' | head -20
# Tauri derives the package and binary name from productName in kebab-case,
# so "DimSense" installs as package dim-sense with /usr/bin/dim-sense.
APP=$(dpkg -L dim-sense | grep -E '^/usr/bin/(dimsense|dim-sense)$' | head -1 || true)
SIDECAR=$(dpkg -L dim-sense | grep -E 'dimsense-backend' | head -1 || true)
[ -n "$APP" ] && ok "app binary present: $APP" || bad "app binary missing or generically named: $(dpkg -L dim-sense | grep '^/usr/bin/' | tr '
' ' ')"
[ -n "$SIDECAR" ] && ok "sidecar present: $SIDECAR" || bad "sidecar missing"
file "$SIDECAR" | sed 's/, BuildID.*//'
echo "-- glibc floor of the sidecar --"
GLIBC=$(objdump -T "$SIDECAR" 2>/dev/null | grep -oE 'GLIBC_[0-9.]+' | sort -Vu | tail -1 || echo "n/a")
echo "   highest GLIBC symbol: $GLIBC"
echo "-- webkit runtime dependency declared --"
dpkg-deb -f "$DEB" Depends

echo; echo "== 2. sidecar serves the app =="
"$SIDECAR" >/tmp/sidecar.log 2>&1 &
SPID=$!
for i in $(seq 1 60); do curl -fs http://127.0.0.1:8000/health >/dev/null 2>&1 && break; sleep 0.5; done
if curl -fs http://127.0.0.1:8000/health | grep -q ok; then ok "GET /health 200"; else bad "sidecar never answered /health"; cat /tmp/sidecar.log; fi
curl -fs http://127.0.0.1:8000/ | grep -q '<div id="root"' && ok "bundled frontend served" || bad "frontend index.html not served"
curl -fs http://127.0.0.1:8000/openapi.json | grep -q '/so/query' 2>/dev/null && ok "Security Onion routes registered" || bad "SO routes missing"
echo "-- full CSV flow --"
python3 - <<'EOF' 2>&1 | tail -6
import json, urllib.request, uuid, sys
B="http://127.0.0.1:8000"
data=open("/data/sentinelone_test_data.csv","rb").read()
bnd=uuid.uuid4().hex
body=(f"--{bnd}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"s.csv\"\r\nContent-Type: text/csv\r\n\r\n").encode()+data+f"\r\n--{bnd}--\r\n".encode()
req=urllib.request.Request(f"{B}/upload-csv",data=body,headers={"Content-Type":f"multipart/form-data; boundary={bnd}"})
up=json.load(urllib.request.urlopen(req,timeout=120))
sid=up["session_id"]; print("   upload rows",up["row_count"],"fields",up["field_count"])
an=json.load(urllib.request.urlopen(urllib.request.Request(f"{B}/analyze/{sid}",method="POST"),timeout=300))
rec=[f["field_name"] for f in an["fields"] if f["algorithm_recommended"]]
pk=[f["field_name"] for f in an["fields"] if f.get("is_primary_key")]
print("   analyze fields",an["total_fields"],"recommended",len(rec),"primary_key",pk,"n1 present",all("n1" in f for f in an["fields"]))
req=urllib.request.Request(f"{B}/confirm-fields/{sid}",data=json.dumps({"selected_fields":rec}).encode(),headers={"Content-Type":"application/json"},method="POST")
cf=json.load(urllib.request.urlopen(req,timeout=600))
fl=[(w["window_index"],w["anomaly_score"]) for w in cf["flagged_windows"]]
print("   confirm scores",[w["anomaly_score"] for w in cf["windows"]],"flagged",fl)
sys.exit(0 if (4,13) in fl else 1)
EOF
PYRC=$?
[ "$PYRC" -eq 0 ] && ok "CSV flow: score 13 detected in window 4" || bad "CSV flow did not reproduce score 13 (rc=$PYRC)"
echo "-- sqlite db created in the Linux data dir --"
ls -la ~/.dimsense/ 2>/dev/null && ok "~/.dimsense/dimsense.db present" || bad "~/.dimsense not created"
kill $SPID 2>/dev/null; wait $SPID 2>/dev/null || true

echo; echo "== 3. parent-death watchdog =="
# Start the sidecar under a throwaway parent shell, then kill only the parent.
setsid bash -c "\"$SIDECAR\" >/tmp/sidecar2.log 2>&1 & echo \$! > /tmp/child.pid; sleep 600" >/dev/null 2>&1 &
PARENT=$!
for i in $(seq 1 60); do curl -fs http://127.0.0.1:8000/health >/dev/null 2>&1 && break; sleep 0.5; done
CHILD=$(cat /tmp/child.pid)
kill -9 "$PARENT"
sleep 5
if kill -0 "$CHILD" 2>/dev/null; then bad "sidecar (pid $CHILD) still alive 5s after parent died"; kill -9 "$CHILD" || true; else ok "sidecar exited after parent died"; fi

echo; echo "== 4. AppImage =="
APPIMG=$(ls "$PKGS"/*.AppImage | head -1)
cp "$APPIMG" /tmp/app.AppImage && chmod +x /tmp/app.AppImage
cd /tmp && APPIMAGE_EXTRACT_AND_RUN=1 ./app.AppImage --appimage-extract >/dev/null 2>&1 && ok "AppImage extracts" || bad "AppImage extract failed"
ls /tmp/squashfs-root/usr/bin/ 2>/dev/null | sed 's/^/   usr\/bin\//'
[ -x /tmp/squashfs-root/usr/bin/dimsense-backend ] && ok "AppImage bundles the sidecar" && grep -q 'Exec=' /tmp/squashfs-root/*.desktop && echo "   $(grep '^Exec=' /tmp/squashfs-root/*.desktop | head -1)" || bad "AppImage missing sidecar"
ls /tmp/squashfs-root/*.desktop >/dev/null 2>&1 && ok "AppImage has desktop entry: $(basename $(ls /tmp/squashfs-root/*.desktop | head -1))" || bad "AppImage desktop entry missing"

echo; echo "== 5. RPM metadata =="
RPM=$(ls "$PKGS"/*.rpm | head -1)
rpm -qip "$RPM" | grep -E '^(Name|Version|Release|Architecture|Summary)' && ok "rpm metadata readable" || bad "rpm metadata unreadable"
rpm -qpR "$RPM" | grep -iE 'webkit|gtk' | head -3

echo; echo "== summary: $PASS passed, $FAIL failed =="
[ "$FAIL" -eq 0 ]

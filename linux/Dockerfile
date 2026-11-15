# syntax=docker/dockerfile:1
#
# Builds the DimSense desktop app for Linux x86_64 inside a container, so it
# can be produced from a Windows (or any) host with Docker installed.
#
# Neither PyInstaller nor Tauri can cross-compile, so the whole pipeline runs
# on Linux here: frontend build -> PyInstaller sidecar -> Tauri bundles.
#
# Ubuntu 22.04 is used deliberately: binaries link against its glibc 2.35, so
# the result runs on Ubuntu 22.04+, Debian 12+, Fedora 36+, RHEL 9+ and newer.
# Python 3.12 comes from the deadsnakes PPA to match the Windows build.
#
# Usage (from the repository root):
#   docker build -f linux/Dockerfile --target export --output type=local,dest=dist-linux .
# or simply:  .\build-linux.ps1

FROM ubuntu:22.04 AS builder

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    LC_ALL=C.UTF-8

# System toolchain + Tauri/WebKitGTK build dependencies + AppImage tooling needs.
RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl wget gnupg git xz-utils file patchelf \
        build-essential pkg-config \
        libwebkit2gtk-4.1-dev libgtk-3-dev libayatana-appindicator3-dev \
        librsvg2-dev libxdo-dev libssl-dev \
        desktop-file-utils libfuse2 \
        software-properties-common \
    && add-apt-repository -y ppa:deadsnakes/ppa \
    && apt-get update \
    && apt-get install -y --no-install-recommends python3.12 python3.12-venv libpython3.12 \
    && rm -rf /var/lib/apt/lists/*

# Node.js 22 (frontend build + Tauri CLI).
RUN curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

# Rust stable (Tauri shell).
RUN curl -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal --default-toolchain stable
ENV PATH=/root/.cargo/bin:$PATH

# Isolated Python environment for the backend + PyInstaller.
RUN python3.12 -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH

WORKDIR /src

# Dependency layers first so source edits do not invalidate them.
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r backend/requirements.txt pyinstaller

COPY frontend/package.json frontend/package-lock.json frontend/
RUN cd frontend && npm ci --no-audit --no-fund

# Pre-fetch the Tauri CLI so the build step is deterministic.
RUN npx --yes @tauri-apps/cli@^2 --version

# Full source (see .dockerignore for what is excluded).
COPY . .

# 1. Frontend.
RUN cd frontend && npm run build

# 2. Frozen backend sidecar. Tauri expects the host target triple suffix.
#    (libpython3.12 above provides the shared libpython PyInstaller bundles.)
RUN pyinstaller backend/dimsense_backend.spec --distpath src-tauri/binaries --noconfirm \
    && mv src-tauri/binaries/dimsense-backend src-tauri/binaries/dimsense-backend-x86_64-unknown-linux-gnu \
    && chmod +x src-tauri/binaries/dimsense-backend-x86_64-unknown-linux-gnu \
    && file src-tauri/binaries/dimsense-backend-x86_64-unknown-linux-gnu

# 3. Tauri bundles.
#    APPIMAGE_EXTRACT_AND_RUN lets linuxdeploy run without FUSE inside Docker.
#    NO_STRIP keeps the bundler from stripping the PyInstaller sidecar, whose
#    appended archive does not survive `strip`.
#    The frontend was already built in step 1, so the config's
#    beforeBuildCommand (whose working directory differs between the Windows
#    and container invocations) is disabled for this run via --config.
ENV APPIMAGE_EXTRACT_AND_RUN=1 \
    NO_STRIP=true \
    CARGO_NET_RETRY=5
RUN npx --yes @tauri-apps/cli@^2 build --bundles deb,rpm,appimage \
        --config '{"build":{"beforeBuildCommand":null}}'

# Collect everything the host needs into one place.
RUN mkdir -p /out \
    && cp src-tauri/target/release/bundle/deb/*.deb /out/ \
    && cp src-tauri/target/release/bundle/rpm/*.rpm /out/ \
    && cp src-tauri/target/release/bundle/appimage/*.AppImage /out/ \
    && cp src-tauri/binaries/dimsense-backend-x86_64-unknown-linux-gnu /out/ \
    && cd /out && sha256sum * > SHA256SUMS.txt && ls -la /out

# Export stage: `docker build --target export --output type=local,dest=DIR`
# writes just these files to DIR on the host.
FROM scratch AS export
COPY --from=builder /out/ /

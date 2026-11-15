# DimSense for Linux

The Linux desktop app is the same Tauri shell and frozen Python backend as the
Windows build, packaged for x86_64 Linux. It runs fully offline and stores its
database in `~/.dimsense/`.

## Building (from any machine with Docker)

PyInstaller and Tauri cannot cross-compile, so the Linux build runs inside an
Ubuntu 22.04 container. From the repository root:

```powershell
.\build-linux.ps1
```

or directly:

```
docker build -f linux/Dockerfile --target export --output type=local,dest=dist-linux .
```

Output in `dist-linux/`:

| File | Use |
|---|---|
| `DimSense_<version>_amd64.deb` | Debian, Ubuntu, Mint, Pop!_OS |
| `DimSense-<version>-1.x86_64.rpm` | Fedora, RHEL, Rocky, openSUSE |
| `DimSense_<version>_amd64.AppImage` | Any distro, no install needed |
| `dimsense-backend-x86_64-unknown-linux-gnu` | Bare backend sidecar, for headless or debugging use |
| `SHA256SUMS.txt` | Checksums for the release page |

The first build takes 10 to 20 minutes while it downloads the toolchain and
compiles the Rust shell. Later builds reuse the cached layers.

## Verifying a build

Installs the `.deb` into a clean Ubuntu 22.04 container, runs the full CSV
analysis against the sample data through the installed sidecar, checks the
parent-death watchdog, and inspects the AppImage and RPM:

```
docker run --rm -v "$PWD/dist-linux:/pkgs:ro" -v "$PWD/data:/data:ro" `
    -v "$PWD/linux/verify-packages.sh:/verify.sh:ro" ubuntu:22.04 bash /verify.sh
```

## Installing (end users)

Minimum platform: glibc 2.35 and WebKitGTK 4.1, which means Ubuntu 22.04,
Debian 12, Fedora 36, RHEL 9, or anything newer.

Debian / Ubuntu:

```
sudo apt install ./DimSense_<version>_amd64.deb
```

Fedora / RHEL:

```
sudo dnf install ./DimSense-<version>-1.x86_64.rpm
```

AppImage (no root needed):

```
chmod +x DimSense_<version>_amd64.AppImage
./DimSense_<version>_amd64.AppImage
```

Launch from the application menu or run `dimsense`. The app starts its backend
on `127.0.0.1:8000`; if something else already uses that port the window will
open but fail to load.

## Signing

The Windows installers are Authenticode-signed. Linux has no equivalent gate at
install time. The usual practice is to publish `SHA256SUMS.txt` alongside the
packages and, optionally, a detached GPG signature of that file.

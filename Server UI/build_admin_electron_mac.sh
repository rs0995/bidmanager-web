#!/usr/bin/env bash
# BidManager Control - macOS build (Mac twin of build_admin_electron_setup.bat).
#
# Builds the console UI, freezes the admin backend with PyInstaller and packages
# an Apple Silicon .dmg into installer/current/. Unlike the Windows script it does
# NOT bump the version or consume CHANGELOG_PENDING.txt: the Windows build owns
# versioning, the Mac build packages whatever version is current.
#
#   ./build_admin_electron_mac.sh           # refuses if the app is running
#   ./build_admin_electron_mac.sh --force   # quits the running app first
set -euo pipefail

cd "$(dirname "$0")"
APP_NAME="BidManager Control"
BACKEND_NAME="BidManagerControlBackend"
VENV="${BIDMANAGER_BUILD_VENV:-$HOME/.venvs/bidmanager-control-build}"

echo
echo " BidManager Control macOS Build"
echo " =============================="
echo

command -v node >/dev/null || { echo "[ERROR] Node.js not found."; exit 1; }
# server/requirements.txt pins need Python >= 3.11 (macOS's own python3 is 3.9).
PYTHON="${BIDMANAGER_PYTHON:-}"
if [[ -z "$PYTHON" ]]; then
  for cand in python3.12 python3.13 python3.11; do
    if command -v "$cand" >/dev/null; then PYTHON="$(command -v "$cand")"; break; fi
  done
fi
[[ -n "$PYTHON" ]] || { echo "[ERROR] Python 3.11+ not found (brew install python@3.12)."; exit 1; }

if pgrep -f "$APP_NAME.app/Contents/MacOS" >/dev/null || pgrep -x "$BACKEND_NAME" >/dev/null; then
  if [[ "${1:-}" == "--force" ]]; then
    echo "[warn] Quitting running $APP_NAME..."
    pkill -f "$APP_NAME.app/Contents/MacOS" || true
    pkill -x "$BACKEND_NAME" || true
    sleep 2
  else
    echo "[ERROR] \"$APP_NAME\" is running. Quit it and re-run, or run: $0 --force"
    exit 1
  fi
fi

echo "[1/4] Building the console UI (dist/)..."
[[ -d node_modules ]] || npm install --no-audit --no-fund
npm run build

echo "[2/4] Preparing the build venv ($VENV)..."
[[ -x "$VENV/bin/python" ]] || "$PYTHON" -m venv "$VENV"
"$VENV/bin/python" -m pip install --quiet --disable-pip-version-check --upgrade pip
"$VENV/bin/python" -m pip install --quiet --disable-pip-version-check -r server/requirements.txt pyinstaller

echo "[3/4] Freezing the admin backend with PyInstaller..."
rm -rf build/admin-backend build/pyinstaller
"$VENV/bin/python" -m PyInstaller server/admin_backend_server.spec --noconfirm \
  --workpath build/pyinstaller --distpath build
if [[ ! -x "build/admin-backend/$BACKEND_NAME" ]]; then
  echo "[ERROR] PyInstaller did not produce build/admin-backend/$BACKEND_NAME"
  exit 1
fi

VERSION="$(node -p "require('./electron/package.json').version")"
echo "[4/4] Packaging $APP_NAME $VERSION (.dmg, arm64)..."
if [[ ! -d electron/node_modules/electron-builder ]]; then
  (cd electron && npm install --no-audit --no-fund)
fi
rm -rf installer/current/mac-arm64
(cd electron && npm run electron:dist:mac)

DMG="installer/current/BidManagerControl-$VERSION-mac-arm64.dmg"
[[ -f "$DMG" ]] || { echo "[ERROR] No .dmg at $DMG"; exit 1; }
echo
echo "Done. $DMG"
echo "Open it and drag \"$APP_NAME\" into Applications."
echo

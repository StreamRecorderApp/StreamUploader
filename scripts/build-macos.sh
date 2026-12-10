#!/usr/bin/env bash
# Compila StreamUploader en macOS (Intel o Apple Silicon).
# Uso: ./scripts/build-macos.sh
#
# Requisitos: Xcode Command Line Tools, Python 3.12+, Node 20+, Rust (rustup).
# Para que el .dmg pueda actualizarse solo, exporta la clave de firma:
#   export TAURI_SIGNING_PRIVATE_KEY_PATH="$HOME/.tauri/streamuploader.key"
set -euo pipefail
cd "$(dirname "$0")/.."

need() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "Falta '$1'. $2" >&2
    exit 1
  fi
}

need python3 "Instala Python 3.12 desde https://www.python.org/downloads/ o con brew."
need node "Instala Node 20 o superior desde https://nodejs.org/."
need npm "Viene con Node."
need rustc "Instala Rust con https://rustup.rs/."
need cargo "Instala Rust con https://rustup.rs/."

TRIPLE=$(rustc -vV | awk '/^host: /{print $2}')
echo "Arquitectura de destino: $TRIPLE"

VENV=".venv-macos"
if [[ ! -d "$VENV" ]]; then
  python3 -m venv "$VENV"
fi
# shellcheck disable=SC1091
source "$VENV/bin/activate"
python -m pip install --upgrade pip
pip install -r requirements.txt pytest pyinstaller

echo "== Pruebas del motor =="
python -m pytest -q

echo "== Motor (sidecar) con PyInstaller =="
pyinstaller --noconfirm --distpath dist StreamUploaderEngine.spec
mkdir -p app/src-tauri/binaries
cp dist/StreamUploaderEngine "app/src-tauri/binaries/StreamUploaderEngine-$TRIPLE"

cd app
npm ci

if [[ -n "${TAURI_SIGNING_PRIVATE_KEY_PATH:-}" && -z "${TAURI_SIGNING_PRIVATE_KEY:-}" ]]; then
  export TAURI_SIGNING_PRIVATE_KEY="$(cat "$TAURI_SIGNING_PRIVATE_KEY_PATH")"
fi

if [[ -n "${TAURI_SIGNING_PRIVATE_KEY:-}" ]]; then
  echo "== Compilando (con firma para actualizaciones) =="
  npm run tauri build -- --config src-tauri/tauri.mac.conf.json
else
  echo "== Compilando (sin firma: este .dmg no podrá actualizarse solo) =="
  echo "   Para firmar: export TAURI_SIGNING_PRIVATE_KEY_PATH=\"\$HOME/.tauri/streamuploader.key\""
  npm run tauri build -- --config '{"bundle":{"externalBin":["binaries/StreamUploaderEngine"],"targets":["app","dmg"],"createUpdaterArtifacts":false}}'
fi

echo
echo "Artefactos generados:"
find src-tauri/target/release/bundle -maxdepth 3 -type f \
  \( -name "*.dmg" -o -name "*.app.tar.gz" -o -name "*.sig" \) -print
echo
echo "Para subirlos al borrador del release: ./scripts/upload-macos.sh"

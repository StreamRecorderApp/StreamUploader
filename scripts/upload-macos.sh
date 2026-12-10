#!/usr/bin/env bash
# Sube el .dmg de macOS (y el paquete de actualización si existe) al borrador
# del release, y añade macOS a latest.json.
#
# Uso: ./scripts/upload-macos.sh
# Requiere: gh autenticado (gh auth login) y haber compilado antes con
# ./scripts/build-macos.sh. Se puede elegir otra etiqueta con TAG=v0.1.0.
set -euo pipefail
cd "$(dirname "$0")/.."

if ! command -v gh >/dev/null 2>&1; then
  echo "Falta 'gh'. Instala GitHub CLI (brew install gh) y ejecuta: gh auth login" >&2
  exit 1
fi

VERSION=$(python3 -c "import json; print(json.load(open('app/src-tauri/tauri.conf.json'))['version'])")
TAG=${TAG:-v$VERSION}
REPO=$(gh repo view --json nameWithOwner -q .nameWithOwner)
BUNDLE="app/src-tauri/target/release/bundle"

DMG=$(find "$BUNDLE/dmg" -maxdepth 1 -name "*.dmg" 2>/dev/null | head -n 1 || true)
APP_TGZ=$(find "$BUNDLE/macos" -maxdepth 1 -name "*.app.tar.gz" 2>/dev/null | head -n 1 || true)

if [[ -z "$DMG" && -z "$APP_TGZ" ]]; then
  echo "No hay artefactos en $BUNDLE. Ejecuta antes ./scripts/build-macos.sh" >&2
  exit 1
fi

if [[ -n "$DMG" ]]; then
  echo "Subiendo $DMG…"
  gh release upload "$TAG" "$DMG" --clobber
fi

if [[ -n "$APP_TGZ" && -f "$APP_TGZ.sig" ]]; then
  echo "Subiendo paquete de actualización…"
  gh release upload "$TAG" "$APP_TGZ" "$APP_TGZ.sig" --clobber

  case "$(uname -m)" in
    arm64) ARCH_KEY="darwin-aarch64" ;;
    x86_64) ARCH_KEY="darwin-x86_64" ;;
    *) echo "Arquitectura desconocida: $(uname -m)" >&2; exit 1 ;;
  esac

  TMP=$(mktemp -d)
  gh release download "$TAG" -p latest.json -D "$TMP" --clobber 2>/dev/null || true
  python3 - "$TMP/latest.json" "$TAG" "$REPO" "$APP_TGZ" "$ARCH_KEY" "$VERSION" <<'PY'
import datetime
import json
import pathlib
import sys

path, tag, repo, package, arch, version = sys.argv[1:]
file = pathlib.Path(path)
data = json.loads(file.read_text()) if file.exists() else {}
data.setdefault("version", version)
data.setdefault("notes", f"StreamUploader {version}")
data.setdefault(
    "pub_date",
    datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z"),
)
data.setdefault("platforms", {})[arch] = {
    "signature": pathlib.Path(package + ".sig").read_text().strip(),
    "url": f"https://github.com/{repo}/releases/download/{tag}/{pathlib.Path(package).name}",
}
file.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
print(f"{arch} añadido a latest.json")
PY
  gh release upload "$TAG" "$TMP/latest.json" --clobber
  rm -rf "$TMP"
fi

echo "Hecho. Revisa el borrador: gh release view $TAG"

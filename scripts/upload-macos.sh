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

# Se busca el release por ID: la API por etiqueta no devuelve los borradores.
RELEASE_ID=$(gh api "repos/$REPO/releases?per_page=100" -q ".[] | select(.tag_name == \"$TAG\") | .id" | head -n 1)
if [[ -z "$RELEASE_ID" ]]; then
  echo "No existe ningún release con la etiqueta $TAG. Créalo primero (o compila en CI)." >&2
  exit 1
fi

upload_asset() {
  local file=$1
  local name asset_id
  name=$(basename "$file")
  asset_id=$(gh api "repos/$REPO/releases/$RELEASE_ID/assets?per_page=100" -q ".[] | select(.name == \"$name\") | .id" | head -n 1 || true)
  if [[ -n "$asset_id" ]]; then
    gh api -X DELETE "repos/$REPO/releases/assets/$asset_id" >/dev/null
  fi
  gh api --method POST -H "Content-Type: application/octet-stream" \
    "repos/$REPO/releases/$RELEASE_ID/assets?name=$name" --input "$file" >/dev/null
  echo "Subido: $name"
}

DMG=$(find "$BUNDLE/dmg" -maxdepth 1 -name "*.dmg" 2>/dev/null | head -n 1 || true)
APP_TGZ=$(find "$BUNDLE/macos" -maxdepth 1 -name "*.app.tar.gz" 2>/dev/null | head -n 1 || true)

if [[ -z "$DMG" && -z "$APP_TGZ" ]]; then
  echo "No hay artefactos en $BUNDLE. Ejecuta antes ./scripts/build-macos.sh" >&2
  exit 1
fi

if [[ -n "$DMG" ]]; then
  upload_asset "$DMG"
fi

if [[ -n "$APP_TGZ" && -f "$APP_TGZ.sig" ]]; then
  upload_asset "$APP_TGZ"
  upload_asset "$APP_TGZ.sig"

  case "$(uname -m)" in
    arm64) ARCH_KEY="darwin-aarch64" ;;
    x86_64) ARCH_KEY="darwin-x86_64" ;;
    *) echo "Arquitectura desconocida: $(uname -m)" >&2; exit 1 ;;
  esac

  TMP=$(mktemp -d)
  LATEST_ID=$(gh api "repos/$REPO/releases/$RELEASE_ID/assets?per_page=100" -q '.[] | select(.name == "latest.json") | .id' | head -n 1 || true)
  if [[ -n "$LATEST_ID" ]]; then
    gh api "repos/$REPO/releases/assets/$LATEST_ID" -H "Accept: application/octet-stream" > "$TMP/latest.json"
  fi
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
  upload_asset "$TMP/latest.json"
  rm -rf "$TMP"
fi

echo "Hecho. Borrador: https://github.com/$REPO/releases/tag/$TAG"

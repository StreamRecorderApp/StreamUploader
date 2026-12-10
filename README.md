# StreamUploader

Sube automáticamente las grabaciones de StreamRecorder a varias plataformas.
El motor está en Python y la interfaz es una app de escritorio Tauri + Svelte.

## Desarrollo

Requisitos: Python 3.12+, Node 20+ y Rust.

```powershell
pip install -r requirements.txt
cd app
npm install
npm run tauri dev
```

El motor arranca solo con la app, en `127.0.0.1:8091`. Sus datos (config,
cola y perfil del navegador) viven en `%APPDATA%\StreamUploader` en Windows.

## Compilar

- **Windows y Linux:** el workflow `.github/workflows/build.yml` compila ambos
  al empujar una etiqueta (`v0.1.0`) y deja los instaladores en un release en
  borrador. Manualmente desde Actions también se pueden generar artefactos.
- **macOS:** en el Mac:

  ```bash
  ./scripts/build-macos.sh
  ./scripts/upload-macos.sh
  ```

  El primer script compila el motor y la app; el segundo sube el `.dmg` (y el
  paquete de actualización, si se firmó) al borrador y actualiza `latest.json`.
  Necesita `gh auth login`.

## Actualizaciones desde la app

La sección **Ajustes → Aplicación** busca actualizaciones en GitHub y las
instala sin salir del programa.

Los paquetes de actualización se firman con una clave minisign:

```powershell
npx tauri signer generate -w "$env:USERPROFILE\.tauri\streamuploader.key"
```

- La clave pública está en `app/src-tauri/tauri.conf.json` (`plugins.updater`).
- La privada se guarda fuera del repo y se configura como secreto de GitHub
  Actions: `TAURI_SIGNING_PRIVATE_KEY` (y, si tiene contraseña,
  `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`).
- Para compilar en el Mac con firma: copia la clave a `~/.tauri/streamuploader.key`
  y ejecuta `export TAURI_SIGNING_PRIVATE_KEY_PATH="$HOME/.tauri/streamuploader.key"`
  antes de `./scripts/build-macos.sh`.

El endpoint de actualizaciones apunta al último release publicado:
`https://github.com/StreamRecorderApp/StreamUploader/releases/latest/download/latest.json`.
Un release en borrador no se ofrece a los usuarios hasta que se publica.

## Navegador

Cada plataforma usa una pestaña del navegador propio del programa, con un perfil
aislado. En Windows intenta usar Edge; en macOS/Linux prueba Chrome y el
Chromium de Playwright. Las subidas pueden hacerse con la ventana oculta
(Ajustes → Navegador oculto); «Abrir navegador» siempre la muestra para poder
iniciar sesión.

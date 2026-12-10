<script lang="ts">
  import { onMount } from "svelte";
  import { listen } from "@tauri-apps/api/event";
  import { open } from "@tauri-apps/plugin-dialog";
  import { api, type EngineConfig, type PlatformInfo, type QueueItem, type Status } from "$lib/api";

  type PathField = "watch_dir" | "uploaded_dir" | "failed_dir";

  const pathFields: Array<[PathField, string]> = [
    ["watch_dir", "Origen (grabaciones)"],
    ["uploaded_dir", "Destino de subidas"],
    ["failed_dir", "Destino de fallidas"],
  ];

  let status = $state<Status | null>(null);
  let platforms = $state<PlatformInfo[]>([]);
  let queue = $state<QueueItem[]>([]);
  let logs = $state<string[]>([]);
  let filter = $state("");
  let error = $state<string | null>(null);
  let failures = $state(0);
  let notice = $state<string | null>(null);

  let paths = $state<Record<PathField, string>>({
    watch_dir: "",
    uploaded_dir: "",
    failed_dir: "",
  });
  let pathsDirty = $state(false);
  let dryRun = $state(true);
  let headlessBrowser = $state(false);
  let platformConfig = $state<Record<string, { enabled: boolean; user_data_dir: string }>>({});
  let settingsDirty = $state(false);
  let configLoaded = $state(false);
  let dirty = $derived(pathsDirty || settingsDirty);

  function describe(value: unknown): string {
    return value instanceof Error ? value.message : String(value);
  }

  function fileName(path: string): string {
    const parts = path.split(/[\\/]/);
    return parts[parts.length - 1] ?? path;
  }

  async function loadConfig(): Promise<void> {
    const config: EngineConfig = await api.config();
    paths = { ...config.paths };
    dryRun = Boolean(config.settings.dry_run);
    headlessBrowser = Boolean(config.settings.headless_browser);
    platformConfig = Object.fromEntries(
      Object.entries(config.platforms).map(([id, value]) => [
        id,
        {
          enabled: Boolean(value.enabled),
          user_data_dir: String(value.user_data_dir ?? ""),
        },
      ]),
    );
    pathsDirty = false;
    settingsDirty = false;
    configLoaded = true;
  }

  async function refresh(): Promise<void> {
    try {
      status = await api.status();
      platforms = await api.platforms();
      // Al arrancar la ventana puede llegar antes que el motor: se reintenta.
      if (!configLoaded && !pathsDirty && !settingsDirty) {
        await loadConfig();
      }
      queue = await api.queue(filter || undefined);
      logs = await api.logs();
      failures = 0;
      error = null;
    } catch (value) {
      failures += 1;
      // Al reiniciar el motor hay un hueco de unos segundos: solo se avisa si persiste.
      if (failures >= 3) {
        error = describe(value);
      }
    }
  }

  async function pick(field: PathField): Promise<void> {
    const folder = await open({
      directory: true,
      multiple: false,
      defaultPath: paths[field] || undefined,
    });
    if (typeof folder === "string") {
      paths[field] = folder;
      pathsDirty = true;
      notice = null;
    }
  }

  async function pickProfile(id: string): Promise<void> {
    const folder = await open({
      directory: true,
      multiple: false,
      defaultPath: platformConfig[id].user_data_dir || undefined,
    });
    if (typeof folder === "string") {
      platformConfig[id].user_data_dir = folder;
      settingsDirty = true;
      notice = null;
    }
  }

  async function openPlatform(id: string): Promise<void> {
    try {
      const result = await api.openBrowser(id);
      notice = `Navegador abierto en ${result.url}`;
    } catch (value) {
      error = describe(value);
    }
  }

  async function saveAll(): Promise<void> {
    try {
      const platforms: Record<string, Record<string, unknown>> = Object.fromEntries(
        Object.entries(platformConfig).map(([id, value]) => [
          id,
          { enabled: value.enabled, user_data_dir: value.user_data_dir },
        ]),
      );
      await api.updateConfig({ paths, settings: { dry_run: dryRun, headless_browser: headlessBrowser }, platforms });
      pathsDirty = false;
      settingsDirty = false;
      notice = "Cambios guardados.";
      // Se relee para ver los valores ya resueltos (por ejemplo, rutas vacías con su valor por defecto).
      await loadConfig();
      await refresh();
    } catch (value) {
      error = describe(value);
    }
  }

  async function retry(id: number): Promise<void> {
    try {
      await api.retry(id);
      await refresh();
    } catch (value) {
      error = describe(value);
    }
  }

  async function skip(id: number): Promise<void> {
    try {
      await api.skip(id);
      await refresh();
    } catch (value) {
      error = describe(value);
    }
  }

  onMount(() => {
    refresh();

    const timer = setInterval(refresh, 2000);

    let unlisten: (() => void) | undefined;
    listen<string | null>("engine-status", (event) => {
      if (event.payload) error = event.payload;
    }).then((stop) => (unlisten = stop));

    return () => {
      clearInterval(timer);
      unlisten?.();
    };
  });
</script>

<main>
  <header class="top">
    <div>
      <h1>StreamUploader</h1>
      <p class="sub">Subida automática de grabaciones</p>
    </div>
    <div class="top-actions">
      {#if status}
        <span class="badge" class:on={status.running}>
          {status.running ? "Motor en marcha" : "Motor parado"}
        </span>
        {#if status.dry_run}<span class="badge warn">Modo prueba</span>{/if}
      {/if}
      <button onclick={() => api.restartEngine()}>Reiniciar motor</button>
    </div>
  </header>

  {#if error}<p class="banner error">No se pudo hablar con el motor: {error}</p>{/if}
  {#if notice}<p class="banner ok">{notice}</p>{/if}

  <section class="panel">
    <h2>Carpetas</h2>
    <div class="fields">
      {#each pathFields as [field, label]}
        <label>
          <span>{label}</span>
          <div class="row">
            <input bind:value={paths[field]} oninput={() => (pathsDirty = true)} />
            <button onclick={() => pick(field)}>Elegir…</button>
          </div>
        </label>
      {/each}
    </div>
    <div class="save-row">
      <button class="primary" disabled={!dirty} onclick={saveAll}>Guardar cambios</button>
      <label class="check">
        <input type="checkbox" bind:checked={dryRun} onchange={() => (settingsDirty = true)} />
        Modo prueba (no sube de verdad)
      </label>
      <label class="check">
        <input
          type="checkbox"
          bind:checked={headlessBrowser}
          onchange={() => (settingsDirty = true)}
        />
        Navegador oculto durante las subidas (se aplica al reiniciar el motor)
      </label>
      {#if status}<span class="muted">Vigilando: {status.watch_dir}</span>{/if}
    </div>
  </section>

  {#if status}
    <section class="cards">
      <article><span>En cola</span><strong>{status.queue.pending}</strong></article>
      <article><span>Subiendo</span><strong>{status.queue.uploading}</strong></article>
      <article><span>Subidas</span><strong>{status.queue.done}</strong></article>
      <article><span>Errores</span><strong>{status.queue.error}</strong></article>
    </section>
  {/if}

  <section class="panel">
    <div class="panel-head">
      <h2>Cola</h2>
      <select bind:value={filter} onchange={refresh}>
        <option value="">Todas</option>
        <option value="pending">Pendientes</option>
        <option value="uploading">Subiendo</option>
        <option value="done">Subidas</option>
        <option value="error">Errores</option>
        <option value="skipped">Saltadas</option>
      </select>
    </div>
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Archivo</th>
            <th>Modelo</th>
            <th>Plataforma</th>
            <th>Estado</th>
            <th>Intentos</th>
            <th>URL / error</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          {#each queue as item (item.id)}
            <tr>
              <td class="file" title={item.path}>{fileName(item.path)}</td>
              <td>{item.model}</td>
              <td>{item.target}</td>
              <td><span class="status {item.status}">{item.status}</span></td>
              <td>{item.attempts}</td>
              <td class="muted detail">{item.url ?? item.last_error ?? "—"}</td>
              <td class="actions">
                {#if item.status === "error" || item.status === "skipped"}
                  <button onclick={() => retry(item.id)}>Reintentar</button>
                {/if}
                {#if item.status === "pending" || item.status === "error"}
                  <button onclick={() => skip(item.id)}>Saltar</button>
                {/if}
              </td>
            </tr>
          {:else}
            <tr><td colspan="7" class="muted">Sin subidas todavía.</td></tr>
          {/each}
        </tbody>
      </table>
    </div>
  </section>

  <section class="panel">
    <h2>Plataformas</h2>
    <ul class="platforms">
      {#each platforms as platform}
        <li>
          <div class="platform-head">
            <strong>{platform.label}</strong>
            {#if platform.ready && platformConfig[platform.id]}
              <label class="check">
                <input
                  type="checkbox"
                  bind:checked={platformConfig[platform.id].enabled}
                  onchange={() => (settingsDirty = true)}
                />
                Activa
              </label>
            {:else}
              <span class="badge">próximamente</span>
            {/if}
            {#if !platform.available && platform.reason}
              <span class="muted">{platform.reason}</span>
            {/if}
          </div>
          {#if platform.ready && platformConfig[platform.id]}
            <div class="row">
              <input
                bind:value={platformConfig[platform.id].user_data_dir}
                oninput={() => (settingsDirty = true)}
                placeholder="Carpeta del perfil de navegador con la sesión iniciada"
              />
              <button onclick={() => pickProfile(platform.id)}>Elegir…</button>
              <button onclick={() => openPlatform(platform.id)}>Abrir navegador</button>
            </div>
          {/if}
        </li>
      {/each}
    </ul>
  </section>

  <section class="panel">
    <h2>Registro</h2>
    <pre>{logs.join("\n") || "Sin mensajes."}</pre>
  </section>
</main>

<style>
  main {
    max-width: 1100px;
    margin: 0 auto;
    padding: 24px 20px 60px;
    display: flex;
    flex-direction: column;
    gap: 18px;
  }

  .top {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 16px;
  }

  h1 {
    margin: 0;
    font-size: 26px;
    letter-spacing: -0.02em;
  }

  .sub {
    margin: 2px 0 0;
    color: var(--muted);
    font-size: 13px;
  }

  h2 {
    margin: 0 0 12px;
    font-size: 15px;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--muted);
  }

  .top-actions {
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
    justify-content: flex-end;
  }

  .badge {
    padding: 2px 9px;
    border-radius: 999px;
    border: 1px solid var(--border);
    font-size: 12px;
    color: var(--muted);
    white-space: nowrap;
  }

  .badge.on {
    border-color: color-mix(in srgb, var(--ok) 50%, transparent);
    color: var(--ok);
  }

  .badge.warn {
    border-color: color-mix(in srgb, var(--warn) 50%, transparent);
    color: var(--warn);
  }

  .banner {
    margin: 0;
    padding: 10px 14px;
    border-radius: 10px;
    border: 1px solid var(--border);
    font-size: 14px;
  }

  .banner.error {
    border-color: color-mix(in srgb, var(--err) 50%, transparent);
    color: var(--err);
  }

  .banner.ok {
    border-color: color-mix(in srgb, var(--ok) 50%, transparent);
    color: var(--ok);
  }

  .panel {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 18px 20px;
  }

  .fields {
    display: grid;
    gap: 14px;
  }

  .fields label {
    display: grid;
    gap: 6px;
    font-size: 13px;
    color: var(--muted);
  }

  .row {
    display: flex;
    gap: 10px;
  }

  .row input {
    flex: 1;
    min-width: 0;
  }

  .save-row {
    display: flex;
    align-items: center;
    gap: 14px;
    margin-top: 16px;
    flex-wrap: wrap;
    font-size: 13px;
  }

  .cards {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 12px;
  }

  .cards article {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 14px 16px;
    display: grid;
    gap: 4px;
  }

  .cards span {
    font-size: 12px;
    color: var(--muted);
    text-transform: uppercase;
    letter-spacing: 0.05em;
  }

  .cards strong {
    font-size: 24px;
  }

  .panel-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }

  .panel-head h2 {
    margin-bottom: 12px;
  }

  .table-wrap {
    overflow-x: auto;
  }

  table {
    width: 100%;
    border-collapse: collapse;
    font-size: 13px;
  }

  th,
  td {
    text-align: left;
    padding: 8px 10px;
    border-bottom: 1px solid var(--border);
    vertical-align: top;
  }

  th {
    color: var(--muted);
    font-weight: 500;
    white-space: nowrap;
  }

  tr:last-child td {
    border-bottom: 0;
  }

  .file {
    max-width: 240px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .detail {
    max-width: 280px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .actions {
    white-space: nowrap;
  }

  .actions button {
    padding: 4px 8px;
    font-size: 12px;
    margin-left: 6px;
  }

  .status {
    padding: 1px 8px;
    border-radius: 999px;
    border: 1px solid var(--border);
    font-size: 12px;
  }

  .status.done {
    color: var(--ok);
    border-color: color-mix(in srgb, var(--ok) 50%, transparent);
  }

  .status.error {
    color: var(--err);
    border-color: color-mix(in srgb, var(--err) 50%, transparent);
  }

  .status.uploading {
    color: var(--warn);
    border-color: color-mix(in srgb, var(--warn) 50%, transparent);
  }

  .platforms {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 10px;
  }

  .platforms li {
    display: grid;
    gap: 8px;
    font-size: 14px;
  }

  .platform-head {
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
  }

  .check {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 13px;
    color: var(--muted);
    cursor: pointer;
  }

  .check input {
    width: 15px;
    height: 15px;
    accent-color: var(--accent);
  }

  pre {
    margin: 0;
    max-height: 260px;
    overflow: auto;
    background: #101216;
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 12px 14px;
    font-size: 12px;
    line-height: 1.6;
    white-space: pre-wrap;
    word-break: break-word;
  }

  @media (max-width: 760px) {
    .cards {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }

    .top {
      flex-direction: column;
    }
  }
</style>

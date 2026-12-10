<script lang="ts">
  import { onMount } from "svelte";
  import { listen } from "@tauri-apps/api/event";
  import { open } from "@tauri-apps/plugin-dialog";
  import Icon from "$lib/Icon.svelte";
  import {
    api,
    type EngineConfig,
    type PlatformInfo,
    type QueueItem,
    type Status,
  } from "$lib/api";

  type PathField = "watch_dir" | "uploaded_dir" | "failed_dir";
  type Section = "queue" | "logs" | "settings";

  const pathFields: Array<[PathField, string]> = [
    ["watch_dir", "Origen (grabaciones)"],
    ["uploaded_dir", "Destino de subidas"],
    ["failed_dir", "Destino de fallidas"],
  ];

  const filters: Array<[string, string]> = [
    ["", "Todas"],
    ["pending", "Pendientes"],
    ["uploading", "Subiendo"],
    ["done", "Subidas"],
    ["error", "Errores"],
    ["skipped", "Saltadas"],
  ];

  const navTop: Array<{ id: Section; label: string; icon: string }> = [
    { id: "queue", label: "Cola", icon: "render" },
    { id: "logs", label: "Registro", icon: "log" },
  ];

  const statusLabels: Record<string, string> = {
    pending: "Pendiente",
    uploading: "Subiendo",
    done: "Subida",
    error: "Error",
    skipped: "Saltada",
  };

  let section = $state<Section>("queue");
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

  function statusClass(value: string): string {
    if (value === "done") return "ok";
    if (value === "error") return "live";
    if (value === "uploading") return "wait";
    return "paused";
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
      const platformsToSave: Record<string, Record<string, unknown>> = Object.fromEntries(
        Object.entries(platformConfig).map(([id, value]) => [
          id,
          { enabled: value.enabled, user_data_dir: value.user_data_dir },
        ]),
      );
      await api.updateConfig({
        paths,
        settings: { dry_run: dryRun, headless_browser: headlessBrowser },
        platforms: platformsToSave,
      });
      pathsDirty = false;
      settingsDirty = false;
      notice = "Cambios guardados.";
      // Se relee para ver los valores ya resueltos (rutas vacías con su valor por defecto).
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

<div class="app">
  <aside class="side">
    <div class="brand">
      <span class="logo"><span class="logo-dot"></span></span>
      <span class="lbl">StreamUploader</span>
    </div>

    {#each navTop as item (item.id)}
      <button
        class="nav"
        class:on={section === item.id}
        title={item.label}
        onclick={() => (section = item.id)}
      >
        <Icon name={item.icon} />
        <span class="lbl grow">{item.label}</span>
        {#if item.id === "queue" && status?.queue.uploading}
          <em class="b live lbl">{status.queue.uploading}</em>
        {:else if item.id === "queue" && status?.queue.pending}
          <em class="b lbl">{status.queue.pending}</em>
        {/if}
      </button>
    {/each}

    <div class="grow"></div>

    <button class="nav" class:on={section === "settings"} title="Ajustes" onclick={() => (section = "settings")}>
      <Icon name="settings" />
      <span class="lbl grow">Ajustes</span>
    </button>

    <div class="sep"></div>
    <div class="watch" class:on={status?.running}>
      <span class="d"></span>
      <span class="lbl grow">{status?.running ? "Motor en marcha" : "Motor parado"}</span>
    </div>
  </aside>

  <main>
    {#if error}
      <div class="banner">
        <Icon name="alert" size={16} />
        <span class="grow">{error}</span>
        <button class="sm" onclick={() => api.restartEngine()}>
          <Icon name="refresh" size={14} /> Reintentar
        </button>
      </div>
    {/if}
    {#if notice}
      <div class="banner ok">
        <Icon name="check" size={16} />
        <span class="grow">{notice}</span>
        <button class="ghost sm" onclick={() => (notice = null)}><Icon name="close" size={14} /></button>
      </div>
    {/if}

    {#if section === "queue"}
      <div class="page">
        <div class="ph">
          <h1>Cola de subidas</h1>
          <span class="sub">{status ? `${status.queue.total} en total` : "Conectando…"}</span>
          <div class="r">
            {#if dryRun}<span class="pill wait">Modo prueba</span>{/if}
            <button onclick={() => api.restartEngine()}>
              <Icon name="refresh" size={15} /> Reiniciar motor
            </button>
          </div>
        </div>

        <div class="stats">
          <div class="card stat"><span>En cola</span><strong>{status?.queue.pending ?? 0}</strong></div>
          <div class="card stat"><span>Subiendo</span><strong>{status?.queue.uploading ?? 0}</strong></div>
          <div class="card stat"><span>Subidas</span><strong>{status?.queue.done ?? 0}</strong></div>
          <div class="card stat err"><span>Errores</span><strong>{status?.queue.error ?? 0}</strong></div>
        </div>

        <div class="sec">Plataformas <span class="line"></span></div>
        <div class="plats">
          {#each platforms as platform (platform.id)}
            <span
              class="pill"
              class:ok={platform.ready && platform.enabled}
              class:paused={!platform.ready}
            >
              {platform.label}{platform.ready ? "" : " · próximamente"}
            </span>
          {/each}
        </div>

        <div class="sec">Cola <span class="line"></span></div>
        <div class="chips">
          {#each filters as [value, label]}
            <button
              class="chip"
              class:on={filter === value}
              onclick={() => {
                filter = value;
                refresh();
              }}>{label}</button
            >
          {/each}
        </div>

        <div class="tbox">
          <table class="t">
            <thead>
              <tr>
                <th>Archivo</th>
                <th>Modelo</th>
                <th>Plataforma</th>
                <th>Estado</th>
                <th class="n">Intentos</th>
                <th>URL / error</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {#each queue as item (item.id)}
                <tr>
                  <td class="ellipsis file" title={item.path}>{fileName(item.path)}</td>
                  <td>{item.model}</td>
                  <td>{item.target}</td>
                  <td><span class="pill {statusClass(item.status)}">{statusLabels[item.status] ?? item.status}</span></td>
                  <td class="n">{item.attempts}</td>
                  <td class="muted small ellipsis detail" title={item.url ?? item.last_error ?? ""}>
                    {item.url ?? item.last_error ?? "—"}
                  </td>
                  <td class="acts">
                    {#if item.status === "error" || item.status === "skipped"}
                      <button class="sm" onclick={() => retry(item.id)}>Reintentar</button>
                    {/if}
                    {#if item.status === "pending" || item.status === "error"}
                      <button class="sm" onclick={() => skip(item.id)}>Saltar</button>
                    {/if}
                  </td>
                </tr>
              {:else}
                <tr><td colspan="7" class="empty">Sin subidas todavía.</td></tr>
              {/each}
            </tbody>
          </table>
        </div>
      </div>
    {:else if section === "logs"}
      <div class="page">
        <div class="ph">
          <h1>Registro</h1>
          <span class="sub">Últimos mensajes del motor</span>
        </div>
        <div class="card log-card">
          <pre class="mono">{logs.join("\n") || "Sin mensajes."}</pre>
        </div>
      </div>
    {:else}
      <div class="page">
        <div class="ph">
          <h1>Ajustes</h1>
          <span class="sub">Se guardan en config.yaml</span>
          <div class="r">
            <button class="primary" disabled={!dirty} onclick={saveAll}>Guardar cambios</button>
          </div>
        </div>

        <div class="sec">Carpetas <span class="line"></span></div>
        <div class="card stack">
          {#each pathFields as [field, label]}
            <label class="field">
              <span>{label}</span>
              <div class="row">
                <input bind:value={paths[field]} oninput={() => (pathsDirty = true)} />
                <button onclick={() => pick(field)}><Icon name="folder" size={15} /> Elegir…</button>
              </div>
            </label>
          {/each}
        </div>

        <div class="sec">Subidas <span class="line"></span></div>
        <div class="card stack">
          <div class="row between">
            <div>
              <strong>Modo prueba</strong>
              <p class="muted small">No sube nada de verdad: solo apunta las subidas como hechas.</p>
            </div>
            <button
              class="sw"
              class:on={dryRun}
              title="Modo prueba"
              aria-label="Modo prueba"
              onclick={() => {
                dryRun = !dryRun;
                settingsDirty = true;
              }}
            ></button>
          </div>
          <div class="row between">
            <div>
              <strong>Navegador oculto</strong>
              <p class="muted small">Durante las subidas no se ve la ventana del navegador (se aplica al reiniciar el motor).</p>
            </div>
            <button
              class="sw"
              class:on={headlessBrowser}
              title="Navegador oculto"
              aria-label="Navegador oculto"
              onclick={() => {
                headlessBrowser = !headlessBrowser;
                settingsDirty = true;
              }}
            ></button>
          </div>
        </div>

        <div class="sec">Plataformas <span class="line"></span></div>
        <div class="card stack">
          {#each platforms as platform (platform.id)}
            <div class="platform">
              <div class="row">
                <strong>{platform.label}</strong>
                {#if platform.ready && platformConfig[platform.id]}
                  <button
                    class="sw"
                    class:on={platformConfig[platform.id].enabled}
                    title="Activa"
                    aria-label="Activa"
                    onclick={() => {
                      platformConfig[platform.id].enabled = !platformConfig[platform.id].enabled;
                      settingsDirty = true;
                    }}
                  ></button>
                  <span class="muted small">{platformConfig[platform.id].enabled ? "activa" : "desactivada"}</span>
                {:else}
                  <span class="pill paused">próximamente</span>
                {/if}
                <span class="grow"></span>
                {#if !platform.available && platform.reason}
                  <span class="muted small">{platform.reason}</span>
                {/if}
              </div>
              {#if platform.ready && platformConfig[platform.id]}
                <div class="row">
                  <input
                    bind:value={platformConfig[platform.id].user_data_dir}
                    oninput={() => (settingsDirty = true)}
                    placeholder="Carpeta del perfil de navegador con la sesión iniciada"
                  />
                  <button onclick={() => pickProfile(platform.id)}>
                    <Icon name="folder" size={15} /> Elegir…
                  </button>
                  <button onclick={() => openPlatform(platform.id)}>
                    <Icon name="external" size={15} /> Abrir navegador
                  </button>
                </div>
              {/if}
            </div>
          {/each}
        </div>
      </div>
    {/if}
  </main>

  <footer class="status">
    <span class="s"><span class="d" class:ok={!error}></span>{error ? "Motor sin conexión" : "Motor conectado"}</span>
    {#if status}
      <span class="s">Cola {status.queue.pending} · subiendo {status.queue.uploading}</span>
      <span class="s">Hechas {status.queue.done} · errores {status.queue.error}</span>
    {/if}
    <span class="s r">{dryRun ? "Modo prueba" : "Subidas reales"}</span>
  </footer>
</div>

<style>
  .app {
    display: grid;
    grid-template-columns: 220px minmax(0, 1fr);
    grid-template-rows: minmax(0, 1fr) 28px;
    height: 100vh;
  }

  .side {
    background: var(--side);
    border-right: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    padding: 12px 10px;
    gap: 2px;
    min-height: 0;
    overflow: hidden;
  }

  .brand {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 4px 8px 14px;
    font-weight: 650;
    font-size: 15px;
    white-space: nowrap;
  }

  .logo {
    width: 26px;
    height: 26px;
    border-radius: 8px;
    background: #1d222b;
    display: grid;
    place-items: center;
    flex-shrink: 0;
  }

  .logo-dot {
    width: 10px;
    height: 10px;
    border-radius: 50%;
    background: var(--accent);
    box-shadow: 0 0 0 2.5px #fff;
  }

  .nav {
    display: flex;
    justify-content: flex-start;
    gap: 11px;
    padding: 8px 10px;
    border-radius: 8px;
    background: transparent;
    border: 0;
    color: var(--muted);
    font-weight: 500;
    text-align: left;
    position: relative;
  }

  .nav:hover { background: var(--panel); color: var(--text); }
  .nav.on { background: var(--panel-2); color: var(--text); }
  .nav.on :global(svg) { color: var(--accent); }

  .b {
    font-style: normal;
    font-size: 11.5px;
    font-weight: 700;
    padding: 0 7px;
    border-radius: 99px;
    background: #2b313c;
    color: #d6dbe3;
  }

  .b.live { background: var(--live-bg); color: #fff; }

  .sep { height: 1px; background: var(--border); margin: 10px 6px; }

  .watch {
    display: flex;
    justify-content: flex-start;
    text-align: left;
    gap: 10px;
    padding: 9px 12px;
    border-radius: 9px;
    border: 1px solid var(--border);
    background: var(--panel);
    color: var(--muted);
    font-weight: 600;
  }

  .watch .d { width: 9px; height: 9px; border-radius: 50%; background: var(--faint); flex-shrink: 0; }
  .watch .grow { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .watch.on { border-color: rgba(67, 209, 143, 0.4); background: rgba(67, 209, 143, 0.1); color: #bff5dc; }
  .watch.on .d { background: var(--green); animation: pulse 1.8s infinite; }
  @keyframes pulse { 50% { box-shadow: 0 0 0 5px rgba(67, 209, 143, 0.16); } }

  main { overflow: auto; min-width: 0; min-height: 0; position: relative; }

  .banner {
    display: flex;
    align-items: center;
    gap: 10px;
    margin: 14px 28px 0;
    padding: 9px 14px;
    border: 1px solid rgba(255, 90, 105, 0.45);
    background: rgba(255, 90, 105, 0.08);
    color: #ffb3bb;
    border-radius: 10px;
    font-size: 13.5px;
  }

  .banner.ok {
    border-color: rgba(67, 209, 143, 0.45);
    background: rgba(67, 209, 143, 0.08);
    color: #b7f0d4;
  }

  .stats {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 10px;
    margin-bottom: 4px;
  }

  .stat { display: flex; flex-direction: column; gap: 2px; }
  .stat span { color: var(--muted); font-size: 12.5px; }
  .stat strong { font-size: 26px; font-weight: 650; font-variant-numeric: tabular-nums; }
  .stat.err strong { color: #ffb3bb; }

  .plats { display: flex; gap: 8px; flex-wrap: wrap; }

  .file { max-width: 260px; }
  .detail { max-width: 280px; }
  .acts { white-space: nowrap; }
  .acts button { margin-right: 6px; }

  .log-card { padding: 0; }
  .log-card pre {
    margin: 0;
    padding: 14px 16px;
    max-height: calc(100vh - 220px);
    overflow: auto;
    white-space: pre-wrap;
    word-break: break-word;
    line-height: 1.6;
    color: #c9d1de;
  }

  .field { display: grid; gap: 6px; font-size: 13px; color: var(--muted); }
  .field .row input { flex: 1; min-width: 0; }

  .platform { display: grid; gap: 8px; }
  .platform .row input { flex: 1; min-width: 0; }

  .status {
    grid-column: 1 / -1;
    display: flex;
    align-items: center;
    gap: 18px;
    padding: 0 12px;
    border-top: 1px solid var(--border);
    background: var(--side);
    font-size: 12px;
    color: var(--muted);
    min-width: 0;
    overflow: hidden;
  }

  .status .s { display: flex; align-items: center; gap: 6px; white-space: nowrap; font-variant-numeric: tabular-nums; }
  .status .d { width: 7px; height: 7px; border-radius: 50%; background: var(--faint); }
  .status .d.ok { background: var(--green); }
  .status .r { margin-left: auto; }

  @media (max-width: 820px) {
    .app { grid-template-columns: 64px minmax(0, 1fr); }
    .lbl { display: none; }
    .stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
</style>

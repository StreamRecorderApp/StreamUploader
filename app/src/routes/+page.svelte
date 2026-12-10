<script lang="ts">
  import { onMount } from "svelte";
  import { listen } from "@tauri-apps/api/event";
  import { getVersion } from "@tauri-apps/api/app";
  import { open } from "@tauri-apps/plugin-dialog";
  import { check, type Update } from "@tauri-apps/plugin-updater";
  import { relaunch } from "@tauri-apps/plugin-process";
  import {
    isPermissionGranted,
    requestPermission,
    sendNotification,
  } from "@tauri-apps/plugin-notification";
  import Icon from "$lib/Icon.svelte";
  import BarChart from "$lib/BarChart.svelte";
  import {
    api,
    type EngineConfig,
    type PlatformInfo,
    type Report,
    type Status,
    type VideoItem,
    type VideoStats,
  } from "$lib/api";

  type PathField = "watch_dir" | "uploaded_dir" | "failed_dir";
  type Section = "queue" | "reports" | "logs" | "settings";

  const pathFields: Array<[PathField, string]> = [
    ["watch_dir", "Origen (grabaciones)"],
    ["uploaded_dir", "Destino de subidas"],
    ["failed_dir", "Destino de fallidas"],
  ];

  const filters: Array<[string, string]> = [
    ["", "Todas"],
    ["active", "En curso"],
    ["error", "Con errores"],
    ["done", "Completadas"],
    ["skipped", "Saltadas"],
  ];

  const months = [
    "ene", "feb", "mar", "abr", "may", "jun",
    "jul", "ago", "sep", "oct", "nov", "dic",
  ];

  const navTop: Array<{ id: Section; label: string; icon: string }> = [
    { id: "queue", label: "Cola", icon: "render" },
    { id: "reports", label: "Informes", icon: "disk" },
    { id: "logs", label: "Registro", icon: "log" },
  ];

  const statusLabels: Record<string, string> = {
    pending: "En cola",
    uploading: "Subiendo",
    done: "Subida",
    error: "Error",
    skipped: "Saltada",
  };

  const stateLabels: Record<string, string> = {
    pending: "En cola",
    uploading: "Subiendo",
    done: "Completado",
    error: "Con errores",
    skipped: "Saltado",
  };

  let section = $state<Section>("queue");
  let status = $state<Status | null>(null);
  let platforms = $state<PlatformInfo[]>([]);
  let videos = $state<VideoItem[]>([]);
  let videoTotal = $state(0);
  let videoStats = $state<VideoStats>({
    total: 0,
    active: 0,
    uploading: 0,
    error: 0,
    done: 0,
    skipped: 0,
  });
  let report = $state<Report | null>(null);
  let logs = $state<string[]>([]);
  let filter = $state("");
  let search = $state("");
  let limit = $state(50);
  let expanded = $state<Record<string, boolean>>({});
  let error = $state<string | null>(null);
  let outdated = $state(false);
  let failures = $state(0);
  let nowTick = $state(Date.now());
  let notice = $state<string | null>(null);
  let clearing = $state(false);
  let confirmClear = $state(false);
  let clearTimer: ReturnType<typeof setTimeout> | undefined;

  let appVersion = $state("");
  let updateInfo = $state<{ version: string; body: string; date: string } | null>(null);
  let updateState = $state<"idle" | "checking" | "downloading" | "installed" | "error">("idle");
  let updateProgress = $state<number | null>(null);
  let updateError = $state<string | null>(null);
  // El objeto Update no se mete en $state: Svelte lo envolvería en un proxy.
  let pendingUpdate: Update | null = null;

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

  const current = $derived(status?.current ?? null);
  const percent = $derived(Math.round(current?.percent ?? 0));
  const elapsed = $derived(
    current ? Math.max(0, nowTick / 1000 - Number(current.started_at || nowTick / 1000)) : 0,
  );

  const chart = $derived.by(() => {
    const lookup = new Map((report?.daily ?? []).map((row) => [row.day, row.done]));
    const labels: string[] = [];
    const values: number[] = [];
    const now = new Date();
    for (let offset = 13; offset >= 0; offset--) {
      const day = new Date(
        Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() - offset),
      );
      labels.push(`${day.getUTCDate()} ${months[day.getUTCMonth()]}`);
      values.push(lookup.get(day.toISOString().slice(0, 10)) ?? 0);
    }
    return { labels, values };
  });

  let canNotify = false;
  let lastDone: number | null = null;
  let lastError: number | null = null;
  let lastPaused = false;
  let searchTimer: ReturnType<typeof setTimeout> | undefined;

  function describe(value: unknown): string {
    return value instanceof Error ? value.message : String(value);
  }

  function fileName(path: string): string {
    const parts = path.split(/[\\/]/);
    return parts[parts.length - 1] ?? path;
  }

  function folder(path: string): string {
    const parts = path.split(/[\\/]/);
    return parts.slice(0, -1).join("\\");
  }

  function bytes(value: number | undefined): string {
    if (!value) return "—";
    const gb = value / 1073741824;
    if (gb >= 1) return `${gb.toFixed(gb >= 10 ? 0 : 1)} GB`;
    return `${Math.max(1, Math.round(value / 1048576))} MB`;
  }

  function speed(value: number | undefined): string {
    if (!value) return "—";
    return `${(value / 1048576).toFixed(1)} MB/s`;
  }

  function wait(seconds: number | null | undefined): string {
    if (seconds === null || seconds === undefined) return "—";
    if (seconds < 60) return `${Math.max(1, Math.round(seconds))} s`;
    if (seconds < 3600) return `${Math.round(seconds / 60)} min`;
    return `${Math.floor(seconds / 3600)} h ${Math.round((seconds % 3600) / 60)} min`;
  }

  function dateTime(iso: string | null | undefined): string {
    if (!iso) return "—";
    const value = new Date(iso);
    if (Number.isNaN(value.getTime())) return "—";
    const hour = String(value.getHours()).padStart(2, "0");
    const minute = String(value.getMinutes()).padStart(2, "0");
    return `${value.getDate()} ${months[value.getMonth()]} · ${hour}:${minute}`;
  }

  function statusClass(value: string): string {
    if (value === "done") return "ok";
    if (value === "error") return "live";
    if (value === "uploading") return "wait";
    return "paused";
  }

  function targetLabel(id: string): string {
    return platforms.find((platform) => platform.id === id)?.label ?? id;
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
      const page = await api.videos({
        status: filter || undefined,
        q: search.trim() || undefined,
        limit,
      });
      outdated = false;
      videos = page.videos;
      videoTotal = page.total;
      videoStats = page.stats;
      if (section === "logs") logs = await api.logs();
      if (section === "reports") report = await api.report(30);
      failures = 0;
      error = null;
      notifyChanges(status);
    } catch (value) {
      // Una ventana nueva contra un motor antiguo: avisar en claro, no como caída.
      if (describe(value).startsWith("404")) {
        outdated = true;
        failures = 0;
        error = null;
        return;
      }
      failures += 1;
      // Al reiniciar el motor hay un hueco de unos segundos: solo se avisa si persiste.
      if (failures >= 3) {
        error = describe(value);
      }
    }
  }

  async function initNotifications(): Promise<void> {
    try {
      canNotify = await isPermissionGranted();
      if (!canNotify) {
        canNotify = (await requestPermission()) === "granted";
      }
    } catch {
      canNotify = false;
    }
  }

  function notify(title: string, body: string): void {
    if (!canNotify) return;
    try {
      sendNotification({ title, body });
    } catch {
      /* sin permiso o sin soporte: se ignora */
    }
  }

  function notifyChanges(state: Status): void {
    if (lastDone === null) {
      lastDone = state.queue.done;
      lastError = state.queue.error;
      lastPaused = state.paused;
      return;
    }
    const done = state.queue.done;
    const failed = state.queue.error;
    if (state.dry_run) {
      lastDone = done;
      lastError = failed;
      lastPaused = state.paused;
      return;
    }
    if (done > lastDone) {
      notify("Subida completada", `${done - lastDone} subida(s) nueva(s) en la cola.`);
    }
    if (failed > lastError!) {
      notify("Subida con error", "Revisa la cola: hay una subida que necesita atención.");
    }
    if (state.paused && !lastPaused) {
      notify("Cola en pausa", state.pause_reason || "Necesita tu atención.");
    }
    lastDone = done;
    lastError = failed;
    lastPaused = state.paused;
  }

  function openSection(next: Section): void {
    section = next;
    if (next === "logs") logs = [];
    if (next === "reports") report = null;
    refresh();
  }

  function scheduleSearch(): void {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      limit = 50;
      refresh();
    }, 350);
  }

  function setFilter(value: string): void {
    filter = value;
    limit = 50;
    refresh();
  }

  function toggle(path: string): void {
    expanded[path] = !expanded[path];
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

  async function retryVideo(path: string): Promise<void> {
    try {
      const result = await api.retryVideo(path);
      notice = result.updated ? "El vídeo vuelve a la cola." : "No había nada que reintentar.";
      await refresh();
    } catch (value) {
      error = describe(value);
    }
  }

  async function skipVideo(path: string): Promise<void> {
    try {
      await api.skipVideo(path);
      notice = "Vídeo saltado.";
      await refresh();
    } catch (value) {
      error = describe(value);
    }
  }

  async function clearHistory(): Promise<void> {
    // Primer clic: pide confirmación; segundo clic en pocos segundos: borra.
    if (!confirmClear) {
      confirmClear = true;
      clearTimeout(clearTimer);
      clearTimer = setTimeout(() => (confirmClear = false), 4000);
      return;
    }
    clearTimeout(clearTimer);
    confirmClear = false;
    clearing = true;
    try {
      const result = await api.clearHistory();
      notice = `Historial borrado: ${result.removed} subida(s).`;
      limit = 50;
      await refresh();
    } catch (value) {
      error = describe(value);
    } finally {
      clearing = false;
    }
  }

  async function checkUpdate(manual = true): Promise<void> {
    if (updateState === "checking" || updateState === "downloading") return;
    updateState = "checking";
    updateError = null;
    try {
      const found = await check();
      pendingUpdate = found;
      if (!found) {
        updateInfo = null;
        updateState = "idle";
        if (manual) notice = "Ya tienes la última versión.";
        return;
      }
      updateInfo = {
        version: found.version,
        body: found.body ?? "",
        date: found.date ?? "",
      };
      updateState = "idle";
    } catch (value) {
      pendingUpdate = null;
      updateState = "error";
      // La comprobación automática del arranque no debe molestar si falla.
      updateError = manual ? describe(value) : null;
    }
  }

  async function installUpdate(): Promise<void> {
    if (!pendingUpdate) return;
    updateState = "downloading";
    updateProgress = 0;
    updateError = null;
    let downloaded = 0;
    let total = 0;
    try {
      await pendingUpdate.downloadAndInstall((event) => {
        if (event.event === "Started") {
          total = event.data.contentLength ?? 0;
        } else if (event.event === "Progress") {
          downloaded += event.data.chunkLength;
          if (total) updateProgress = Math.round((downloaded / total) * 100);
        } else if (event.event === "Finished") {
          updateProgress = 100;
        }
      });
      updateState = "installed";
      notice = "Actualización instalada.";
    } catch (value) {
      updateState = "error";
      updateError = describe(value);
    }
  }

  async function cancelUpload(): Promise<void> {
    try {
      const snapshot = await api.cancel();
      notice = snapshot.cancel_requested
        ? "Cancelando la subida en curso…"
        : "No hay ninguna subida en curso que cancelar.";
    } catch (value) {
      error = describe(value);
    }
  }

  async function resumeQueue(): Promise<void> {
    try {
      await api.resume();
      notice = "Cola reanudada.";
      await refresh();
    } catch (value) {
      error = describe(value);
    }
  }

  onMount(() => {
    initNotifications();
    refresh();
    getVersion().then((value) => (appVersion = value)).catch(() => {});
    checkUpdate(false);

    const timer = setInterval(refresh, 2000);
    const clock = setInterval(() => (nowTick = Date.now()), 1000);
    // Al volver de la bandeja, la ventana puede traer datos viejos: se refresca ya.
    const onVisible = () => {
      if (document.visibilityState === "visible") {
        nowTick = Date.now();
        refresh();
      }
    };
    document.addEventListener("visibilitychange", onVisible);

    let unlisten: (() => void) | undefined;
    listen<string | null>("engine-status", (event) => {
      if (event.payload) error = event.payload;
    }).then((stop) => (unlisten = stop));

    return () => {
      clearInterval(timer);
      clearInterval(clock);
      document.removeEventListener("visibilitychange", onVisible);
      clearTimeout(searchTimer);
      clearTimeout(clearTimer);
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
        onclick={() => openSection(item.id)}
      >
        <Icon name={item.icon} />
        <span class="lbl grow">{item.label}</span>
        {#if item.id === "queue" && videoStats.active}
          <em class="b">{videoStats.active}</em>
        {/if}
        {#if item.id === "queue" && videoStats.error}
          <em class="b live">{videoStats.error}</em>
        {/if}
      </button>
    {/each}

    <div class="grow"></div>

    <button class="nav" class:on={section === "settings"} title="Ajustes" onclick={() => openSection("settings")}>
      <Icon name="settings" />
      <span class="lbl grow">Ajustes</span>
    </button>

    <div class="sep"></div>
    <div class="watch" class:on={status?.running && !status?.paused}>
      <span class="d"></span>
      <span class="lbl grow">
        {status?.paused ? "Cola en pausa" : status?.running ? "Motor en marcha" : "Motor parado"}
      </span>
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
    {#if status?.paused}
      <div class="banner warn">
        <Icon name="pause" size={15} />
        <span class="grow">{status.pause_reason || "La cola está en pausa"}</span>
        <button class="sm" onclick={resumeQueue}>Ya he iniciado sesión</button>
      </div>
    {/if}
    {#if outdated}
      <div class="banner warn">
        <Icon name="alert" size={16} />
        <span class="grow">
          La interfaz es más nueva que el motor. Reinícialo para cargar la nueva cola; la
          subida en curso se reiniciará desde el principio.
        </span>
        <button class="sm" onclick={() => api.restartEngine()}>Reiniciar motor</button>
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
          <span class="sub">
            {videoStats.total} vídeo(s) · {status?.queue.total ?? 0} subida(s)
          </span>
          <div class="r">
            {#if dryRun}<span class="pill wait">Modo prueba</span>{/if}
            <button onclick={() => api.restartEngine()}>
              <Icon name="refresh" size={15} /> Reiniciar motor
            </button>
          </div>
        </div>

        {#if current}
          <div class="card live-card">
            <div class="row between">
              <div class="row grow">
                <span class="pill wait">{current.label}</span>
                <strong class="ellipsis" title={current.path_full}>{current.path}</strong>
                <span class="muted small nowrap">{current.stage}</span>
              </div>
              <button class="sm" onclick={cancelUpload}>
                <Icon name="close" size={14} /> Cancelar
              </button>
            </div>
            <div
              class="bar"
              class:indeterminate={!current.percent}
              role="progressbar"
              aria-valuenow={percent}
              aria-valuemin="0"
              aria-valuemax="100"
            >
              <div class="fill" style:width={current.percent ? `${percent}%` : "35%"}></div>
            </div>
            <div class="row between small muted">
              <span class="num">
                {current.percent ? `${percent}%` : `Subiendo desde hace ${wait(elapsed)}`}
                · {speed(current.speed)}
              </span>
              <span>
                {#if current.size_bytes}
                  {bytes(current.size_bytes)}
                {/if}
                {#if current.eta !== null}
                  · quedan {wait(current.eta)}
                {/if}
              </span>
            </div>
          </div>
        {/if}

        <div class="stats">
          <div class="card stat"><span>En cola</span><strong>{videoStats.active}</strong></div>
          <div class="card stat"><span>Subiendo</span><strong>{videoStats.uploading}</strong></div>
          <div class="card stat"><span>Completados</span><strong>{videoStats.done}</strong></div>
          <div class="card stat err"><span>Con errores</span><strong>{videoStats.error}</strong></div>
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

        <div class="sec">Vídeos <span class="line"></span></div>
        <div class="chips">
          {#each filters as [value, label]}
            <button class="chip" class:on={filter === value} onclick={() => setFilter(value)}>
              {label}
              {#if value === "active" && videoStats.active}<em>{videoStats.active}</em>{/if}
              {#if value === "error" && videoStats.error}<em>{videoStats.error}</em>{/if}
            </button>
          {/each}
          <span class="grow"></span>
          <div class="search">
            <Icon name="search" size={15} />
            <input
              placeholder="Buscar modelo o archivo…"
              bind:value={search}
              oninput={scheduleSearch}
            />
          </div>
          {#if videoStats.done + videoStats.skipped > 0}
            <button class="sm danger" disabled={clearing} onclick={clearHistory}>
              {clearing
                ? "Borrando…"
                : confirmClear
                  ? "¿Seguro? Pulsa otra vez"
                  : "Borrar historial"}
            </button>
          {/if}
        </div>

        <div class="tbox scroll">
          <table class="t vids">
            <thead>
              <tr>
                <th class="tw"></th>
                <th>Archivo</th>
                <th>Modelo</th>
                <th>Fecha</th>
                <th>Plataformas</th>
                <th class="n">Tamaño</th>
                <th class="acts-h">Estado</th>
              </tr>
            </thead>
            <tbody>
              {#each videos as video (video.path)}
                <tr class="vrow" class:open={expanded[video.path]} onclick={() => toggle(video.path)}>
                  <td class="tw">
                    <span class="chev" class:open={expanded[video.path]}>
                      <Icon name="chevron" size={14} />
                    </span>
                  </td>
                  <td class="file">
                    <div class="fname ellipsis" title={video.path}>{fileName(video.path)}</div>
                    <div class="fpath ellipsis">{folder(video.path)}</div>
                  </td>
                  <td class="nowrap">{video.model}</td>
                  <td class="muted small nowrap">{dateTime(video.recorded_at)}</td>
                  <td>
                    <div class="pills">
                      {#each video.targets as target (target.target)}
                        <span
                          class="pill {statusClass(target.status)}"
                          title={`${targetLabel(target.target)} · ${statusLabels[target.status] ?? target.status}`}
                        >
                          {targetLabel(target.target)}
                        </span>
                      {/each}
                    </div>
                  </td>
                  <td class="n muted nowrap">{bytes(video.size_bytes)}</td>
                  <td class="acts" onclick={(event) => event.stopPropagation()}>
                    <span class="pill {statusClass(video.state)}">
                      {stateLabels[video.state] ?? video.state}
                    </span>
                    {#if video.counts.error}
                      <button class="sm" onclick={() => retryVideo(video.path)}>Reintentar</button>
                    {/if}
                    {#if video.counts.pending}
                      <button class="sm" onclick={() => skipVideo(video.path)}>Saltar</button>
                    {/if}
                  </td>
                </tr>
                {#if expanded[video.path]}
                  <tr class="detail-row">
                    <td></td>
                    <td colspan="6">
                      <div class="detail">
                        {#each video.targets as target (target.target)}
                          <div class="tline">
                            <span class="pill {statusClass(target.status)}">
                              {targetLabel(target.target)}
                            </span>
                            <span class="muted small">{statusLabels[target.status] ?? target.status}</span>
                            <span class="faint small">Intentos: {target.attempts}</span>
                            <span class="grow ellipsis small detail-text" title={target.url ?? target.last_error ?? ""}>
                              {target.url ?? target.last_error ?? "—"}
                            </span>
                            {#if target.status === "error" || target.status === "skipped"}
                              <button class="sm" onclick={() => retryVideo(video.path)}>Reintentar</button>
                            {/if}
                          </div>
                        {/each}
                        <div class="tline">
                          <span class="faint small">Ruta completa: {video.path}</span>
                        </div>
                      </div>
                    </td>
                  </tr>
                {/if}
              {:else}
                <tr>
                  <td colspan="7" class="empty">
                    {search || filter ? "Ningún vídeo coincide con el filtro." : "Sin grabaciones todavía."}
                  </td>
                </tr>
              {/each}
            </tbody>
          </table>
        </div>

        <div class="more">
          <span class="muted small">Mostrando {videos.length} de {videoTotal} vídeos</span>
          {#if videos.length < videoTotal && limit < 500}
            <button class="sm" onclick={() => { limit = Math.min(500, limit + 50); refresh(); }}>
              Mostrar 50 más
            </button>
          {/if}
        </div>
      </div>
    {:else if section === "reports"}
      <div class="page">
        <div class="ph">
          <h1>Informes</h1>
          <span class="sub">Resumen de todo lo subido</span>
        </div>

        <div class="stats">
          <div class="card stat"><span>Subidas</span><strong>{report?.totals.done ?? 0}</strong></div>
          <div class="card stat"><span>Datos subidos</span><strong>{bytes(report?.totals.bytes)}</strong></div>
          <div class="card stat"><span>Vídeos</span><strong>{report?.totals.videos ?? 0}</strong></div>
          <div class="card stat err"><span>Errores</span><strong>{report?.totals.error ?? 0}</strong></div>
        </div>

        <div class="sec">Subidas por día <span class="line"></span></div>
        <div class="card chart-card">
          <div class="row between chart-head">
            <span class="muted small">Últimos 14 días</span>
            <span class="muted small">Esta semana: <b>{report?.totals.week ?? 0}</b></span>
          </div>
          <BarChart values={chart.values} labels={chart.labels} height={150} tickEvery={2} />
        </div>

        <div class="sec">Por plataforma <span class="line"></span></div>
        <div class="tbox">
          <table class="t">
            <thead>
              <tr>
                <th>Plataforma</th>
                <th class="n">Subidas</th>
                <th class="n">Errores</th>
                <th class="n">Pendientes</th>
                <th class="n">Datos</th>
              </tr>
            </thead>
            <tbody>
              {#each report?.platforms ?? [] as platform (platform.target)}
                <tr>
                  <td>{targetLabel(platform.target)}</td>
                  <td class="n">{platform.done}</td>
                  <td class="n">{platform.error}</td>
                  <td class="n">{platform.pending}</td>
                  <td class="n muted">{bytes(platform.bytes)}</td>
                </tr>
              {:else}
                <tr><td colspan="5" class="empty">Todavía no hay datos.</td></tr>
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

        <div class="sec">Actualizaciones <span class="line"></span></div>
        <div class="card stack">
          <div class="row between">
            <div>
              <strong>Versión {appVersion || "…"}</strong>
              <p class="muted small">Busca e instala actualizaciones desde GitHub.</p>
            </div>
            <button
              class="sm"
              disabled={updateState === "checking" || updateState === "downloading"}
              onclick={() => checkUpdate(true)}
            >
              {updateState === "checking" ? "Buscando…" : "Buscar actualización"}
            </button>
          </div>
          {#if updateInfo}
            <div class="update">
              <div class="row between">
                <strong>Versión {updateInfo.version} disponible</strong>
                <span class="muted small">{dateTime(updateInfo.date)}</span>
              </div>
              {#if updateInfo.body}
                <pre class="notes">{updateInfo.body}</pre>
              {/if}
              {#if updateState === "downloading"}
                <div class="bar">
                  <div class="fill" style:width="{(updateProgress ?? 0)}%"></div>
                </div>
                <p class="muted small">
                  {updateProgress === null ? "Descargando…" : `${updateProgress}%`}
                </p>
              {:else if updateState === "installed"}
                <div class="row between">
                  <span class="small">Instalada; falta reiniciar.</span>
                  <button class="primary sm" onclick={() => relaunch()}>Reiniciar ahora</button>
                </div>
              {:else}
                <button class="primary sm" onclick={installUpdate}>Descargar e instalar</button>
              {/if}
            </div>
          {/if}
          {#if updateError}
            <p class="upd-error small">{updateError}</p>
          {/if}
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

        <div class="sec">Aplicación <span class="line"></span></div>
        <div class="card">
          <div class="row between">
            <div>
              <strong>Cerrar la ventana no detiene las subidas</strong>
              <p class="muted small">
                La app se queda en la bandeja del sistema para seguir subiendo. Usa el icono de la
                bandeja o este botón para salir del todo.
              </p>
            </div>
            <button onclick={() => api.quit()}><Icon name="close" size={14} /> Salir</button>
          </div>
        </div>
      </div>
    {/if}
  </main>

  <footer class="status">
    <span class="s"><span class="d" class:ok={!error && !status?.paused}></span>{error ? "Motor sin conexión" : status?.paused ? "Cola en pausa" : "Motor conectado"}</span>
    {#if status}
      <span class="s">En cola {videoStats.active} · subiendo {videoStats.uploading}</span>
      <span class="s">Completados {videoStats.done} · errores {videoStats.error}</span>
      <span class="s">{bytes(status?.queue.bytes)} subidos</span>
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

  .banner.warn {
    border-color: rgba(242, 178, 69, 0.45);
    background: rgba(242, 178, 69, 0.08);
    color: #ffd38a;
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

  .live-card { display: grid; gap: 10px; margin-bottom: 14px; }

  .bar {
    height: 8px;
    border-radius: 99px;
    background: #262c36;
    overflow: hidden;
  }

  .fill {
    height: 100%;
    border-radius: 99px;
    background: linear-gradient(90deg, var(--accent-2), var(--accent));
    transition: width 0.6s linear;
  }

  .bar.indeterminate { overflow: hidden; }
  .bar.indeterminate .fill {
    width: 35%;
    transition: none;
    animation: slide 1.5s ease-in-out infinite;
  }

  @keyframes slide {
    from { transform: translateX(-120%); }
    to { transform: translateX(330%); }
  }

  .plats { display: flex; gap: 8px; flex-wrap: wrap; }

  .chips .grow { flex: 1; }

  .chip em {
    font-style: normal;
    font-size: 11px;
    font-weight: 700;
    padding: 0 5px;
    border-radius: 99px;
    background: rgba(0, 0, 0, 0.25);
  }

  .chip.on em { background: rgba(255, 255, 255, 0.18); }

  .search {
    display: flex;
    align-items: center;
    gap: 7px;
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 0 10px;
    background: var(--panel);
    color: var(--faint);
    min-width: 240px;
  }

  .search input {
    border: 0;
    background: transparent;
    padding: 6px 0;
    flex: 1;
    min-width: 0;
  }

  .search input:focus { outline: none; border: 0; }
  .search:focus-within { border-color: var(--accent); }

  .danger { color: var(--red); border-color: rgba(255, 90, 105, 0.4); }
  .danger:hover:not(:disabled) { background: rgba(255, 90, 105, 0.12); }

  .update {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 10px 12px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--panel-2);
  }

  .notes {
    margin: 0;
    max-height: 120px;
    overflow: auto;
    white-space: pre-wrap;
    font-size: 12px;
    color: var(--muted);
  }

  .upd-error { color: var(--red); }

  .tbox.scroll { overflow-x: auto; }

  .vids { min-width: 760px; }

  .vrow { cursor: pointer; }
  .vrow:hover { background: rgba(255, 255, 255, 0.025); }
  .vrow.open { background: rgba(255, 255, 255, 0.02); }

  .tw { width: 26px; padding-right: 0 !important; }

  .chev {
    display: inline-flex;
    color: var(--faint);
    transition: transform 0.15s;
  }

  .chev.open { transform: rotate(90deg); color: var(--text); }

  .file { max-width: 300px; }
  .fname { font-weight: 550; }
  .fpath { font-size: 11.5px; color: var(--faint); max-width: 300px; }

  .pills { display: flex; gap: 5px; flex-wrap: wrap; }

  .acts { white-space: nowrap; text-align: right; }
  .acts .pill { margin-right: 6px; }
  .acts button { margin-left: 4px; }
  .acts-h { text-align: right; }

  .nowrap { white-space: nowrap; }

  .detail-row td { background: rgba(0, 0, 0, 0.18); padding-top: 4px; padding-bottom: 10px; }
  .detail { display: grid; gap: 6px; padding: 4px 2px; }
  .tline { display: flex; align-items: center; gap: 10px; min-width: 0; }
  .detail-text { color: var(--muted); }

  .more {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    margin-top: 10px;
  }

  .chart-card { display: grid; gap: 8px; }
  .chart-head b { color: var(--text); }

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

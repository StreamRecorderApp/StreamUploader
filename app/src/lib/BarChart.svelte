<script lang="ts">
  // Barras de una sola serie (sin leyenda: el título del gráfico la nombra).
  let {
    values,
    labels,
    tickEvery = 1,
    format = (v: number) => String(v),
    tipLabel = (l: string) => l,
    height = 120,
  }: {
    values: number[];
    labels: string[];
    tickEvery?: number;
    format?: (v: number) => string;
    tipLabel?: (l: string, i: number) => string;
    height?: number;
  } = $props();

  const max = $derived(Math.max(1, ...values));
  const peak = $derived(values.indexOf(Math.max(...values)));
  let hover = $state<number | null>(null);
</script>

<div class="chart" style:--h="{height}px" role="img" aria-label={labels.map((l, i) => `${l}: ${format(values[i])}`).join(", ")}>
  <div class="plot">
    <div class="grid"><span></span><span></span><span></span></div>
    {#each values as v, i}
      <div class="col" role="presentation" class:hl={hover === i} onmouseenter={() => (hover = i)} onmouseleave={() => (hover = null)}>
        <div class="bar" class:zero={!v} style:height="{v ? Math.max(3, (v / max) * 100) : 0}%"></div>
        {#if hover === i}
          <div class="tip" class:right={i > values.length * 0.7} class:left={i < values.length * 0.3}>
            <b>{tipLabel(labels[i], i)}</b><span>{format(v)}</span>
          </div>
        {/if}
      </div>
    {/each}
  </div>
  <div class="axis">
    {#each labels as l, i}
      <span class:peak={i === peak && values[i] > 0}>{i % tickEvery === 0 ? l : ""}</span>
    {/each}
  </div>
</div>

<style>
  .chart { width: 100%; }
  .plot { position: relative; height: var(--h); display: flex; align-items: flex-end; gap: 2px; border-bottom: 1px solid var(--border); }
  .grid { position: absolute; inset: 0; display: flex; flex-direction: column; justify-content: space-between; pointer-events: none; }
  .grid span { border-top: 1px dashed rgba(139, 151, 170, .12); }
  .col { flex: 1; height: 100%; display: flex; align-items: flex-end; position: relative; cursor: default; }
  .bar { width: 100%; background: var(--accent); border-radius: 4px 4px 0 0; opacity: .85; transition: opacity .1s; }
  .col.hl .bar { opacity: 1; background: #60a5fa; }
  .col.hl { background: rgba(255, 255, 255, .03); border-radius: 4px 4px 0 0; }
  .tip { position: absolute; top: 2px; left: 50%; transform: translateX(-50%); z-index: 5; white-space: nowrap;
    background: #0b0e13; border: 1px solid var(--border); border-radius: 7px; padding: 5px 9px; font-size: .75rem;
    display: flex; flex-direction: column; gap: 1px; box-shadow: 0 6px 20px rgba(0, 0, 0, .4); pointer-events: none; }
  .tip.right { left: auto; right: 0; transform: none; }
  .tip.left { left: 0; transform: none; }
  .tip span { color: var(--muted); }
  .axis { display: flex; gap: 2px; margin-top: 4px; }
  .axis span { flex: 1; text-align: center; font-size: .68rem; color: var(--faint); overflow: visible; white-space: nowrap; }
  .axis span.peak { color: var(--text); font-weight: 600; }
</style>

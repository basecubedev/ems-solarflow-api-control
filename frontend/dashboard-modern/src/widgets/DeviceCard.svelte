<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script module>
  export const manifest = { id: "device-card", data: ["live.devices[name]"], refresh: "sse", minWidth: 320, states: ["online", "offline", "disabled", "telemetry-only", "no-battery", "e3dc-tile"] };
</script>

<script>
  import Icon from "../../../shared/ui/Icon.svelte";
  import Bar from "../../../shared/ui/Bar.svelte";
  import Fact from "../../../shared/ui/Fact.svelte";
  import Status from "../../../shared/ui/Status.svelte";
  import { t, fmt, tv, translatedOr } from "../i18n/i18n.svelte.js";
  import { assistView, diagnosis, firmwareFacts } from "../lib/devices.js";
  import { ampText } from "../lib/batteryAxes.js";
  import { zoomSpan } from "../lib/history.js";
  import { MINUS } from "../../../shared/lib/format.js";
  import { cellRange, cellText, chargeText, packChargeRange, packFlowTotal, packReadings, reportedCells, temperatureRange, temperatureText } from "../lib/cells.js";
  import { batteryDirection } from "../lib/flow.js";
  import { cardLinks } from "../lib/links.js";
  import { keepOpen, keptOpen, readOpenSections } from "../lib/openSections.js";
  import { live } from "../state/live.svelte.js";

  let { device } = $props();

  const ASSIST = {
    active: "c-ok", waiting: "c-warn", unavailable: "c-idle", window: "c-warn", restore_pending: "c-warn",
    overdue: "c-warn", completed: "c-ok", ok: "c-idle", unknown: "c-idle",
  };

  const f = $derived(fmt());
  const d = $derived(device);
  const state = $derived(!d.enabled ? "disabled" : d.online ? "online" : "offline");
  const pvInputs = $derived(d.pvInputsW.filter((value) => value !== null));
  const cells = $derived(reportedCells(d));
  const cellsAll = $derived(cellRange(cells));
  const packFlow = $derived(packFlowTotal(d.packFlows));
  const packTemps = $derived(temperatureRange(d.packTemps));
  const packCharge = $derived(d.hasBattery ? packChargeRange(d.cells) : { count: 0 });
  const packRows = $derived(
    packReadings(d).map((pack) => {
      const name = t("device.pack", { n: pack.pack });
      const charge = pack.soc !== null ? f.percent(pack.soc) : null;
      const details = [
        pack.low !== null || pack.high !== null ? cellText(f, pack.low, pack.high) : null,
        pack.watts !== null ? f.power(pack.watts, { signed: true }) : null,
        pack.celsius !== null ? f.temperature(pack.celsius) : null,
      ].filter(Boolean).join(" · ");
      const note = [pack.volts !== null ? f.voltage(pack.volts) : null, pack.amps !== null ? ampText(pack.amps, f, { signed: true }) : null].filter(Boolean).join(" · ");
      return { pack: pack.pack, label: details && charge ? `${name} · ${charge}` : name, text: details || charge, note };
    }),
  );
  const settings = $derived(
    Object.entries(d.settings || {})
      .filter(([, entry]) => entry && entry.reported)
      .map(([key, entry]) => ({
        key,
        label: translatedOr(`setting.${key}`, entry.label || key),
        reported: entry.reported_value ? translatedOr(`settingValue.${entry.reported_value}`, entry.reported) : entry.reported,
        desired: entry.desired && entry.desired_value ? translatedOr(`settingValue.${entry.desired_value}`, entry.desired) : entry.desired,
      })),
  );
  const assist = $derived(d.fullChargeAssist && d.fullChargeAssist.enabled && d.fullChargeAssist.has_battery ? d.fullChargeAssist : null);
  const assisted = $derived(assist ? assistView(assist) : null);
  const charging = $derived((d.targetW ?? 0) < 0);
  const diag = $derived(diagnosis(d));
  const stateRow = $derived(diag.rows.find((row) => row.id === "state") || null);
  const diagFacts = $derived(diag.rows.filter((row) => row.id !== "state"));
  const DIAGNOSIS_LABELS = {
    voltage: "device.batteryVoltage",
    current: "device.batteryCurrent",
    remaining: "device.remaining",
    wifi: "device.wifi",
  };
  const statesId = $props.id();
  const assistCharging = $derived(assisted?.status === "active");
  const packTempShown = $derived(d.hasBattery && d.packTemps.length > 0);
  const moreCount = $derived(
    [d.inputLimitW !== null, d.limitApplicable, d.packs !== null, packCharge.count > 1, cells.length > 0, packFlow !== null, d.temperatureC !== null, packTempShown].filter(Boolean).length,
  );
  let chosen = $state({});
  const kept = $derived(live.rememberSections ? readOpenSections() : {});

  /** Whether a fold is open: as its reader left it on this page, else as this browser kept it, else as it starts. */
  function isOpen(id, start = false) {
    return chosen[id] ?? keptOpen(kept, d.name, id) ?? start;
  }

  /** Keeps a fold as its reader left it, in the browser too while the dashboard remembers; the card opening or closing one itself is no choice. */
  function toggled(id, event, start = false) {
    const open = event.currentTarget.open;
    if (open === isOpen(id, start)) return;
    chosen[id] = open;
    if (live.rememberSections) keepOpen(d.name, id, open);
  }

  /** Hours and minutes under two days, as a device's own estimate reads best; days beyond. */
  function remainingText(minutes) {
    const whole = Math.round(minutes);
    if (whole >= 2 * 24 * 60) {
      const span = zoomSpan(whole * 60);
      return t(span.key, { n: f.number(span.n, Number.isInteger(span.n) ? 0 : 1) });
    }
    const hours = Math.floor(whole / 60);
    const rest = whole % 60;
    return [hours ? t("chart.span.h", { n: f.number(hours, 0) }) : "", rest || !hours ? t("chart.span.m", { n: f.number(rest, 0) }) : ""].filter(Boolean).join(" ");
  }

  function diagnosisText(row) {
    if (row.id === "voltage") return f.voltage(row.value);
    if (row.id === "current") return ampText(row.value, f, { signed: true });
    if (row.id === "remaining") return remainingText(row.value);
    if (row.id === "wifi") return `${MINUS}${f.number(Math.abs(row.value), 0)}\u00a0dBm`;
    return f.number(row.value);
  }
  const show = (value) => (d.online ? value : "—");
  const links = $derived(cardLinks(live.deviceLinks.devices[d.name], d.hasBattery && d.socReported));
</script>

<article class="card device" class:offline={state !== "online"} data-testid="device-card" data-device={d.name} data-state={state}>
  <div class="head">
    <div class="icon-tile c-inv"><Icon name="zap" /></div>
    <div class="title">
      <h2 class="name ellipsis">{d.name}</h2>
      {#if d.readOnly}<div class="sub">{t("device.telemetryOnly")}</div>{/if}
    </div>
    {#if links.head}
      <a class="icon-btn" href={links.head} target="_blank" rel="noopener noreferrer" title={t("flow.opens", { address: links.head })} aria-label={t("device.webPage", { name: d.name })} data-testid="device-link"><Icon name="external-link" size="sm" /></a>
    {/if}
    {#if state === "online"}
      <Status tone="c-ok" icon="circle-check" text={t("device.online")} />
    {:else if state === "offline"}
      <Status tone="c-warn" icon="wifi-off" text={t("device.offline")} />
    {:else}
      <Status tone="c-idle" icon="circle-pause" text={t("device.disabled")} />
    {/if}
  </div>

  {#if d.hasBattery && d.socReported}
    <div class="soc">
      <div>
        <div class="label">
          {t("device.battery")}
          {#if links.battery}
            <a class="battery-link" href={links.battery} target="_blank" rel="noopener noreferrer" title={t("flow.opens", { address: links.battery })} aria-label={t("device.batteryWebPage", { name: d.name })} data-testid="device-battery-link"><Icon name="external-link" size="sm" /></a>
          {/if}
        </div>
        <div class="soc-value num">{d.online ? f.percent(d.soc) : "—"}</div>
      </div>
      <div class="soc-meta num">
        {#if d.online}{t(`flow.${batteryDirection(d.batteryW)}`)} {f.power(d.batteryW, { signed: true })}{/if}
        {#if d.minSoc !== null && d.maxSoc !== null && d.maxSoc > 0}<br /><span class="muted">{t("device.socRange")} {f.percent(d.minSoc)}–{f.percent(d.maxSoc)}</span>{/if}
      </div>
    </div>
    <Bar value={d.online ? d.soc : null} label={`${d.name} ${t("flow.soc")}`} />
  {/if}

  <div class="facts main">
    {#if d.hasPv}<Fact label={t("device.solar")} icon="sun" tone="c-pv" value={show(f.power(d.pvW))} missing={!d.online || d.pvW === null} />{/if}
    <Fact label={t("device.output")} icon="zap" tone="c-out" value={show(f.power(d.outputW))} missing={!d.online || d.outputW === null} />
    {#if d.hasBattery}<Fact label={t("device.battery")} icon="battery-charging" tone="c-bat" value={show(f.power(d.batteryW, { signed: true }))} missing={!d.online || d.batteryW === null} />{/if}
    {#if d.gridW !== null}<Fact label={t("device.grid")} icon="utility-pole" tone="c-grid" value={show(f.power(d.gridW, { signed: true }))} />{/if}
    {#if !d.readOnly}
      {#if charging}
        <Fact label={t("device.charge")} icon="plug-zap" tone="c-grid" value={f.power(d.targetW, { signed: true })} />
      {:else}
        <Fact label={t("device.target")} icon="gauge" value={f.power(d.targetW)} missing={d.targetW === null} />
      {/if}
    {/if}
  </div>

  {#if moreCount}
    <details class="more" data-testid="device-more" open={isOpen("values")} ontoggle={(event) => toggled("values", event)}>
      <summary><Icon name="chevron-right" />{t("device.moreValues")} · {moreCount}</summary>
      <div class="facts two body">
        {#if d.inputLimitW !== null}<Fact label={t("device.inputLimit")} icon="plug-zap" value={f.power(d.inputLimitW)} />{/if}
        {#if d.limitApplicable}<Fact label={t("device.limit")} icon="sliders-horizontal" value={f.power(d.limitW)} missing={d.limitW === null} />{/if}
        {#if d.packs !== null}<Fact label={t("device.packs")} icon="battery" value={String(d.packs)} />{/if}
        {#if packCharge.count > 1}<Fact label={t("device.packCharge")} icon="battery-medium" tone="c-bat" value={show(chargeText(f, packCharge.low, packCharge.high))} missing={!d.online} />{/if}
        {#if cells.length}<Fact label={t("device.cells")} icon="battery-medium" tone="c-bat" value={cellText(f, cellsAll.low, cellsAll.high)} />{/if}
        {#if packFlow !== null}<Fact label={t("device.packPower")} icon="battery-charging" tone="c-bat" value={f.power(packFlow, { signed: true })} />{/if}
        {#if d.temperatureC !== null}<Fact label={t("device.inverterTemp")} icon="thermometer" value={show(f.temperature(d.temperatureC))} missing={!d.online} />{/if}
        {#if packTempShown}<Fact label={t("device.packTemp")} icon="thermometer" tone="c-bat" value={show(temperatureText(f, packTemps.low, packTemps.high))} missing={!d.online} />{/if}
      </div>
    </details>
  {/if}

  {#if packRows.length > 1}
    <details class="more" data-testid="device-cells" open={isOpen("packs")} ontoggle={(event) => toggled("packs", event)}>
      <summary><Icon name="chevron-right" />{t("device.packs")} · {packRows.length}</summary>
      <div class="facts body packs">
        {#each packRows as row (row.pack)}
          <Fact label={row.label} icon="battery-medium" tone="c-bat" value={row.text} note={row.note} />
        {/each}
      </div>
    </details>
  {/if}

  {#if diag.rows.length}
    <details class="more" data-testid="device-diagnosis" open={isOpen("diagnosis")} ontoggle={(event) => toggled("diagnosis", event)}>
      <summary><Icon name="chevron-right" />{t("device.diagnosis")}{#if diag.on.length}<span class="warn">{` · ${diag.on.length === 1 ? t(`series.${diag.on[0]}`) : t("device.statesOn", { n: diag.on.length })}`}</span>{/if}</summary>
      {#if stateRow}
        <div class="states" role="group" aria-labelledby={statesId}>
          <span class="states-label" id={statesId}>{t("device.batteryNotices")}</span>
          {#each stateRow.on as id (id)}<span class="pill on">{t(`series.${id}`)}</span>{:else}<span class="pill">{t("device.noNotice")}</span>{/each}
        </div>
      {/if}
      {#if diagFacts.length}
        <div class="facts body diag">
          {#each diagFacts as row (row.id)}
            <Fact label={t(DIAGNOSIS_LABELS[row.id])} value={show(diagnosisText(row))} missing={!d.online} />
          {/each}
        </div>
      {/if}
    </details>
  {/if}

  {#if d.hasPv && pvInputs.length > 1}
    <details class="more" data-testid="device-solar" open={isOpen("solar")} ontoggle={(event) => toggled("solar", event)}>
      <summary><Icon name="chevron-right" />{t("device.solar")} · {pvInputs.length}</summary>
      <div class="facts body">
        {#each d.pvInputsW as value, index (index)}
          {#if value !== null}<Fact label={`PV ${index + 1}`} icon="solar-panel" tone="c-pv" value={f.power(value)} />{/if}
        {/each}
      </div>
    </details>
  {/if}

  {#if d.firmwareApplicable}
    <details class="more" data-testid="device-firmware" open={isOpen("firmware")} ontoggle={(event) => toggled("firmware", event)}>
      <summary><Icon name="chevron-right" />{t("device.firmware")}</summary>
      <div class="facts two body">
        {#each firmwareFacts(d.raw) as fact (fact.label)}
          <Fact label={t(fact.label)} value={tv(fact.value)} />
        {/each}
      </div>
    </details>
  {/if}

  {#if settings.length}
    <details class="more" data-testid="device-settings" open={isOpen("settings")} ontoggle={(event) => toggled("settings", event)}>
      <summary><Icon name="chevron-right" />{t("device.settings")}</summary>
      <div class="facts two body">
        {#each settings as entry (entry.key)}
          <Fact label={entry.label} value={entry.desired ? `${entry.reported} → ${entry.desired}` : entry.reported} />
        {/each}
      </div>
    </details>
  {/if}

  {#if assist}
    <details class="more" data-testid="device-assist" open={isOpen("assist", assistCharging)} ontoggle={(event) => toggled("assist", event, assistCharging)}>
      <summary><Icon name="chevron-right" />{t("device.fullCharge")}<span class="assist-state {ASSIST[assisted.status] || 'c-idle'}" data-testid="assist-state">{` · ${t(`assist.${assisted.status}`)}`}</span></summary>
      <div class="assist inner body">
        {#if assist.message}<p class="note" lang="en">{assist.message}</p>{/if}
        {#each assisted.description as key (key)}<p class="note">{t(key)}</p>{/each}
        <div class="facts two" data-testid="assist-facts">
          {#each assisted.facts as fact (fact.label)}
            <Fact
              label={t(fact.label)}
              wrap={Boolean(fact.firmware)}
              value={fact.firmware ? t("assist.firmwareValue", { soc: tv(fact.firmware.socGuard), ac: tv(fact.firmware.acPath) }) : fact.key ? t(fact.key) : "days" in fact ? (fact.days === null ? "—" : t("assist.days", { n: fact.days })) : fact.time ? f.dateTime(fact.time) : "—"}
            />
          {/each}
        </div>
      </div>
    </details>
  {/if}

  {#if state === "offline"}
    <p class="note"><Icon name="info" />{t("device.excluded")}</p>
  {:else if state === "disabled"}
    <p class="note"><Icon name="info" />{t("device.disabledNote")}</p>
  {:else if d.readOnly}
    <p class="note"><Icon name="info" />{t("device.telemetryNote")}</p>
  {/if}
</article>

<style>
  .device { display: flex; flex-direction: column; gap: var(--s4); container-type: inline-size; }
  @container (max-width: 405px) { .facts.two { grid-template-columns: minmax(0, 1fr); } }
  .facts.main { grid-auto-flow: dense; }
  .facts.packs { grid-template-columns: minmax(0, 1fr); }
  .device.offline { border-style: dashed; }
  .head { display: flex; gap: var(--s3); align-items: center; }
  .battery-link { display: inline-grid; place-items: center; vertical-align: middle; width: 24px; height: 24px; margin-left: 2px; border-radius: 8px; color: var(--m-muted); }
  .battery-link:hover { color: var(--m-text); background: var(--m-surface-1); }
  .title { flex: 1; min-width: 0; }
  .name { font-weight: 640; font-size: 16px; margin: 0; }
  .sub { color: var(--m-muted); font-size: 12.5px; }
  .soc { display: flex; align-items: flex-end; justify-content: space-between; gap: 8px; margin-bottom: -6px; }
  .label { font-size: 12.5px; color: var(--m-muted); display: inline-flex; gap: 6px; align-items: center; }
  .soc-value { font-size: 30px; font-weight: 680; letter-spacing: -0.03em; }
  .soc-meta { font-size: 12px; color: var(--m-muted); text-align: right; }
  details.more { margin-top: 0; }
  summary .warn { color: var(--m-warn); }
  .facts.diag { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .states { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; padding: 6px 0 10px; }
  .states-label { color: var(--m-muted); font-size: 12.5px; margin-right: 2px; }
  .states .pill { height: 24px; padding: 0 10px; }
  .states .pill.on { color: var(--m-warn); border-color: var(--m-warn); }
  .assist { display: flex; flex-direction: column; gap: var(--s3); }
  .assist .note { margin-top: 0; }
  summary .assist-state { color: var(--c); }
  summary .assist-state.c-idle { color: var(--m-muted); }
  .note { margin-top: 0; }
</style>

<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import Icon from "../../../shared/ui/Icon.svelte";
  import Status from "../../../shared/ui/Status.svelte";
  import ConfirmDialog from "../../../shared/ui/ConfirmDialog.svelte";
  import { t, tn } from "../i18n/i18n.svelte.js";
  import { settings, setHardwareValues } from "../state/settings.svelte.js";
  import { discovery, search, scanManually, clearResults, ignore, progressPercent } from "../state/discovery.svelte.js";
  import {
    addFound,
    brokerProfile,
    buildReview,
    configuredFor,
    entryBroker,
    proposalBroker,
    externalDeviceFromProposal,
    isControlDowngrade,
    isExternalProposal,
    issuedPhysicalIdentity,
    itemAction,
    readOnlyKind,
    itemKey,
    meterFromProposal,
    mqttDeviceFromProposal,
    proposalIdentity,
    proposalRole,
    proposalTopic,
    switchTransport,
    keptIndex,
    REVIEW_STATUS,
    switchOnKept,
    activateConnection,
    samePaths,
    transportTarget,
    identitiesMatch,
    updateAddress,
    useExternalConnection,
  } from "../lib/discovery.js";
  import { connectionSource, meterSetUp, parkGridMeter, reasonKey } from "../lib/devices.js";

  let { config } = $props();


  let manual = $state("");
  let manualError = $state("");
  let replacing = $state.raw(null);
  let switching = $state.raw(null);

  const catalog = $derived(config.catalog);
  const draft = $derived(settings.draft);
  const saved = $derived(settings.saved?.draft);
  const review = $derived(discovery.searched ? buildReview(Object.values(discovery.found), discovery.proposals, draft, saved) : []);
  const counts = $derived(review.reduce((all, item) => ({ ...all, [item.state]: (all[item.state] || 0) + 1 }), {}));
  const busy = $derived(discovery.running || discovery.scanning);
  const percent = $derived(progressPercent(discovery.progress, discovery.scans));
  const current = $derived(discovery.scans.find((scan) => scan.status === "running" && scan.total_hosts > 0) || null);

  function reasonOf(proposal) {
    return t(reasonKey(proposal?.control_block_reason || proposal?.output_control_reason));
  }

  function sourceLabel(source) {
    if (source === "zendure_mqtt" || source === "zendure_cloud_mqtt") return t("settings.source.zendure_cloud_mqtt");
    if (source === "local_mqtt") return t("settings.source.local_mqtt");
    if (source === "local_api") return t("settings.kind.local_api");
    return "";
  }

  function title(item) {
    if (item.proposal) return item.proposal.display_name || t("discovery.mqttDevice");
    if (item.role === "grid_meter") return t("discovery.title.gridMeter");
    if (item.role === "read_only_device") return t("discovery.title.readOnly");
    return t("discovery.title.inverter");
  }

  function label(item) {
    if (item.proposal) return [item.proposal.catalog_label || item.proposal.hardware_generation_label || item.proposal.hardware_generation || "Zendure MQTT", item.proposal.alternative_layout ? t("devices.mqtt.alternativeLayout") : ""].filter(Boolean).join(" · ");
    if (item.role === "grid_meter") return t("devices.grid.title");
    if (item.configured) return item.configured.name || t("discovery.configured");
    return item.discovered?.display_name || item.discovered?.model || t("devices.model.local");
  }

  function meta(item) {
    if (item.proposal) {
      const p = item.proposal;
      return [p.serial_number || p.device_id || "", sourceLabel(p.connection_source), proposalBroker(p)].filter(Boolean).join(" · ");
    }
    const found = item.discovered || {};
    const configured = item.configured || {};
    const serial = found.serial_number || configured.sn || configured.serial || "";
    return [found.ip || configured.ip || "", serial ? `SN ${serial}` : t("devices.serialMissing"), found.api_family || configured.api_family || "", found.device_type || configured.type || ""].filter(Boolean).join(" · ");
  }

  function relationship(item) {
    if (item.state === "kept") {
      const index = keptIndex(item, draft);
      const active = samePaths(draft?.devices || [], index).find((position) => position !== index && draft.devices[position]?.enabled !== false);
      return active === undefined ? t("discovery.keptOff") : t("discovery.keptFor", { name: draft.devices[active].name || t("settings.unnamed") });
    }
    if (item.state !== "transport") return "";
    const configured = configuredFor(item, draft);
    const via = entryBroker(configured, draft) || sourceLabel(connectionSource(configured)) || "—";
    return configured ? t("discovery.alreadyAs", { name: configured.name || t("settings.unnamed"), via }) : "";
  }

  function apply(item, action) {
    const devices = draft?.devices || [];
    let result = null;
    if (action.kind === "kept") {
      result = switchOnKept(devices, item, draft, catalog);
      if (result?.devices) setHardwareValues({ devices: result.devices });
      return;
    }
    if (item.proposal) {
      const proposal = item.proposal;
      if (action.kind === "meter") {
        offerMeter(meterOf(proposal));
        return;
      }
      if (action.kind === "addProposal") result = { devices: [...devices, mqttDeviceFromProposal(proposal, devices, catalog)] };
      else if (action.kind === "addExternal") result = { devices: [...devices, externalDeviceFromProposal(proposal, devices)] };
      else if (action.kind === "externalConnection") result = useExternalConnection(devices, proposal);
      else if (action.kind === "switch") {
        offerSwitch(item);
        return;
      }
    } else if (action.kind === "add") {
      result = addFound(draft, item, catalog);
      if (result?.grid_meter) {
        offerMeter(result.grid_meter);
        return;
      }
    } else if (action.kind === "updateAddress") {
      result = updateAddress(devices, item);
    } else if (action.kind === "switch") {
      offerSwitch(item);
      return;
    }
    if (!result) return;
    const changes = {};
    if (result.devices) changes.devices = result.devices;
    if (result.grid_meter) changes.grid_meter = result.grid_meter;
    setHardwareValues(changes);
  }

  /**
   * The inverter moves to the found connection; ``keep`` keeps the one it
   * leaves as a switched-off entry, so it can go back without setting it up
   * again (#430). Only one path to it is ever active.
   */
  function switchConnection(item, keep) {
    const devices = draft?.devices || [];
    const options = { keep };
    const result = item.proposal
      ? switchTransport(devices, proposalIdentity(item.proposal), String(item.proposal.connection_source || "") === "zendure_cloud_mqtt" ? "zendure_mqtt" : "local_mqtt", { proposal: item.proposal }, catalog, options)
      : switchTransport(devices, issuedPhysicalIdentity(item.configured), item.targetSource || "local_api", { discovered: item.discovered }, catalog, options);
    if (result?.devices) setHardwareValues({ devices: result.devices });
  }

  /** A switch asks whether to keep the connection left only for an inverter the settings hold; a new one has none to keep. */
  function offerSwitch(item) {
    const devices = draft?.devices || [];
    const identity = item.proposal ? proposalIdentity(item.proposal) : issuedPhysicalIdentity(item.configured);
    const probe = { physical_device_id: identity };
    const index = transportTarget(devices, devices.map((device, position) => (identitiesMatch(device, probe) ? position : -1)).filter((position) => position >= 0));
    if (index >= 0 && devices[index]?.original_name) switching = item;
    else switchConnection(item, false);
  }

  function meterOf(proposal) {
    const mapping = meterFromProposal(proposal);
    if (!mapping) return null;
    const broker = brokerProfile(proposal, mapping.mqtt);
    return broker.ref ? { ...mapping, broker } : mapping;
  }

  /** A found meter: in place of a set-up active one only after asking whether to keep that one switched off (#430). */
  function offerMeter(meter) {
    if (!meter) return;
    if (meterSetUp(draft?.grid_meter)) replacing = meter;
    else adoptMeter(meter, false);
  }

  /** The found meter in the active one's place; ``keep`` keeps the active one switched off beside it, else the found one takes the active one's stored entry, keys added by hand included. */
  function adoptMeter(meter, keep) {
    const current = draft?.grid_meter;
    if (keep) setHardwareValues(parkGridMeter(draft, { present: true, ...meter }));
    else setHardwareValues({ grid_meter: current?.source ? { ...meter, source: current.source } : meter });
  }

  async function runManual(event) {
    event.preventDefault();
    manualError = await scanManually(manual);
  }

  function failures() {
    const causes = [...discovery.causes];
    return causes.length > 3 ? `${causes.slice(0, 3).join("; ")}; …` : causes.join("; ");
  }
</script>

<div class="discovery" data-testid="discovery">
  <div class="row-wrap controls">
    <button class="btn" type="button" onclick={() => search(draft)} disabled={busy} data-testid="discovery-start"><Icon name={discovery.running ? "loader" : "search"} size="sm" />{discovery.running ? t("discovery.searching") : t("discovery.start")}</button>
    <form class="manual" onsubmit={runManual}>
      <input class="input num" type="text" inputmode="decimal" placeholder="192.168.1.0/24" aria-label={t("discovery.manualLabel")} bind:value={manual} data-testid="discovery-manual" />
      <button class="btn secondary small" type="submit" disabled={busy}>{t("discovery.scan")}</button>
    </form>
    {#if discovery.searched}<button class="btn secondary small" type="button" onclick={clearResults} disabled={busy} data-testid="discovery-clear"><Icon name="eraser" size="sm" />{t("discovery.clear")}</button>{/if}
  </div>
  {#if manualError}<p class="form-error">{t(`discovery.target.${manualError}`)}</p>{/if}
  <p class="muted small">{t("discovery.lead")}</p>

  {#if discovery.progress.total}
    <div class="progress" role="status">
      <div class="track"><div class="fill" style:width={`${percent}%`}></div></div>
      <span class="muted small num">{t("discovery.progress", { done: discovery.progress.done + discovery.progress.failed, total: discovery.progress.total, active: discovery.progress.active, found: Object.keys(discovery.found).length, failed: discovery.progress.failed })}{#if current}{` · ${current.cidr} ${current.checked_hosts}/${current.total_hosts}`}{/if}</span>
    </div>
  {/if}
  {#if discovery.outcome}
    <p class="note" class:warn={["warnings", "manualWarnings", "failed"].includes(discovery.outcome)} data-testid="discovery-outcome">
      <Icon name={["warnings", "manualWarnings", "failed"].includes(discovery.outcome) ? "triangle-alert" : "info"} />
      <span>{t(`discovery.outcome.${discovery.outcome}`)}{#if ["warnings", "manualWarnings"].includes(discovery.outcome) && discovery.causes.length}{" "}<span lang="en">({failures()})</span>{/if}{#if discovery.cloudSkipped && discovery.outcome === "done"}{" "}{t("discovery.cloudSkipped")}{/if}</span>
    </p>
  {/if}

  {#if discovery.searched && !discovery.running && review.length}
    <p class="summary num" data-testid="discovery-summary">{t("discovery.summary", { found: counts.found || 0, new: counts.new || 0, missing: counts.missing || 0, moved: counts.conflict || 0 })}{#if counts.added}{t("discovery.summaryAdded", { added: counts.added })}{/if}</p>
  {/if}

  {#if review.length}
    <ul class="items" data-testid="discovery-items">
      {#each review as item, index (`${itemKey(item)}-${index}`)}
        {@const key = itemKey(item)}
        {@const action = itemAction(item, draft, discovery.ignored.includes(key))}
        {@const downgrade = isControlDowngrade(item, draft)}
        {@const note = relationship(item)}
        <li class="item inner" data-state={item.state} data-role={item.proposal ? proposalRole(item.proposal) : item.role}>
          <div class="head">
            <div class="words">
              <span class="name">{title(item)}</span>
              <span class="muted small">{label(item)}</span>
              <span class="muted small num">{meta(item)}</span>
            </div>
            <Status tone={["found", "added"].includes(item.state) ? "c-ok" : ["missing", "identity_conflict", "unavailable"].includes(item.state) ? "c-warn" : "c-acc"} text={discovery.ignored.includes(key) ? t("discovery.status.ignored") : t(`discovery.status.${REVIEW_STATUS[item.state] || "new"}`)} />
          </div>
          {#if item.proposal}
            {#if proposalRole(item.proposal) === "grid_meter"}
              <p class="muted small">{item.state === "unavailable" ? t("discovery.note.meterUnavailable") : t("discovery.note.meter", { topic: proposalTopic(item.proposal) })}</p>
            {:else if item.proposal.output_control_supported}
              <p class="muted small">{t("discovery.note.controllable")}</p>
            {:else if isExternalProposal(item.proposal)}
              <p class="muted small">{t("discovery.note.external")}</p>
            {:else}
              <p class="muted small">{t("discovery.note.readOnly", { reason: reasonOf(item.proposal) })}</p>
            {/if}
            {#if item.state === "identity_conflict"}<p class="note warn"><Icon name="triangle-alert" />{t("discovery.note.identityConflict")}</p>{/if}
          {:else if item.role === "read_only_device"}
            <p class="muted small">{t(readOnlyKind(item) === "opendtu_http" ? "discovery.note.opendtu" : "discovery.note.e3dc")}</p>
            {#if item.state === "unavailable"}<p class="note warn"><Icon name="triangle-alert" />{t("discovery.note.opendtuSerial")}</p>{/if}
            {#if item.doubts?.length}<p class="note warn"><Icon name="triangle-alert" />{t("discovery.note.opendtuDoubt", { names: item.doubts.join(", ") })}</p>{/if}
          {/if}
          {#if note}<p class="muted small">{note}</p>{/if}
          {#if downgrade}<p class="note warn"><Icon name="triangle-alert" />{t("discovery.note.downgrade", { reason: reasonOf(item.proposal) })}</p>{/if}
          <div class="row-wrap actions">
            <button class="btn small" class:secondary={action.disabled} type="button" disabled={action.disabled} onclick={() => apply(item, action)} data-testid="discovery-action">{t(`discovery.action.${action.label}`)}</button>
            {#if !item.proposal && ["new", "conflict"].includes(item.state) && !action.disabled}
              <button class="btn secondary small" type="button" onclick={() => ignore(key)} data-testid="discovery-ignore">{t("discovery.ignore")}</button>
            {/if}
          </div>
        </li>
      {/each}
    </ul>
  {:else if discovery.searched && !busy}
    <p class="muted">{t("discovery.none")}</p>
  {/if}
</div>

<ConfirmDialog
  open={Boolean(replacing)}
  title={t("discovery.meterChoiceTitle")}
  lines={[t("discovery.meterChoice")]}
  confirmLabel={t("discovery.keepCurrent")}
  altLabel={t("discovery.replaceIt")}
  onconfirm={() => { const meter = replacing; replacing = null; if (meter) adoptMeter(meter, true); }}
  onalt={() => { const meter = replacing; replacing = null; if (meter) adoptMeter(meter, false); }}
  oncancel={() => (replacing = null)}
/>

<ConfirmDialog
  open={Boolean(switching)}
  title={t("discovery.switchTitle")}
  lines={[t("discovery.switchKeep")]}
  confirmLabel={t("discovery.keepCurrent")}
  altLabel={t("discovery.replaceIt")}
  onconfirm={() => { const item = switching; switching = null; if (item) switchConnection(item, true); }}
  onalt={() => { const item = switching; switching = null; if (item) switchConnection(item, false); }}
  oncancel={() => (switching = null)}
/>

<style>
  .discovery { display: flex; flex-direction: column; gap: var(--s3); }
  .controls { gap: var(--s2); align-items: center; }
  .manual { display: flex; gap: var(--s2); flex: 1 1 260px; min-width: 0; }
  .manual .input { flex: 1; }
  .small { font-size: 12.5px; overflow-wrap: anywhere; }
  .progress { display: flex; flex-direction: column; gap: 4px; }
  .track { height: 6px; border-radius: 999px; background: var(--m-surface-3); overflow: hidden; }
  .fill { height: 100%; background: var(--m-accent); transition: width 0.3s; }
  .summary { margin: 0; font-weight: 560; }
  .items { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--s2); }
  .item { display: flex; flex-direction: column; gap: var(--s2); }
  .head { display: flex; align-items: flex-start; gap: var(--s3); }
  .words { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
  .name { font-weight: 600; }
  .item p { margin: 0; }
  .actions { gap: var(--s2); }
</style>

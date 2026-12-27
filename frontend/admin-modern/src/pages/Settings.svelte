<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import { tick } from "svelte";
  import Card from "../../../shared/ui/Card.svelte";
  import { unreadableInput } from "../../../shared/lib/forms.js";
  import Icon from "../../../shared/ui/Icon.svelte";
  import Empty from "../../../shared/ui/Empty.svelte";
  import Status from "../../../shared/ui/Status.svelte";
  import Segmented from "../../../shared/ui/Segmented.svelte";
  import SearchField from "../../../shared/ui/SearchField.svelte";
  import ConfirmDialog from "../../../shared/ui/ConfirmDialog.svelte";
  import Dialog from "../../../shared/ui/Dialog.svelte";
  import ControlState from "../widgets/ControlState.svelte";
  import StaleNote from "../widgets/StaleNote.svelte";
  import SettingField from "../widgets/SettingField.svelte";
  import CatalogText from "../widgets/CatalogText.svelte";
  import SettingsSection from "../widgets/SettingsSection.svelte";
  import DefaultsOverview from "../widgets/DefaultsOverview.svelte";
  import DevicesEditor from "../widgets/DevicesEditor.svelte";
  import DiscoveryPanel from "../widgets/DiscoveryPanel.svelte";
  import SourcesPanel from "../widgets/SourcesPanel.svelte";
  import MqttBrokerCard from "../widgets/MqttBrokerCard.svelte";
  import MqttMappingPanel from "../widgets/MqttMappingPanel.svelte";
  import ConsumerHistoryQuestions from "../widgets/ConsumerHistoryQuestions.svelte";
  import RestartEms from "../widgets/RestartEms.svelte";
  import { findProposal } from "../state/mqtt.svelte.js";
  import { removeDevice } from "../lib/devices.js";
  import { emsPlace, mappedIndex, withMappedDevice, withRenamedDevice } from "../lib/mqtt.js";
  import { t, tn, catalogText } from "../i18n/i18n.svelte.js";
  import { system, ensure, reload } from "../state/system.svelte.js";
  import { inEffectAfter } from "../lib/services.js";
  import { settings, setValue, setHardwareValues, discard, discardHardware, previewDraft, applyDraft, applyNow, operatingLine } from "../state/settings.svelte.js";
  import { EDIT_TABS, featureGroups, arrivalFocus, changeGroups, sectionAddress, departureMatches, departures, operatingSkipped, restartNeeded, fieldMatches, levelled, openHistory, previewValue, safetyBlocks, sharedRisk, tabSections } from "../lib/settings.js";
  import { errorView } from "../lib/errors.js";
  import { href } from "../app/router.svelte.js";

  ensure("config");

  const TABS = ["features", "addons", ...EDIT_TABS.filter((name) => name !== "features"), "devices", "defaults"];

  /** The tab in the address, #/settings/<tab>, so another page can open one. */
  function hashTab() {
    const part = (globalThis.location?.hash || "").replace(/^#\/?/, "").split(/[?/]/)[1];
    return TABS.includes(part) ? part : "features";
  }

  /** A section in the address, #/settings/<tab>/<section>, opened and scrolled to, as the dashboard's Forecast page asks for its own. */
  function hashSection() {
    return (globalThis.location?.hash || "").replace(/^#\/?/, "").split(/[?/]/)[2] || null;
  }

  let tab = $state(hashTab());
  let opened = $state(hashSection());
  let arrived = null;
  let query = $state("");
  const shownText = (text) => catalogText(text).text;
  let backup = $state(true);
  let confirmApply = $state(false);

  const config = $derived(system.config.data);
  const ok = $derived(config?.status === "ok");
  const devices = $derived(Array.isArray(settings.draft?.devices) ? settings.draft.devices : []);
  const values = $derived(settings.draft?.features || {});
  const searching = $derived(query.trim() !== "");

  /**
   * A mapped device and its EMS device are one thing: saving the mapping adds
   * the device, or moves it to the mapping's broker, a new label renames it and
   * removing the mapping can remove it. Each change is written to the config at
   * once; with other changes waiting it joins them, and the bar below saves
   * all. This page can restart EMS, so the panel offers the restart a change
   * waits for.
   */
  const mqttAdoption = {
    restartable: true,
    get direct() {
      return !settings.changes;
    },
    get restart() {
      return applied ? { needed: restartWaits, since: applied.at } : null;
    },
    get busy() {
      return settings.applying;
    },
    state(device, connection) {
      const saved = emsPlace(settings.editable?.devices, device.id, connection);
      if (saved === "there") return "saved";
      const waiting = settings.changes ? emsPlace(devices, device.id, connection) : null;
      if (waiting === "there") return "draft";
      return saved || waiting ? "elsewhere" : null;
    },
    name(device) {
      return (current().devices || [])[mappedIndex(current().devices, device.id)]?.name || "";
    },
    renamable(device, label) {
      return Boolean(withRenamedDevice(current().devices, device.id, label));
    },
    async add(device) {
      const proposal = await findProposal(device.id, device.broker_ref);
      if (!proposal) return { state: "missing" };
      return write((draft) => devicesChange(withMappedDevice(draft.devices, proposal, device.label || device.id)));
    },
    rename(device, label) {
      return write((draft) => devicesChange(withRenamedDevice(draft.devices, device.id, label)));
    },
    remove(device) {
      return write((draft) => {
        const index = mappedIndex(draft.devices, device.id);
        return index < 0 ? null : removeDevice(draft, index);
      });
    },
  };

  /** A direct write that touches a consumer's recorded values waits here for the reader's answers. */
  let historyAsk = $state(null);

  function askHistory(questions) {
    return new Promise((resolve) => {
      historyAsk = { questions, answers: {}, resolve };
    });
  }

  function closeHistory(answers) {
    historyAsk?.resolve(answers);
    historyAsk = null;
  }

  // Leaving the page answers nothing, so the write waiting on it ends.
  $effect(() => () => closeHistory(null));

  /** An answer in the review joins the draft, which is then reviewed again once no review runs. */
  let reviewAgain = $state(false);

  function answerHistory(name, value) {
    setHardwareValues({ consumer_history: { ...historyAnswers, [name]: value } });
    reviewAgain = true;
  }

  $effect(() => {
    if (!reviewAgain || settings.previewing) return;
    reviewAgain = false;
    previewDraft();
  });

  /** The device list a change is made on: the saved one, or the draft while it holds other changes. */
  function current() {
    return (settings.changes ? settings.draft : settings.editable) || {};
  }

  function devicesChange(next) {
    return next ? { devices: next } : null;
  }

  async function write(build) {
    if (settings.changes) {
      const changes = build(settings.draft);
      if (changes) setHardwareValues(changes);
      return { state: "draft" };
    }
    const result = await applyNow(build, { decide: askHistory });
    if (result.ok) return { state: result.applied ? "saved" : "unchanged" };
    return result.reason ? { state: result.reason } : { state: "failed", error: result.error };
  }

  let unreadableNote = $state(false);

  $effect(() => {
    settings.draft;
    unreadableNote = false;
  });

  /**
   * Runs ``next`` unless a number on the page could not be read: the draft
   * still holds the value before it, so checking or saving it would not be
   * what the page shows. The change bar says so, since the field may be folded.
   */
  function readable(next) {
    unreadableNote = Boolean(unreadableInput(document));
    if (!unreadableNote) next();
  }

  function sectionFields(section) {
    const levels = levelled(section);
    return [...levels.normal, ...levels.advanced, ...levels.expert];
  }
  function matchingSections(name) {
    return tabSections(config, name).filter((section) => !searching || sectionFields(section).some((field) => fieldMatches(field, query, shownText)));
  }
  const blocks = $derived(ok ? safetyBlocks(config).map((block) => ({ ...block, fields: block.fields.filter((field) => fieldMatches(field, query, shownText)) })).filter((block) => block.fields.length) : []);
  const hits = $derived.by(() => {
    if (!ok || !searching) return {};
    const count = (sections) => sections.reduce((sum, section) => sum + sectionFields(section).filter((field) => fieldMatches(field, query, shownText)).length, 0);
    return { features: count(tabSections(config, "features")), expert: count(tabSections(config, "expert")), safety: blocks.reduce((sum, block) => sum + block.fields.length, 0) };
  });
  const departed = $derived(ok ? departures(config).map((group) => ({ ...group, rows: group.rows.filter((row) => departureMatches(group, row, query, shownText)) })).filter((group) => group.rows.length) : []);
  const departedCount = $derived(departed.reduce((sum, group) => sum + group.rows.length, 0));
  const TAB_LOOKS = { features: { icon: "toggle-right", tone: "c-out" }, addons: { icon: "boxes", tone: "c-grid" }, safety: { icon: "shield-check", tone: "c-soc" }, expert: { icon: "wrench", tone: "c-pv" }, devices: { icon: "zap", tone: "c-inv" }, defaults: { icon: "file-cog", tone: "c-acc" } };
  const tabLabel = (value) => {
    if (value === "defaults") return `${t("settings.tab.defaults")} (${departedCount})`;
    return searching && !["devices", "addons"].includes(value) ? `${t(`settings.tab.${value}`)} (${hits[value] || 0})` : t(`settings.tab.${value}`);
  };
  const tabOptions = $derived(TABS.map((value) => ({ value, ...TAB_LOOKS[value], label: tabLabel(value) })));

  const preview = $derived(settings.preview);
  const groups = $derived(changeGroups(preview?.diff));
  const notes = $derived([...(preview?.validation?.errors || []), ...(preview?.validation?.warnings || [])].map((item) => item?.message).filter(Boolean));
  const stale = $derived(Boolean(preview) && !settings.fresh);
  const unreadable = $derived(preview && preview.status !== "ok" && !preview.validation ? preview : null);
  const history = $derived(preview?.consumer_history || []);
  const historyAnswers = $derived({
    ...Object.fromEntries(history.filter((question) => question.answered).map((question) => [question.name, question.answer])),
    ...(settings.draft?.consumer_history || {}),
  });
  const canApply = $derived(settings.reviewed && preview?.changed === true && !settings.applying && !openHistory(preview).length);
  const applied = $derived(settings.applied);
  const needsRestart = $derived(restartNeeded(applied?.diff, applied?.result));
  const notTaken = $derived(operatingSkipped(applied?.result));
  const restartWaits = $derived(needsRestart && inEffectAfter(system.plan.data, system.plan.askedAt, applied?.at ?? 0) !== true);
  const rollback = $derived(settings.applyError?.payload?.credential_rollback || settings.applyError?.credential_rollback || null);

  /** The device whose card the Devices tab opens at a field, as Show asked. */
  let focus = $state(null);

  function choose(value) {
    focus = null;
    opened = null;
    tab = value;
    globalThis.history?.replaceState(null, "", `${href("settings")}/${value}`);
  }

  function shownAt(row, index) {
    if (row.device !== undefined) return index < 0 ? "[data-testid=\"devices-editor\"]" : `[data-device$="-${index}"] [data-path="${row.field.path}"]`;
    if (row.section !== undefined) return `[data-section="${row.section}"]`;
    return `[data-path="${row.field.path}"]`;
  }

  /**
   * A departure's field on the tab that edits it: a setting found by its path,
   * a section's switch at the head of its section, a device's field in its
   * opened card. The field is scrolled to and takes the focus.
   */
  async function show(row) {
    query = row.search;
    choose(row.tab);
    const index = row.device === undefined ? -1 : devices.findIndex((device) => device?.original_name === row.device);
    if (index >= 0) focus = { device: index, path: row.field.path };
    await tick();
    const place = document.querySelector(shownAt(row, index));
    place?.scrollIntoView({ block: "center" });
    place?.querySelector("input, select")?.focus({ preventScroll: true });
  }

  /**
   * Arrived at a section by its address: its head is scrolled to the middle,
   * clear of the sticky top bar, and the focus lands where arrivalFocus says.
   * It reads the address first, so it runs again for the next one.
   */
  $effect(() => {
    const target = opened;
    if (!ok || !target || arrived === target) return;
    arrived = target;
    tick().then(() => {
      const section = tabSections(config, tab).find((item) => item.id === target);
      const place = document.querySelector(`[data-section="${CSS.escape(target)}"]`);
      if (!section || !place) return;
      place.querySelector(".head")?.scrollIntoView({ block: "center" });
      place.querySelector(arrivalFocus(section, settings.draft?.features || {}))?.focus({ preventScroll: true });
    });
  });

  $effect(() => {
    const follow = () => {
      focus = null;
      tab = hashTab();
      opened = hashSection();
      arrived = null;
    };
    globalThis.addEventListener("hashchange", follow);
    return () => globalThis.removeEventListener("hashchange", follow);
  });
</script>

{#snippet failure(error)}
  {@const view = errorView(error, t)}
  <p class="form-error" lang={view.lang}>{view.text}</p>
{/snippet}

{#snippet safetyBlock(block)}
  {@const risk = sharedRisk(block.fields)}
  <div class="block" data-group={block.id}>
    <h3 class="sub"><CatalogText text={block.title} /></h3>
    {#if block.summary}<p class="muted small"><CatalogText text={block.summary} /></p>{/if}
    {#if risk}<p class="note warn"><Icon name="triangle-alert" />{t(`settings.risk.${risk}.shared`)}</p>{/if}
    <div class="fields">
      {#each block.fields as field (field.path)}
        <SettingField {field} value={values[field.path]} operating={operatingLine(config.operating, field.path)} hideRisk={Boolean(risk)} onchange={(value) => setValue(field, value)} />
      {/each}
    </div>
  </div>
{/snippet}

{#if config && system.config.error}<div class="span-12"><StaleNote resource={system.config} /></div>{/if}
{#if !config && system.config.loading}
  <div class="span-12"><Empty text={t("common.loading")} icon="loader" /></div>
{:else if system.config.error && !config}
  <div class="span-12"><Empty error {...errorView(system.config.error, t)} /></div>
{:else if config && !ok}
  <div class="span-12">
    <Empty error={config.status !== "missing"} icon="file-warning" text={t(`settings.config.${config.status === "missing" ? "missing" : "invalid"}`)}>
      {#if config.message}<span class="muted" lang="en">{" "}{config.message}</span>{/if}
    </Empty>
  </div>
{:else if ok}
  {#snippet sectionCard(section)}<SettingsSection {section} {query} startOpen={section.id === opened} sectionHref={(id) => `${href("settings")}/${sectionAddress(config, id)}`} addonsHref={`${href("settings")}/addons`} />{/snippet}

  <div class="toolbar span-12">
    <Segmented large options={tabOptions} value={tab} label={t("settings.tabs")} onchange={choose} />
    <SearchField bind:value={query} label={t("settings.edit.search")} testid="settings-search" />
    <button class="icon-btn" type="button" onclick={() => reload("config")} disabled={system.config.loading} aria-label={t("common.refresh")} title={t("common.refresh")}><Icon name="refresh-cw" /></button>
  </div>

  {#if tab === "features" || tab === "expert"}
    {@const list = matchingSections(tab)}
    <Card icon={TAB_LOOKS[tab].icon} tone={TAB_LOOKS[tab].tone} title={t(`settings.tab.${tab}`)} subtitle={t(`settings.tab.${tab}.sub`)} span="span-12">
      {#if list.length}
        <div class="sections" data-testid={`settings-${tab}`}>
          {#if tab === "features"}
            {#each featureGroups(list) as group (group.id)}
              <div class="feature-group" data-feature-group={group.id}>
                <h3 class="feature-group-title">{t(`settings.featureGroup.${group.id}`)}</h3>
                <p class="feature-group-sub">{t(`settings.featureGroup.${group.id}.sub`)}</p>
              </div>
              {#each group.sections as section (section.id)}{@render sectionCard(section)}{/each}
            {/each}
          {:else}
            {#each list as section (section.id)}{@render sectionCard(section)}{/each}
          {/if}
        </div>
      {:else}
        <Empty text={t("settings.edit.noMatch")} icon="search" />
      {/if}
    </Card>
  {:else if tab === "addons"}
    <Card icon="radio-tower" tone="c-grid" title={t("mqtt.broker.title")} subtitle={t("mqtt.broker.sub")} span="span-12" guide="mqtt.broker">
      <MqttBrokerCard onsetup={() => choose("devices")} />
    </Card>
  {:else if tab === "safety"}
    <Card icon="toggle-right" tone="c-out" title={t("control.title")} subtitle={t("control.sub")} span="span-4">
      <ControlState control={config.summary?.control} operating={config.operating} />
    </Card>
    <Card icon="shield-check" tone="c-soc" title={t("settings.tab.safety")} subtitle={t("settings.tab.safety.sub")} span="span-8" guide="admin.safety">
      {#if blocks.length}
        <div class="blocks" data-testid="settings-safety">
          {#each blocks as block (block.id)}{@render safetyBlock(block)}{/each}
        </div>
      {:else}
        <Empty text={searching ? t("settings.edit.noMatch") : t("settings.edit.noSafety")} icon="shield-alert" />
      {/if}
    </Card>
  {:else if tab === "defaults"}
    <Card icon={TAB_LOOKS.defaults.icon} tone={TAB_LOOKS.defaults.tone} title={t("settings.defaults.title")} subtitle={t("settings.defaults.sub")} span="span-12">
      {#if settings.changes}<p class="note" role="note" data-testid="defaults-unsaved"><Icon name="info" /><span>{t("settings.defaults.unsaved")}</span></p>{/if}
      <DefaultsOverview groups={departed} {searching} onshow={show} />
    </Card>
  {:else}
    <Card icon="search" tone="c-out" title={t("discovery.title")} subtitle={t("discovery.sub")} span="span-12">
      <DiscoveryPanel {config} />
    </Card>
    <Card icon="radio-tower" tone="c-soc" title={t("sources.title")} subtitle={t("sources.sub")} span="span-12">
      <SourcesPanel />
    </Card>
    <Card icon="list-checks" tone="c-grid" title={t("mqtt.mapping.title")} subtitle={t("mqtt.mapping.sub")} span="span-12" guide="mqtt.mapping">
      <MqttMappingPanel adoption={mqttAdoption} />
    </Card>
    <Card icon="zap" tone="c-inv" title={t("settings.devices")} subtitle={tn("settings.devicesSub", devices.length)} span="span-12" guide="admin.devices">
      <DevicesEditor {config} {focus} />
    </Card>
  {/if}

  {#if settings.changes || preview || settings.previewError}
    <section class="changes span-12" aria-label={t("settings.edit.changesTitle")} data-testid="settings-changes" data-sticky-actions>
      <div class="change-bar">
        <span class="count" data-testid="change-count">{settings.changes ? tn("settings.edit.unsaved", settings.changes) : t("settings.edit.noUnsaved")}</span>
        <button class="btn secondary small" type="button" onclick={discard} disabled={!settings.changes || settings.applying || settings.previewing} data-testid="discard"><Icon name="rotate-ccw" size="sm" />{t("settings.edit.discard")}</button>
        <button class="btn small" type="button" onclick={() => readable(previewDraft)} disabled={settings.previewing || settings.applying || !settings.changes} data-testid="review"><Icon name="file-check" size="sm" />{settings.previewing ? t("settings.edit.reviewing") : t("settings.edit.review")}</button>
      </div>
      {#if unreadableNote}<p class="form-error" role="alert" data-testid="unreadable-number">{t("settings.edit.unreadable")}</p>{/if}
      {#if settings.hardwareStale}
        <p class="note warn" role="alert" data-testid="hardware-stale"><Icon name="triangle-alert" /><span>{t("devices.stale")}</span><button class="btn secondary small" type="button" onclick={discardHardware}>{t("devices.discardStale")}</button></p>
      {/if}
      {#if settings.previewError}{@render failure(settings.previewError)}{/if}
      {#if unreadable}
        {@render failure(unreadable)}
      {:else if preview}
        <div class="review" data-testid="settings-review">
          <p class="verdict">
            {#if preview.validation?.ok}<Status tone="c-ok" text={t("settings.edit.valid")} />{:else}<Status tone="c-fault" text={tn("settings.edit.invalid", (preview.validation?.errors || []).length)} />{/if}
            {#if stale}<span class="muted small">{t("settings.edit.stale")}</span>{/if}
          </p>
          {#if !groups.length}<p class="muted">{t("settings.edit.nothing")}</p>{/if}
          {#each groups as group (group.when)}
            <h3 class="sub">{t(`settings.edit.when.${group.when}`)} <span class="muted num">({group.rows.length})</span></h3>
            <ul class="diff">
              {#each group.rows as row, index (`${row.path}-${index}`)}
                <li data-kind={row.kind}><span class="path num">{row.path}</span><span class="value num">{#if row.kind === "changed"}{previewValue(row.before)} → {previewValue(row.after)}{:else if row.kind === "added"}+ {previewValue(row.after)}{:else}− {previewValue(row.before)}{/if}</span></li>
              {/each}
            </ul>
          {/each}
          {#each notes as note, index (index)}<p class="note warn"><Icon name="triangle-alert" /><span lang="en">{note}</span></p>{/each}
          {#if history.length}
            <h3 class="sub">{t("history.title")}</h3>
            <ConsumerHistoryQuestions questions={history} answers={historyAnswers} onanswer={answerHistory} />
          {/if}
          {#if preview.preview}
            <details class="generated">
              <summary>{t("settings.edit.generated")}</summary>
              <pre class="num">{JSON.stringify(preview.preview, null, 2)}</pre>
            </details>
          {/if}
          {#if preview.validation?.ok && preview.changed}
            <div class="apply">
              <label class="check"><input type="checkbox" bind:checked={backup} data-testid="apply-backup" />{t("settings.edit.backup")}</label>
              <button class="btn" type="button" onclick={() => readable(() => (confirmApply = true))} disabled={!canApply} data-testid="apply"><Icon name="save" size="sm" />{settings.applying ? t("settings.edit.applying") : t("settings.edit.apply")}</button>
            </div>
          {/if}
          {#if settings.applyError}{@render failure(settings.applyError)}{/if}
          {#if rollback}
            <p class="note warn" data-testid="credential-rollback"><Icon name="triangle-alert" /><span lang="en">{rollback.message}{#if rollback.failed_refs?.length}{" "}({rollback.failed_refs.join(", ")}){/if}</span></p>
          {/if}
        </div>
      {/if}
    </section>
  {/if}

  {#if applied && !settings.changes && !preview}
    <Card icon="circle-check" tone="c-ok" title={t("settings.edit.applied")} span="span-12">
      <div class="applied" data-testid="settings-applied">
        {#if applied.result?.changed === false}
          <p class="muted">{t("settings.edit.appliedNothing")}</p>
        {:else}
          <p><Icon name="circle-check" size="sm" /> {applied.result?.backup_path ? t("settings.edit.appliedBackup") : t("settings.edit.appliedNoBackup")}</p>
          {#if applied.result?.backup_path}<p class="muted small num" lang="en">{applied.result.backup_path}</p>{/if}
          {#if notTaken.length}<p class="note warn" data-testid="operating-skipped"><Icon name="triangle-alert" />{t("settings.edit.operatingSkipped", { paths: notTaken.join(", ") })}</p>{/if}
          {#if needsRestart}
            <RestartEms needed={restartWaits} since={applied.at} settled={t("settings.edit.inEffect")} />
          {:else if !notTaken.length}
            <p class="muted">{t("settings.edit.liveNow")}</p>
          {/if}
        {/if}
      </div>
    </Card>
  {/if}
{/if}

<Dialog open={Boolean(historyAsk)} title={t("history.title")} onclose={() => closeHistory(null)}>
  {#if historyAsk}
    <ConsumerHistoryQuestions questions={historyAsk.questions} answers={historyAsk.answers} onanswer={(name, value) => (historyAsk = { ...historyAsk, answers: { ...historyAsk.answers, [name]: value } })} />
  {/if}
  {#snippet actions()}
    <button class="btn secondary" type="button" onclick={() => closeHistory(null)}>{t("auth.cancel")}</button>
    <button class="btn" type="button" disabled={!historyAsk || historyAsk.questions.some((question) => !historyAsk.answers[question.name])} onclick={() => closeHistory(historyAsk.answers)} data-testid="history-confirm">{t("common.save")}</button>
  {/snippet}
</Dialog>
<ConfirmDialog
  open={confirmApply}
  title={t("settings.edit.confirmTitle")}
  lines={[backup ? t("settings.edit.confirmBackup") : t("settings.edit.confirmNoBackup")]}
  confirmLabel={t("settings.edit.apply")}
  danger={!backup}
  onconfirm={() => { confirmApply = false; applyDraft({ backup }); }}
  oncancel={() => (confirmApply = false)}
/>

<style>
  .toolbar { display: flex; align-items: center; gap: var(--s3); flex-wrap: wrap; }
  .sections, .blocks { display: flex; flex-direction: column; gap: var(--s3); }
  .feature-group { display: flex; flex-direction: column; gap: 2px; }
  .feature-group:not(:first-child) { margin-top: var(--s3); }
  .feature-group-title { margin: 0; font-size: 12px; font-weight: 650; letter-spacing: 0.06em; text-transform: uppercase; color: var(--m-muted); }
  .feature-group-sub { margin: 0; font-size: 12px; color: var(--m-muted-2); }
  .block { display: flex; flex-direction: column; gap: var(--s2); }
  .block + .block { border-top: 1px solid var(--m-line); padding-top: var(--s4); }
  .fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--s4) var(--s5); margin-top: var(--s2); }
  .small { font-size: 12.5px; overflow-wrap: anywhere; }
  .sub { font-size: 13px; font-weight: 620; margin: var(--s4) 0 var(--s2); }
  .block .sub { margin-top: 0; }
  .changes {
    position: sticky; bottom: var(--s4); z-index: 4; display: flex; flex-direction: column; gap: var(--s3);
    padding: var(--s3) var(--s4); border-radius: var(--m-radius-card); border: 1px solid var(--m-line-strong);
    background: var(--m-surface-2); box-shadow: var(--m-shadow-pop); max-height: 70vh;
  }
  .review { overflow-y: auto; min-height: 0; }
  .change-bar { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; flex: none; }
  .count { flex: 1 1 160px; font-weight: 600; }
  .verdict { display: flex; align-items: center; gap: var(--s3); flex-wrap: wrap; margin: 0; }
  .review .sub { margin-top: var(--s3); }
  .diff { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 4px; font-size: 12.5px; }
  .diff li { display: flex; justify-content: space-between; gap: var(--s3); flex-wrap: wrap; }
  .diff .path { color: var(--m-muted); overflow-wrap: anywhere; }
  .apply { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); flex-wrap: wrap; margin-top: var(--s3); }
  .applied p { margin: 0 0 var(--s2); }
  .generated summary { cursor: pointer; font-size: 13px; font-weight: 600; }
  .generated pre { font-size: 12px; overflow-x: auto; margin: var(--s2) 0 0; padding: var(--s3); border-radius: var(--m-radius-inner); background: var(--m-well); }
  @container content (max-width: 720px) { .fields { grid-template-columns: minmax(0, 1fr); } }
  @media (max-width: 760px) { .changes { bottom: calc(76px + env(safe-area-inset-bottom)); max-height: 55vh; } }
</style>

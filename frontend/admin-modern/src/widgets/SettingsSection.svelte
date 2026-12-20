<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import { tick } from "svelte";
  import Icon from "../../../shared/ui/Icon.svelte";
  import Status from "../../../shared/ui/Status.svelte";
  import Switch from "../../../shared/ui/Switch.svelte";
  import GuideLink from "../../../shared/ui/GuideLink.svelte";
  import SettingField from "./SettingField.svelte";
  import CatalogText from "./CatalogText.svelte";
  import PlaceSearch from "./PlaceSearch.svelte";
  import StorageOverview from "../../../shared/widgets/StorageOverview.svelte";
  import WritesTo from "../../../shared/widgets/WritesTo.svelte";
  import AutoUpdateLine from "./AutoUpdateLine.svelte";
  import { FEATURE_TARGETS, FROST_PLACE_SETTING, TARGET_SETTINGS, storage } from "../../../shared/lib/storage.svelte.js";
  import { t, catalogText } from "../i18n/i18n.svelte.js";
  import { AUTOMATIC_FEATURES, FEATURE_IDS, FEATURE_LOOKS, PUBLISH_BROKER_PATH, REQUIRED_WHEN_ON, SECTION_LOOK, arrivalFocus, brokerChoice, fieldMatches, levelled, missingRequired, publishNote, sharedRisk, switchLock, switchPath, switchedOn } from "../lib/settings.js";
  import { settings, setValue, operatingLine } from "../state/settings.svelte.js";

  /**
   * values and onset: another draft's feature values and its setter, as Guided Setup has them.
   * sectionHref: the address of another section, where the page has one to offer.
   * addonsHref: the address of the Add-ons tab, where the built-in MQTT broker is switched on.
   */
  let { section, query = "", values: given = null, onset = null, startOpen = false, sectionHref = null, addonsHref = null } = $props();

  let toggled = $state(null);
  let element = $state();
  const open = $derived(toggled ?? startOpen);

  $effect(() => {
    if (startOpen) toggled = null;
  });
  const values = $derived(given || settings.draft?.features || {});
  const operating = $derived(given ? null : settings.saved?.operating);
  const brokers = $derived(given ? null : settings.saved?.forecast_brokers);
  const publishing = $derived(section.id === "forecast" ? publishNote(values, brokers, given ? null : settings.saved?.builtin_broker ?? null) : null);
  const set = (field, value) => (onset ? onset(field, value) : setValue(field, value));
  const own = $derived(switchPath(section));
  const on = $derived(switchedOn(section, values));
  const switchField = $derived(own ? (section.fields || []).find((field) => field.path === own) || { path: own, type: "boolean" } : null);
  const named = $derived(FEATURE_IDS.includes(section.id));
  const look = $derived(FEATURE_LOOKS[section.id] || SECTION_LOOK);
  const levels = $derived(levelled(section));
  const shown = $derived(Object.fromEntries(Object.entries(levels).map(([level, fields]) => [level, fields.filter((field) => fieldMatches(field, query, (text) => catalogText(text).text))])));
  const searching = $derived(Boolean(String(query).trim()));
  const expanded = $derived(open || searching);
  const bodyId = $derived(`section-${String(section.id).replace(/[^a-z0-9]/gi, "-")}`);
  const required = $derived(REQUIRED_WHEN_ON[section.id] || null);
  const missing = $derived(missingRequired(section, values));
  const lock = $derived(switchLock(section, values));
  const title = (id) => (FEATURE_IDS.includes(id) ? t(`feature.${id}`) : id);
  const lockId = $derived(`${bodyId}-lock`);
  const cards = $derived(section.id === "storage" && !given && !searching);
  const listed = $derived(new Set(storage.failed ? [] : (storage.overview?.targets || []).map((entry) => entry.key)));
  const carded = $derived(new Set(Object.entries(TARGET_SETTINGS).filter(([key]) => listed.has(key)).flatMap(([key, path]) => (key === "frost_trace_dir" ? [path, FROST_PLACE_SETTING] : [path]))));
  const loose = $derived(cards ? Object.fromEntries(Object.entries(shown).map(([level, list]) => [level, list.filter((field) => !carded.has(field.path))])) : shown);
  let changing = $state({});
  const lone = $derived(loose.normal.length ? null : ["advanced", "expert"].find((level) => loose[level].length) || null);

  /** Switched on without what it needs, the section opens on the fields that are missing and brings the first into view. */
  function switchTo(checked) {
    set(switchField, checked);
    if (!checked || !missing.length) return;
    toggled = true;
    tick().then(() => element?.querySelector(arrivalFocus(section, values))?.scrollIntoView({ block: "center" }));
  }

  const fieldAt = (path) => (section.fields || []).find((item) => item.path === path);

  function placeAt(latitude, longitude, name) {
    for (const [path, value] of [["forecast.latitude", latitude], ["forecast.longitude", longitude], [required?.name, name || null]]) {
      const field = fieldAt(path);
      if (field) set(field, value);
    }
  }

  /** A coordinate entered by hand is no longer the place the search named, so its name goes. */
  function setField(field, value) {
    set(field, value);
    const named = required?.name && required.paths.includes(field.path) ? fieldAt(required.name) : null;
    if (named && values[required.name]) set(named, null);
  }
</script>

{#snippet storageControl(entry)}
  {@const field = fieldAt(TARGET_SETTINGS[entry.key])}
  {#if entry.key === "frost_trace_dir"}
    {@const place = fieldAt(FROST_PLACE_SETTING)}
    {#if place}{@render fields([place])}{/if}
    {#if field && ((values[place?.path] ?? place?.default) === "path" || values[field.path])}{@render fields([field])}{/if}
  {:else if field}
    {#if changing[entry.key] || field.path in settings.edits}
      {@render fields([field])}
    {:else}
      <button class="btn small secondary change" type="button" data-testid={`change-path-${entry.key}`} onclick={() => (changing[entry.key] = true)}><Icon name="pencil" size="sm" />{t("writes.changePath")}</button>
    {/if}
  {:else}
    <p class="muted small" data-testid={`config-only-${entry.key}`}>{t("writes.configOnly", { key: TARGET_SETTINGS[entry.key] })}</p>
  {/if}
{/snippet}

{#snippet fields(list)}
  {@const risk = sharedRisk(list)}
  {#if risk}<p class="note warn"><Icon name="triangle-alert" />{t(`settings.risk.${risk}.shared`)}</p>{/if}
  <div class="fields">
    {#each list as item (item.path)}
      {@const field = brokerChoice(item, brokers, { builtin: t("forecast.publish.builtin"), unavailable: t("forecast.publish.unavailable") }, values[item.path])}
      <SettingField {field} value={values[field.path]} operating={operatingLine(operating, field.path)} hideRisk={Boolean(risk)} type={field.secret ? "password" : ""} disabled={field.held === true} onchange={(value) => setField(field, value)} />
    {/each}
  </div>
{/snippet}

<section class="section inner" class:off={on === false} data-section={section.id} bind:this={element}>
  <div class="head">
    <button class="summary" type="button" aria-expanded={expanded ? "true" : "false"} aria-controls={bodyId} onclick={() => (toggled = !open)}>
      <span class="fold" aria-hidden="true"><Icon name="chevron-right" size="sm" /></span>
      <span class="icon-tile sm {on === false ? 'c-idle' : look.tone}" aria-hidden="true"><Icon name={look.icon} /></span>
      <span class="words">
        <span class="name">{#if named}{t(`feature.${section.id}`)}{:else}<CatalogText text={section.title || section.id} />{/if}</span>
        <span class="muted small">{#if named}{t(`feature.${section.id}.sub`)}{:else}<CatalogText text={section.summary || section.description || ""} />{/if}</span>
      </span>
      {#if on === null && AUTOMATIC_FEATURES.includes(section.id)}
        <span title={t("settings.featureAutoHint")}><Status tone="c-acc" text={t("settings.featureAuto")} /></span>
      {/if}
      {#if on && required && missing.length}<span data-testid={`section-missing-${section.id}`}><Status tone="c-warn" icon="map-pin" text={t(required.status)} /></span>{/if}
      {#if lock}<span data-testid={`section-lock-${section.id}`}><Status tone={lock.kind === "needs" ? "c-warn" : "c-idle"} icon="lock" text={t(lock.kind === "needs" ? "settings.lock.needs" : "settings.lock.needed", { other: title(lock.section) })} /></span>{/if}
    </button>
    {#if switchField}
      <Switch checked={on} disabled={Boolean(lock)} describedby={lock ? lockId : undefined} onchange={switchTo} label={t("settings.edit.switch", { name: named ? t(`feature.${section.id}`) : section.title || section.id })} />
    {/if}
  </div>
  <div class="body" id={bodyId} hidden={!expanded}>
      <GuideLink topic={`feature.${section.id}`} text />
      {#if lock}
        <p class="note warn lock" id={lockId} data-testid={`section-locked-${section.id}`}>
          <Icon name="lock" />
          <span>{t(lock.kind === "needs" ? "settings.lock.needsText" : "settings.lock.neededText", { name: title(section.id), other: title(lock.section) })}{#if sectionHref}{" "}<a href={sectionHref(lock.section)}>{t("settings.lock.open", { other: title(lock.section) })}</a>{/if}</span>
        </p>
      {/if}
      {#if required && missing.length && !searching}<p class="note warn" data-testid={`section-needs-${section.id}`}><Icon name="triangle-alert" />{t(required.note)}</p>{/if}
      {#if cards}<StorageOverview control={storageControl} />{/if}
      {#if section.id === "auto_update" && !given && !searching}<AutoUpdateLine settings />{/if}
      {#if !given && !searching && FEATURE_TARGETS[section.id]}<WritesTo target={FEATURE_TARGETS[section.id]} href={sectionHref ? sectionHref("storage") : null} />{/if}
      {#if section.id === "forecast" && !searching}
        {@const placeFields = shown.normal.filter((field) => required?.paths.includes(field.path))}
        {@const others = shown.normal.filter((field) => !required?.paths.includes(field.path))}
        {#snippet coordinateFields()}{@render fields(placeFields)}{/snippet}
        <div class="group" data-group="place">
          <h3 class="group-title">{t("forecast.place.title")}</h3>
          <PlaceSearch latitude={values["forecast.latitude"]} longitude={values["forecast.longitude"]} name={values["forecast.place_name"]} coordinates={placeFields.length ? coordinateFields : null} onpick={(latitude, longitude, name) => placeAt(latitude, longitude, name)} />
        </div>
        {#if others.length}
          <div class="group" data-group="publish">
            <h3 class="group-title">{t("forecast.publish.title")}</h3>
            {@render fields(others)}
            {#if publishing}
              <div class="callout publish-callout" class:c-warn={publishing.warn} class:c-acc={!publishing.warn} role="status" data-testid="forecast-publish-note">
                <Icon name={publishing.warn ? "triangle-alert" : "radio-tower"} />
                <span class="publish-text">{t(publishing.key, { name: values[PUBLISH_BROKER_PATH], tab: t("settings.tab.addons") })}</span>
                {#if publishing.addons && addonsHref}<a class="btn small" class:secondary={!publishing.warn} href={addonsHref} data-testid="forecast-publish-addons"><Icon name="arrow-right" size="sm" />{t("forecast.publish.openAddons", { tab: t("settings.tab.addons") })}</a>{/if}
              </div>
            {/if}
          </div>
        {/if}
      {:else if loose.normal.length}{@render fields(loose.normal)}{/if}
      {#each ["advanced", "expert"] as level (level)}
        {#if loose[level].length && level === lone && !searching}
          {@render fields(loose[level])}
        {:else if loose[level].length}
          <details class="level" open={searching} data-level={level}>
            <summary>{t(`settings.edit.level.${level}`)} <span class="muted num">({loose[level].length})</span></summary>
            {@render fields(loose[level])}
          </details>
        {/if}
      {/each}
      {#if !cards && !shown.normal.length && !shown.advanced.length && !shown.expert.length}<p class="muted small">{t("settings.edit.onlySwitch")}</p>{/if}
  </div>
</section>

<style>
  .publish-callout { align-items: center; flex-wrap: wrap; margin-top: var(--s3); }
  .publish-text { flex: 1 1 16rem; min-width: 0; }
  .section { display: flex; flex-direction: column; gap: var(--s3); }
  .section.off .summary .name { color: var(--m-muted); }
  .head { display: flex; align-items: center; gap: var(--s3); }
  .summary { all: unset; cursor: pointer; display: flex; align-items: center; gap: var(--s3); flex: 1; min-width: 0; }
  .summary:focus-visible { outline: 2px solid var(--m-accent); outline-offset: 4px; border-radius: 6px; }
  .words { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
  .fold { display: grid; place-items: center; flex: none; color: var(--m-muted); transition: transform 0.15s ease; }
  .summary[aria-expanded="true"] .fold { transform: rotate(90deg); }
  .summary:hover .fold { color: var(--m-text); }
  .name { font-weight: 600; }
  .small { font-size: 12.5px; }
  .body { display: flex; flex-direction: column; gap: var(--s3); }
  .body[hidden] { display: none; }
  .fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--s4) var(--s5); }
  .change { align-self: flex-start; }
  .level summary { cursor: pointer; font-size: 13px; font-weight: 600; margin-bottom: var(--s3); }
  .group { display: flex; flex-direction: column; gap: var(--s3); }
  .group + .group { border-top: 1px solid var(--m-line); padding-top: var(--s4); }
  .group-title { margin: 0; font-size: 12px; font-weight: 650; letter-spacing: 0.06em; text-transform: uppercase; color: var(--m-muted); }
  @container content (max-width: 720px) { .fields { grid-template-columns: minmax(0, 1fr); } }
</style>

<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import { tick } from "svelte";
  import Icon from "../../../shared/ui/Icon.svelte";
  import Status from "../../../shared/ui/Status.svelte";
  import Switch from "../../../shared/ui/Switch.svelte";
  import SettingField from "./SettingField.svelte";
  import CatalogText from "./CatalogText.svelte";
  import PlaceSearch from "./PlaceSearch.svelte";
  import { t, catalogText } from "../i18n/i18n.svelte.js";
  import { AUTOMATIC_FEATURES, FEATURE_IDS, FEATURE_LOOKS, REQUIRED_WHEN_ON, SECTION_LOOK, arrivalFocus, fieldMatches, levelled, missingRequired, sharedRisk, switchPath, switchedOn } from "../lib/settings.js";
  import { settings, setValue, operatingLine } from "../state/settings.svelte.js";

  /** values and onset: another draft's feature values and its setter, as Guided Setup has them. */
  let { section, query = "", values: given = null, onset = null, startOpen = false } = $props();

  let toggled = $state(null);
  let element = $state();
  const open = $derived(toggled ?? startOpen);

  $effect(() => {
    if (startOpen) toggled = null;
  });
  const values = $derived(given || settings.draft?.features || {});
  const operating = $derived(given ? null : settings.saved?.operating);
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

{#snippet fields(list)}
  {@const risk = sharedRisk(list)}
  {#if risk}<p class="note warn"><Icon name="triangle-alert" />{t(`settings.risk.${risk}.shared`)}</p>{/if}
  <div class="fields">
    {#each list as field (field.path)}
      <SettingField {field} value={values[field.path]} operating={operatingLine(operating, field.path)} hideRisk={Boolean(risk)} type={field.secret ? "password" : ""} onchange={(value) => setField(field, value)} />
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
    </button>
    {#if switchField}
      <Switch checked={on} onchange={switchTo} label={t("settings.edit.switch", { name: named ? t(`feature.${section.id}`) : section.title || section.id })} />
    {/if}
  </div>
  <div class="body" id={bodyId} hidden={!expanded}>
      {#if required && missing.length && !searching}<p class="note warn" data-testid={`section-needs-${section.id}`}><Icon name="triangle-alert" />{t(required.note)}</p>{/if}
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
          </div>
        {/if}
      {:else if shown.normal.length}{@render fields(shown.normal)}{/if}
      {#each ["advanced", "expert"] as level (level)}
        {#if shown[level].length}
          <details class="level" open={searching}>
            <summary>{t(`settings.edit.level.${level}`)} <span class="muted num">({shown[level].length})</span></summary>
            {@render fields(shown[level])}
          </details>
        {/if}
      {/each}
      {#if !shown.normal.length && !shown.advanced.length && !shown.expert.length}<p class="muted small">{t("settings.edit.onlySwitch")}</p>{/if}
  </div>
</section>

<style>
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
  .level summary { cursor: pointer; font-size: 13px; font-weight: 600; margin-bottom: var(--s3); }
  .group { display: flex; flex-direction: column; gap: var(--s3); }
  .group + .group { border-top: 1px solid var(--m-line); padding-top: var(--s4); }
  .group-title { margin: 0; font-size: 12px; font-weight: 650; letter-spacing: 0.06em; text-transform: uppercase; color: var(--m-muted); }
  @container content (max-width: 720px) { .fields { grid-template-columns: minmax(0, 1fr); } }
</style>

<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import { tick } from "svelte";
  import Icon from "../../../shared/ui/Icon.svelte";
  import { adminSend } from "../state/auth.svelte.js";
  import { t, fmt } from "../i18n/i18n.svelte.js";
  import { prefs, readStoredText, writeStored } from "../../../shared/state/prefs.svelte.js";
  import { countryOptions, startCountry } from "../lib/countries.js";

  /**
   * onpick(latitude, longitude, name): sets the forecast's place and its name in the draft.
   * coordinates: the Latitude and Longitude fields, offered folded for a place entered by hand.
   */
  let { onpick, latitude = null, longitude = null, name = null, coordinates = null } = $props();

  let text = $state("");
  let busy = $state(false);
  let places = $state(null);
  let error = $state("");
  let attribution = $state("");
  const COUNTRY_KEY = "ems-admin.placeCountry";
  const NAME_LENGTH = 128;
  const uid = $props.id();
  const chooseId = `place-choose-${uid}`;
  let country = $state(startCountry(readStoredText(COUNTRY_KEY)));
  let attributionUrl = $state("");
  let searchedIn = $state("");
  let editing = $state(false);
  let field = $state();
  let changer = $state();
  let manualOpen = $state(false);
  const countries = $derived(countryOptions(prefs.lang || "en"));

  function chooseCountry(value) {
    country = value;
    writeStored(COUNTRY_KEY, value);
  }

  async function search(event) {
    event?.preventDefault();
    if (!text.trim() || busy) return;
    busy = true;
    error = "";
    try {
      const body = { name: text.trim(), language: prefs.lang || "en" };
      if (country) body.country = country;
      const data = await adminSend("/api/admin/forecast/places", { body });
      places = Array.isArray(data?.places) ? data.places : [];
      attribution = typeof data?.attribution === "string" ? data.attribution : "";
      attributionUrl = typeof data?.attribution_url === "string" && data.attribution_url.startsWith("https://") ? data.attribution_url : "";
      searchedIn = country;
    } catch (failure) {
      places = null;
      error = t(failure?.code === "place_query_invalid" ? "forecast.place.invalid" : "forecast.place.failed");
    } finally {
      busy = false;
    }
  }

  const details = (place) => [place.region, place.country_code].filter(Boolean).join(", ");

  function pick(place) {
    onpick(place.latitude, place.longitude, [place.name, details(place)].filter(Boolean).join(", ").slice(0, NAME_LENGTH));
    places = null;
    text = "";
    editing = false;
    tick().then(() => changer?.focus());
  }

  async function change() {
    editing = true;
    await tick();
    field?.focus();
  }

  function keep() {
    editing = false;
    places = null;
    error = "";
    tick().then(() => changer?.focus());
  }

  const placed = $derived(latitude !== null && latitude !== undefined && longitude !== null && longitude !== undefined && latitude !== "" && longitude !== "");
  const searchOpen = $derived(!placed || editing);

  $effect(() => {
    if (placed && !name) manualOpen = true;
  });
</script>

<div class="place">
  {#if placed && !editing}
    <div class="chosen" data-testid="place-current">
      <span class="icon-tile sm c-acc" aria-hidden="true"><Icon name="map-pin" /></span>
      <span class="words">
        <span class="name">{name || t("forecast.place.own")}</span>
        <span class="muted small num">{t("forecast.place.at", { latitude: fmt().number(Number(latitude), 4), longitude: fmt().number(Number(longitude), 4) })}</span>
      </span>
      <button class="btn secondary small" type="button" bind:this={changer} onclick={change} data-testid="place-change">{t("forecast.place.change")}</button>
    </div>
  {/if}
  {#if searchOpen}
    <form class="row" onsubmit={search}>
      <label class="country">
        <span class="label">{t("forecast.place.country")}</span>
        <select class="input" value={country} onchange={(event) => chooseCountry(event.currentTarget.value)} data-testid="place-country">
          <option value="">{t("forecast.place.anyCountry")}</option>
          {#each countries as option (option.code)}<option value={option.code}>{option.name}</option>{/each}
        </select>
      </label>
      <label class="grow">
        <span class="label">{t("forecast.place.label")}</span>
        <input class="input" type="search" bind:this={field} bind:value={text} maxlength="100" placeholder={t("forecast.place.placeholder")} autocomplete="off" />
      </label>
      <div class="actions">
        <button class="btn" type="submit" disabled={busy || !text.trim()}>
          <Icon name={busy ? "loader" : "search"} size="sm" />{t("forecast.place.search")}
        </button>
        {#if placed}<button class="btn secondary" type="button" onclick={keep}>{t("auth.cancel")}</button>{/if}
      </div>
    </form>
    <p class="muted small privacy"><Icon name="info" size="sm" />{t("forecast.place.privacy")}</p>
    {#if error}<p class="note warn small" role="alert">{error}</p>{/if}
    {#if places && !places.length}
      <p class="muted small">{searchedIn ? t("forecast.place.noneIn", { country: countries.find((option) => option.code === searchedIn)?.name || searchedIn }) : t("forecast.place.none")}</p>
    {/if}
    {#if places?.length}
      <p class="choose" id={chooseId}><Icon name="arrow-down" size="sm" />{t("forecast.place.choose")}</p>
      <ul class="results" aria-label={t("forecast.place.results")} aria-describedby={chooseId}>
        {#each places as place (`${place.latitude},${place.longitude}`)}
          <li>
            <button type="button" class="result" onclick={() => pick(place)}>
              <Icon name="map-pin" />
              <span class="what">
                <span class="name">{place.name}</span>
                <span class="muted small">{details(place)} · {fmt().number(place.latitude, 2)}, {fmt().number(place.longitude, 2)}</span>
              </span>
              <span class="use">{t("forecast.place.use")}<Icon name="chevron-right" size="sm" /></span>
            </button>
          </li>
        {/each}
      </ul>
      {#if attribution}
        <p class="muted small" data-testid="place-attribution">
          {#if attributionUrl}<a href={attributionUrl} target="_blank" rel="noopener noreferrer">{attribution}</a>{:else}{attribution}{/if}
        </p>
      {/if}
    {/if}
  {/if}
  {#if coordinates}
    <details class="manual" bind:open={manualOpen} data-testid="place-manual">
      <summary>{t("forecast.place.manual")}</summary>
      {@render coordinates()}
    </details>
  {/if}
</div>

<style>
  .place { display: flex; flex-direction: column; gap: var(--s3); }
  .row { display: flex; align-items: flex-end; gap: var(--s3); }
  .grow { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 4px; }
  .country { flex: 0 1 200px; min-width: 0; display: flex; flex-direction: column; gap: 4px; }
  .actions { display: flex; gap: var(--s2); }
  .label { font-size: 13px; font-weight: 600; }
  .small { font-size: 12.5px; margin: 0; }
  .privacy { display: flex; align-items: flex-start; gap: var(--s2); }
  .privacy :global(.i) { flex: none; margin-top: 1px; }
  .chosen { display: flex; align-items: center; gap: var(--s3); padding: var(--s3); border: 1px solid var(--m-line-strong); border-radius: var(--m-radius-inner); background: var(--tone-inner); }
  .words { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
  .chosen .name { font-weight: 600; font-size: 15px; overflow-wrap: anywhere; }
  .choose { display: flex; align-items: center; gap: var(--s2); margin: 0; font-size: 13.5px; font-weight: 600; }
  .results { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--s2); }
  .result { all: unset; box-sizing: border-box; cursor: pointer; display: flex; align-items: center; gap: var(--s3); width: 100%; padding: var(--s2) var(--s3); border: 1px solid var(--m-line-strong); border-radius: var(--m-radius-control); background: var(--tone-inner); }
  .result:hover { background: var(--tone-hover); border-color: var(--m-accent); }
  .result:focus-visible { outline: 2px solid var(--m-accent); outline-offset: 2px; }
  .what { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
  .what .name { font-weight: 600; }
  .use { flex: none; display: inline-flex; align-items: center; gap: 4px; padding: 4px 10px; border-radius: var(--m-radius-pill); font-size: 12.5px; font-weight: 600; background: var(--m-accent); color: var(--m-accent-ink); }
  .manual summary { cursor: pointer; font-size: 13px; font-weight: 600; }
  .manual[open] summary { margin-bottom: var(--s3); }
  @container content (max-width: 520px) { .row { flex-direction: column; align-items: stretch; } .country { flex: none; } .actions > .btn { flex: 1; } }
</style>

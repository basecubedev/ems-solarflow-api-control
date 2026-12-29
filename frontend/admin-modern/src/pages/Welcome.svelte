<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import Icon from "../../../shared/ui/Icon.svelte";
  import BrandMark from "../../../shared/ui/BrandMark.svelte";
  import Help from "../../../shared/widgets/Help.svelte";
  import Spinner from "../widgets/Spinner.svelte";
  import { untrack } from "svelte";
  import { t, tn, fmt } from "../i18n/i18n.svelte.js";
  import { system, ensure } from "../state/system.svelte.js";
  import { setup } from "../state/setup.svelte.js";
  import { setupDiscovery, progressPercent } from "../state/setupDiscovery.svelte.js";
  import { setupDraft, discoveryChanged } from "../state/setupDraft.svelte.js";
  import { setupDeploy } from "../state/setupDeploy.svelte.js";
  import { quickSetup, beginQuick, resumeQuick, forgetQuick, searchAgain, chooseMeter, saveQuick, retryQuick, handOver } from "../state/quickSetup.svelte.js";
  import { quickMark } from "../lib/quickMark.js";
  import { shownStages } from "../lib/quickSetup.js";
  import { safetySummary, setupSettingsFields } from "../lib/setupDraft.js";
  import { installKind } from "../lib/assistant.js";
  import { errorView } from "../lib/errors.js";
  import { href } from "../app/router.svelte.js";

  ensure("overview");

  const kind = $derived(installKind(system.overview.data));
  const phase = $derived(quickSetup.phase);
  const review = $derived(quickSetup.review);
  const stages = $derived(shownStages(phase, quickSetup.stage));
  const tag = $derived(setup.build.tag || "");
  const settled = $derived(phase === "idle" && ["installed", "missing"].includes(kind));
  const f = $derived(fmt());
  const limits = $derived(setupDraft.catalog ? safetySummary(setupDraft.draft.features, setupSettingsFields(setupDraft.catalog).safety).filter((part) => ["max", "device"].includes(part.key)) : []);

  /** A run this browser marked carries on once the host's state is known; on a host set up another way meanwhile, only one that was saving does. */
  $effect(() => {
    if (!quickSetup.resumed || kind === "unknown") return;
    untrack(() => (kind === "none" || quickMark()?.phase === "saving" ? resumeQuick() : forgetQuick()));
  });

  $effect(() => {
    void setupDiscovery.devices;
    void setupDiscovery.ignored;
    void setupDiscovery.proposals;
    if (phase === "review" && setup.confirmed && setupDraft.catalog) untrack(discoveryChanged);
  });

  /** What a stage adds to its name: the release it took, how many devices the search found, how far a download is. */
  function detail(stage) {
    if (stage.id === "release" && tag && stage.state !== "pending") return t("quick.release", { tag });
    if (stage.id === "devices" && stage.state === "running") return `${progressPercent()}%`;
    if (stage.id === "devices" && stage.state === "done") return tn("quick.devicesFound", setupDraft.candidates.length);
    if (stage.id === "prepare" && stage.state === "running") {
      const image = setupDeploy.images.find((item) => item.status === "downloading" && item.percent != null);
      if (image) return `${image.percent}%`;
    }
    return "";
  }

  const PATHS = [
    { id: "auto", icon: "wand-sparkles", title: "quick.autoTitle", text: "quick.autoText", pros: ["quick.autoPro1", "quick.autoPro2", "quick.autoPro3"], cons: ["quick.autoCon1", "quick.autoCon2"] },
    { id: "manual", icon: "list-checks", title: "quick.manualTitle", text: "quick.manualText", pros: ["quick.manualPro1", "quick.manualPro2", "quick.manualPro3"], cons: ["quick.manualCon1", "quick.manualCon2"] },
  ];

  function leave() {
    handOver();
    globalThis.location.hash = href("setup");
  }
</script>

{#snippet stageList()}
  <ol class="stages" data-testid="quick-stages">
    {#each stages as stage (stage.id)}
      <li class="stage {stage.tone}" class:now={stage.state === "running"} data-state={stage.state} data-stage={stage.id}>
        {#if stage.state === "running"}<Spinner />{:else}<Icon name={stage.icon} />{/if}
        <span class="stage-name"><span class="sr-only">{t(`step.state.${stage.state}`)}{" "}</span>{t(stage.label)}</span>
        {#if detail(stage)}<span class="stage-detail muted num">{detail(stage)}</span>{/if}
      </li>
    {/each}
  </ol>
{/snippet}

{#snippet help(wide)}
  <section class="help-section" class:wide aria-labelledby="welcome-help-title" data-testid="welcome-help">
    <div class="help-head">
      <span class="icon-tile sm c-out" aria-hidden="true"><Icon name="life-buoy" /></span>
      <div>
        <h3 id="welcome-help-title">{t("help.title")}</h3>
        <p class="muted">{t("quick.helpText")}</p>
      </div>
    </div>
    <Help support={false} quiet {wide} />
  </section>
{/snippet}

{#snippet failure(error)}
  {#if typeof error === "string" && error}
    <p class="form-error" lang="en">{error}</p>
  {:else if error}
    {@const view = errorView(error, t)}
    <p class="form-error" lang={view.lang}>{view.text}</p>
  {/if}
{/snippet}

<section class="welcome span-12" data-testid="welcome" data-phase={phase}>
  {#if settled}
    <div class="hero c-ok">
      <span class="mark"><Icon name="circle-check" /></span>
      <h2>{t("assistant.welcome")}</h2>
      <p class="lead">{t("quick.installed")}</p>
      <div class="row-wrap actions" data-testid="quick-settled">
        <a class="btn" href={href("overview")} data-testid="quick-dashboard"><Icon name="layout-dashboard" size="sm" />{t("nav.dashboard")}</a>
        <a class="btn secondary" href={href("assistant")}>{t("quick.toAssistant")}</a>
      </div>
    </div>
  {:else if phase === "idle"}
    <div class="intro">
      <span class="mark brand"><BrandMark /></span>
      <h2>{t("assistant.welcome")}</h2>
      <p class="lead">{t("quick.lead")}</p>
    </div>
    <p class="choose-title">{t("quick.choose")}</p>
    <div class="paths" data-testid="quick-paths">
      {#each PATHS as path (path.id)}
        <article class="path" data-testid={`quick-path-${path.id}`}>
          <div class="path-head">
            <span class="icon-tile c-out"><Icon name={path.icon} /></span>
            <h3>{t(path.title)}</h3>
          </div>
          <p class="path-text">{t(path.text)}</p>
          <h4>{t("quick.pros")}</h4>
          <ul class="points pros">
            {#each path.pros as key (key)}<li><Icon name="check" size="sm" /><span>{t(key)}</span></li>{/each}
          </ul>
          <h4>{t("quick.cons")}</h4>
          <ul class="points cons">
            {#each path.cons as key (key)}<li><Icon name="minus" size="sm" /><span>{t(key)}</span></li>{/each}
          </ul>
          {#if path.id === "auto"}
            <button class="btn path-go" type="button" onclick={beginQuick} data-testid="quick-begin"><Icon name={path.icon} size="sm" />{t("quick.auto")}</button>
          {:else}
            <a class="btn path-go" href={href("setup")} data-testid="quick-manual"><Icon name={path.icon} size="sm" />{t("quick.manual")}</a>
          {/if}
        </article>
      {/each}
    </div>
    <p class="restore muted">{t("quick.restoreText")} <a href={`${href("backups")}/restore`} data-testid="quick-restore"><Icon name="archive" size="sm" />{t("overview.restoreBackup")}</a></p>
    {@render help(true)}
  {:else if phase === "finding" || phase === "saving"}
    <div class="hero c-out" role="status" aria-live="polite">
      <span class="mark"><Spinner /></span>
      <h2>{t(phase === "finding" ? "quick.finding" : "quick.saving")}</h2>
      <p class="lead">{t(phase === "finding" ? "quick.findingText" : "quick.savingText")}</p>
      {@render stageList()}
      <button class="btn link" type="button" onclick={leave} data-testid="quick-instead">{t("quick.instead")}</button>
    </div>
  {:else if phase === "review"}
    <div class="hero c-out" data-testid="quick-review">
      <h2>{t("quick.found")}</h2>
      <p class="lead">{t("quick.foundText")}</p>
      <ul class="found" data-testid="quick-found">
        {#if review.meter}
          <li data-kind="grid_meter"><span class="icon-tile sm c-grid"><Icon name="gauge" /></span><span class="what"><span class="name">{review.meter.name}</span><span class="muted">{[review.meter.model, review.meter.address].filter(Boolean).join(" · ")}</span></span><span class="chip muted">{t(review.meter.label)}</span></li>
        {/if}
        {#each review.batteries as battery (battery.id)}
          <li data-kind="battery"><span class="icon-tile sm c-bat"><Icon name="battery" /></span><span class="what"><span class="name">{battery.name}</span><span class="muted">{[battery.model, battery.address].filter(Boolean).join(" · ")}</span></span><span class="chip muted">{t(battery.label)}</span></li>
        {/each}
      </ul>
      {#if review.choices.length > 1}
        <fieldset class="choose" data-testid="quick-meters">
          <legend>{t("quick.chooseMeter")}</legend>
          {#each review.choices as choice (choice.id)}
            <label><input type="radio" name="quick-meter" value={choice.id} onchange={() => chooseMeter(choice.id)} /><span class="what"><span class="name">{choice.name}</span><span class="muted">{[choice.model, choice.address].filter(Boolean).join(" · ")}</span></span></label>
          {/each}
        </fieldset>
      {/if}
      {#if review.blocker}
        <p class="note" class:warn={review.blocker !== "checking"} data-testid="quick-blocker" data-blocker={review.blocker}>{#if review.blocker === "checking"}<Spinner size="sm" />{:else}<Icon name="triangle-alert" />{/if}<span>{t(`quick.blocker.${review.blocker}`)}</span></p>
      {:else}
        <p class="release-line num" data-testid="quick-limits">{#if tag}{t("quick.release", { tag })}{/if}{#each limits as part, index (part.key)}{tag || index ? " · " : ""}{t(`setup.config.safetySummary.${part.key}`, { power: f.power(part.watts) })}{/each}</p>
        <p class="hint muted">{t("quick.regulates")}</p>
      {/if}
      <div class="row-wrap actions">
        <button class="btn go" type="button" onclick={() => saveQuick()} disabled={!review.ready} data-testid="quick-save"><Icon name="play" />{t("quick.save")}</button>
        <button class="btn secondary" type="button" onclick={searchAgain} data-testid="quick-search-again"><Icon name="refresh-cw" size="sm" />{t("quick.searchAgain")}</button>
        <button class="btn link" type="button" onclick={leave} data-testid="quick-change">{t("quick.change")}</button>
      </div>
    </div>
  {:else if phase === "done"}
    <div class="hero c-ok" role="status" data-testid="quick-done">
      <span class="mark"><Icon name="circle-check" /></span>
      <h2>{t("quick.done")}</h2>
      <p class="lead">{t("quick.doneText")}</p>
      <div class="row-wrap actions">
        <a class="btn go" href={href("overview")} data-testid="quick-dashboard"><Icon name="layout-dashboard" />{t("nav.dashboard")}</a>
        <a class="btn secondary" href={href("assistant")}>{t("quick.toAssistant")}</a>
      </div>
    </div>
  {:else}
    <div class="hero c-warn" role="alert" data-testid="quick-stopped" data-reason={quickSetup.stopped?.reason || ""}>
      <span class="mark"><Icon name="triangle-alert" /></span>
      <h2>{t("quick.stopped")}</h2>
      <p class="lead">{t(`quick.stop.${quickSetup.stopped?.reason || "release"}`)}</p>
      {@render failure(quickSetup.stopped?.error)}
      {@render stageList()}
      <div class="row-wrap actions">
        <button class="btn" type="button" onclick={leave} data-testid="quick-continue">{t("quick.continue")}</button>
        <button class="btn secondary" type="button" onclick={retryQuick} data-testid="quick-retry"><Icon name="rotate-cw" size="sm" />{t("quick.retry")}</button>
      </div>
    </div>
    {@render help(false)}
  {/if}
</section>

<style>
  .welcome { display: flex; flex-direction: column; align-items: center; gap: var(--s4); padding: var(--s5) 0; }
  .hero {
    position: relative; width: min(680px, 100%); display: flex; flex-direction: column; align-items: center; text-align: center; gap: var(--s3);
    padding: var(--s6) var(--s5); border-radius: var(--m-radius-card); border: 1px solid color-mix(in srgb, var(--c) 30%, var(--m-line));
    background: radial-gradient(120% 70% at 50% 0%, color-mix(in srgb, var(--c) 16%, transparent), transparent 70%), var(--m-surface-1);
    box-shadow: 0 24px 60px -28px color-mix(in srgb, var(--c) 45%, transparent);
  }
  .hero h2 { margin: 0; font-size: 26px; font-weight: 680; letter-spacing: -0.02em; }
  .hero p { margin: 0; }
  .lead { max-width: 52ch; font-size: 15px; line-height: 1.5; }
  .hint { max-width: 50ch; font-size: 13px; }
  .mark { display: inline-grid; place-items: center; width: 64px; height: 64px; border-radius: 20px; background: color-mix(in srgb, var(--c) 14%, var(--m-surface-2)); color: var(--c); border: 1px solid color-mix(in srgb, var(--c) 30%, transparent); }
  .mark :global(svg.i) { width: 30px; height: 30px; }
  .mark.brand { background: none; border: 0; }
  .mark.brand :global(.brand-mark) { width: 60px; height: 60px; }
  .btn.go {
    height: auto; min-height: 48px; padding: 12px 26px; font-size: 15.5px; font-weight: 620; gap: 10px; margin-top: var(--s2);
    background: var(--m-accent); color: var(--m-black); border-color: transparent;
    box-shadow: 0 10px 28px -10px color-mix(in srgb, var(--m-accent) 70%, transparent);
  }
  .btn.go:disabled { box-shadow: none; }
  .help-section { width: min(680px, 100%); display: flex; flex-direction: column; gap: var(--s4); padding: var(--s5); border-radius: var(--m-radius-card); border: 1px solid var(--m-line); background: var(--m-well); }
  .help-section.wide { width: min(920px, 100%); margin-top: var(--s2); }
  .help-head { display: flex; align-items: flex-start; gap: var(--s3); }
  .help-head h3 { margin: 0; font-size: 16px; font-weight: 650; }
  .help-head p { margin: 2px 0 0; font-size: 13.5px; }
  .intro { display: flex; flex-direction: column; align-items: center; text-align: center; gap: var(--s3); }
  .intro h2 { margin: 0; font-size: 28px; font-weight: 680; letter-spacing: -0.02em; }
  .intro p { margin: 0; }
  .choose-title { margin: var(--s2) 0 0; font-weight: 620; font-size: 15px; }
  .paths { width: min(920px, 100%); display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--s4); }
  .path {
    display: grid; grid-row: span 7; grid-template-rows: subgrid; row-gap: var(--s2); align-content: start; padding: var(--s5); border-radius: var(--m-radius-card);
    border: 1px solid var(--m-line); background: var(--m-surface-1); box-shadow: 0 18px 44px -30px color-mix(in srgb, var(--m-black) 60%, transparent);
  }
  .path:hover, .path:focus-within { border-color: color-mix(in srgb, var(--m-accent) 45%, var(--m-line)); }
  .path-head { display: flex; align-items: center; gap: var(--s3); }
  .path h3 { margin: 0; font-size: 19px; font-weight: 660; letter-spacing: -0.01em; }
  .path-text { margin: 0 0 var(--s2); font-size: 14px; line-height: 1.5; color: var(--m-muted); }
  .path h4 { margin: var(--s2) 0 0; align-self: end; font-size: 11.5px; font-weight: 650; text-transform: uppercase; letter-spacing: 0.08em; color: var(--m-muted-2); }
  .points { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 6px; font-size: 14px; }
  .points li { display: flex; align-items: flex-start; gap: var(--s2); }
  .points li > :global(svg.i) { flex: none; margin-top: 2px; }
  .pros li > :global(svg.i) { color: var(--m-ok); }
  .cons li > :global(svg.i) { color: var(--m-muted); }
  .path-go { align-self: end; justify-content: center; height: auto; min-height: 44px; font-weight: 620; }
  .cons { margin-bottom: var(--s3); }
  .restore { margin: 0; font-size: 13.5px; display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: 6px; }
  .restore a { display: inline-flex; align-items: center; gap: 6px; }
  .actions { justify-content: center; gap: var(--s2); }
  .btn.link { background: none; border: 0; box-shadow: none; color: var(--m-muted); text-decoration: underline; text-underline-offset: 3px; height: auto; padding: 4px 6px; }
  .btn.link:hover { color: var(--m-text); }
  .stages { list-style: none; margin: var(--s2) 0 0; padding: 0; width: min(440px, 100%); display: flex; flex-direction: column; gap: 6px; text-align: left; }
  .stage { display: flex; align-items: center; gap: var(--s3); padding: 10px var(--s3); border-radius: var(--m-radius-inner); border: 1px solid transparent; }
  .stage > :global(svg.i), .stage > :global(.spinner) { color: var(--c); flex: none; }
  .stage.now { background: color-mix(in srgb, var(--c) 9%, var(--m-surface-2)); border-color: color-mix(in srgb, var(--c) 35%, transparent); }
  .stage[data-state="pending"] .stage-name { color: var(--m-muted); }
  .stage-name { flex: 1; min-width: 0; font-weight: 560; }
  .stage-detail { font-size: 12.5px; }
  .found, .choose { width: min(520px, 100%); margin: var(--s2) 0 0; padding: 0; list-style: none; display: flex; flex-direction: column; gap: var(--s2); text-align: left; }
  .found li, .choose label { display: flex; align-items: center; gap: var(--s3); padding: 10px var(--s3); border-radius: var(--m-radius-inner); background: var(--m-surface-2); border: 1px solid var(--m-line); }
  .choose { border: 0; }
  .choose legend { font-weight: 600; margin-bottom: var(--s2); padding: 0; }
  .choose label { cursor: pointer; }
  .choose label:has(input:checked) { border-color: var(--m-accent); }
  .what { flex: 1; min-width: 0; display: flex; flex-direction: column; }
  .what .name { font-weight: 600; overflow-wrap: anywhere; }
  .what .muted { font-size: 12.5px; overflow-wrap: anywhere; }
  .note { display: flex; gap: var(--s2); align-items: flex-start; text-align: left; max-width: 52ch; font-size: 13.5px; }
  .release-line { font-size: 13px; font-weight: 560; }
  @container content (max-width: 560px) {
    .welcome { padding: var(--s2) 0; }
    .hero { padding: var(--s5) var(--s3); }
    .hero h2 { font-size: 22px; }
    .actions { flex-direction: column; align-items: stretch; width: 100%; }
  }
  @container content (max-width: 720px) {
    .paths { grid-template-columns: minmax(0, 1fr); }
    .path { padding: var(--s4); }
    .intro h2 { font-size: 22px; }
  }
</style>

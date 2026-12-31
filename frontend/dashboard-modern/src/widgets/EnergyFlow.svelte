<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script module>
  export const manifest = {
    id: "energy-flow",
    data: ["live", "energy.today"],
    refresh: "sse",
    minWidth: 320,
    states: ["waiting", "stale", "meter-offline", "no-pv", "no-battery", "device-offline", "ac-charging", "consumers"],
  };
</script>

<script>
  import Card from "../../../shared/ui/Card.svelte";
  import Segmented from "../../../shared/ui/Segmented.svelte";
  import Icon from "../../../shared/ui/Icon.svelte";
  import Bar from "../../../shared/ui/Bar.svelte";
  import { t, fmt } from "../i18n/i18n.svelte.js";
  import { live } from "../state/live.svelte.js";
  import { prefs, flowPref, setFlowMode } from "../state/prefs.svelte.js";
  import { devices as allDevices, isStale } from "../state/derived.svelte.js";
  import { flowDevices, hardwareOf } from "../lib/devices.js";
  import { flowConsumers } from "../lib/consumers.js";
  import { href } from "../app/router.svelte.js";
  import { createFlowActivity, createFlowScale, createHouseLines, createFleetLine, busFlows, ribbonWidth, batteryDirection, gridDirection, flowBucket, FLOW_BUCKETS } from "../lib/flow.js";
  import { flowNodeLinks } from "../lib/links.js";
  import { box, elbow, vertical, roundedPath, runs } from "../lib/wires.js";
  import { flowDashes, dashTexture, dashPhase, DASH_PERIOD_PX } from "../lib/flowAnim.js";
  import { channelKwh } from "../lib/energy.js";
  import { finite } from "../../../shared/lib/format.js";
  import { ENERGY } from "../lib/palette.js";

  let { span = "span-8", fixedMode = null } = $props();

  const GLOW_BANDS = [{ grow: 12, share: 0.12 }, { grow: 7, share: 0.2 }, { grow: 4, share: 0.3 }];
  const NARROW_GLOW_BANDS = [{ grow: 8, share: 0.12 }, { grow: 5, share: 0.2 }, { grow: 3, share: 0.3 }];

  const activity = createFlowActivity();
  const scale = createFlowScale();
  const houseLines = createHouseLines();
  const fleetLine = createFleetLine();

  let stage = $state();
  let size = $state({ width: 0, height: 0 });
  let geometry = $state.raw({});
  let bus = $state.raw({ above: [], below: [] });
  let consumerBus = $state.raw({ above: [], below: [] });

  const snapshot = $derived(live.snapshot);
  const today = $derived(snapshot?.energy_stats?.today);
  const stale = $derived(isStale());
  const deviceList = $derived(flowDevices(allDevices()));
  const hardware = $derived(hardwareOf(deviceList));
  const links = $derived(flowNodeLinks(live.flowLinks, live.deviceLinks, deviceList));
  const pageOf = (device) => live.deviceLinks.devices[device.name] || { inverter: "", battery: "" };

  /** A node's link to the operator's own page, opened beside the dashboard; nothing without one. */
  function opens(url) {
    return url ? { href: url, target: "_blank", rel: "noopener noreferrer", title: t("flow.opens", { address: url }) } : {};
  }
  const deviceKey = $derived(deviceList.map((device) => `${device.name}:${device.hasPv}:${device.hasBattery}`).join("|"));
  const narrow = $derived(size.width > 0 && size.width < 600);
  const mode = $derived((fixedMode || flowPref.mode) === "devices" && deviceList.length > 0 ? "devices" : "system");
  const homeSplit = $derived(snapshot && Object.keys(snapshot.consumers || {}).length ? flowConsumers(snapshot) : null);
  // System draws every consumer as one block; per device names the two drawing
  // most and the rest of the house, so those add up to Home.
  const consumerNodes = $derived(
    !homeSplit
      ? []
      : mode === "system"
        ? [{ id: "cons", kind: "total", watts: homeSplit.totalW }]
        : [
            ...homeSplit.shown.map((item, index) => ({ id: `c${index}`, kind: "consumer", name: item.name, online: item.online, watts: item.powerW })),
            { id: "cother", kind: "other", watts: homeSplit.otherW },
          ],
  );
  const consumersToday = $derived(Object.values(today?.consumers || {}).reduce((sum, item) => sum + (finite(item?.kwh) ?? 0), 0));
  const consumerCount = $derived(consumerNodes.length);
  const houses = $derived(
    new Map(deviceList.map((device) => [
      device.name,
      houseLines.direction(device.name, device.online ? device.outputW : 0, device.online ? device.chargeW : 0, live.sequence),
    ])),
  );

  const system = $derived.by(() => {
    if (!snapshot) return null;
    const batteryW = deviceList.length
      ? deviceList.reduce((sum, device) => sum + (device.batteryW || 0), 0)
      : finite(snapshot.battery_power_w) || 0;
    const gridValid = snapshot.grid_power_valid !== false;
    const gridW = gridValid ? finite(snapshot.grid_power_w) || 0 : 0;
    const chargeW = Math.abs(finite(snapshot.inverter_charge_w) || 0);
    return {
      pvW: finite(snapshot.pv_total_w),
      batteryW,
      soc: finite(snapshot.average_soc),
      outputW: finite(snapshot.inverter_output_w),
      chargeW,
      homeW: finite(snapshot.home_load_w),
      gridW,
      gridValid,
    };
  });

  const wireSpecs = $derived.by(() => {
    if (!system) return [];
    const specs = [];
    const toward = (id, watts) => ({ id, token: watts < 0 ? ENERGY.grid : ENERGY.output, watts: Math.abs(watts), reverse: watts < 0 });
    if (mode === "system") {
      const v = system;
      scale.update(Math.max(Math.abs(v.pvW || 0), Math.abs(v.batteryW), Math.abs(v.outputW || 0), Math.abs(v.gridW), v.chargeW));
      if (hardware.pv) specs.push({ id: "pv", token: ENERGY.pv, watts: v.pvW, reverse: false });
      if (hardware.battery) specs.push({ id: "bat", token: ENERGY.battery, watts: v.batteryW, reverse: v.batteryW > 0 });
      specs.push(toward("out", fleetLine.watts(v.outputW, v.chargeW, live.sequence)));
      specs.push({ id: "grid", token: ENERGY.grid, watts: v.gridW, reverse: v.gridW < 0 });
      if (consumerCount) specs.push({ id: "cons", token: ENERGY.home, watts: consumerNodes[0].watts || 0, reverse: false });
    } else {
      const flows = deviceList.map((device) => {
        const house = houses.get(device.name);
        if (!device.online || !house?.active) return 0;
        return house.charging ? -house.watts : house.watts;
      });
      const joined = busFlows(flows, bus);
      const total = joined.total;
      scale.update(Math.max(
        Math.abs(system.gridW),
        Math.abs(total),
        ...deviceList.map((d) => Math.max(Math.abs(d.pvW || 0), Math.abs(d.outputW || 0), Math.abs(d.batteryW || 0), Math.abs(d.chargeW || 0))),
      ));
      Object.entries(joined.segments).forEach(([id, watts]) => specs.push(toward(id, watts)));
      specs.push(toward("trunk", total));
      deviceList.forEach((device, index) => {
        const on = device.online;
        if (device.hasPv) specs.push({ id: `pv${index}`, token: ENERGY.pv, watts: on ? device.pvW : 0, reverse: false });
        if (device.hasBattery) {
          specs.push({ id: `bat${index}`, token: ENERGY.battery, watts: on ? device.batteryW : 0, reverse: (device.batteryW || 0) > 0 });
        }
        specs.push(toward(`out${index}`, flows[index]));
      });
      specs.push({ id: "grid", token: ENERGY.grid, watts: system.gridW, reverse: system.gridW < 0 });
      if (consumerCount) {
        const parts = consumerNodes.map((node) => node.watts || 0);
        const split = busFlows(parts, consumerBus);
        Object.entries(split.segments).forEach(([id, watts]) => specs.push({ id: `c-${id}`, token: ENERGY.home, watts, reverse: false }));
        if (!narrow) specs.push({ id: "c-trunk", token: ENERGY.home, watts: split.total, reverse: false });
        consumerNodes.forEach((node, index) => specs.push({ id: node.id, token: ENERGY.home, watts: parts[index], reverse: false }));
      }
    }
    return specs.map((spec) => {
      const active = activity.isActive(`${mode}:${spec.id}`, spec.watts);
      const width = ribbonWidth(spec.watts, active, scale.reference);
      return { ...spec, active, width, ...FLOW_BUCKETS[flowBucket(spec.watts)], texture: dashTexture(width) };
    });
  });

  function measure() {
    if (!stage) return;
    const origin = stage.getBoundingClientRect();
    const nodes = {};
    stage.querySelectorAll("[data-node]").forEach((el) => {
      nodes[el.dataset.node] = box(el.getBoundingClientRect(), origin);
    });
    const points = {};
    if (mode === "system") {
      const { pv, bat, hub, home, grid } = nodes;
      if (!hub || !home || !grid) return;
      const inset = (hub.r - hub.l) * 0.07;
      if (narrow) {
        if (pv) points.pv = elbow(pv.r, pv.cy, hub.l + inset, hub.cy - (bat ? 12 : 0));
        if (bat) points.bat = elbow(bat.r, bat.cy, hub.l + inset, hub.cy + (pv ? 12 : 0));
        points.out = vertical(hub.cx, hub.b - inset, home.t);
        points.grid = elbow(grid.r, grid.cy, home.l, home.cy);
      } else {
        if (pv) points.pv = elbow(pv.r, pv.cy, hub.l + inset, hub.cy - (bat ? 22 : 0));
        if (bat) points.bat = elbow(bat.r, bat.cy, hub.l + inset, hub.cy + (pv ? 22 : 0));
        points.out = elbow(hub.r - inset, hub.cy, home.l, home.cy);
        points.grid = vertical(grid.cx, grid.t, home.b);
      }
      const { cons } = nodes;
      if (cons) points.cons = narrow ? vertical(home.cx, home.b, cons.t) : elbow(home.r, home.cy, cons.l, cons.cy);
    } else {
      const { home, grid } = nodes;
      if (!home || !grid) return;
      const hubs = deviceList.map((_, index) => nodes[`hub${index}`]).filter(Boolean);
      if (!hubs.length) return;
      const hubsRight = Math.max(...hubs.map((hub) => hub.r));
      const busX = Math.round(narrow ? (hubsRight + home.r) / 2 : hubsRight + (home.l - hubsRight) / 2);
      const junction = narrow ? home.t : home.cy;
      const rows = [];
      deviceList.forEach((_, index) => {
        const pv = nodes[`pv${index}`];
        const bat = nodes[`bat${index}`];
        const hub = nodes[`hub${index}`];
        if (!hub) return;
        const inset = (hub.r - hub.l) * 0.07;
        if (pv) points[`pv${index}`] = elbow(pv.r, pv.cy, hub.l + inset, hub.cy - (bat ? 12 : 0));
        if (bat) points[`bat${index}`] = elbow(bat.r, bat.cy, hub.l + inset, hub.cy + (pv ? 12 : 0));
        points[`out${index}`] = [[hub.r - inset, hub.cy], [busX, hub.cy]];
        rows.push({ index, y: hub.cy });
      });
      const above = rows.filter((row) => row.y < junction - 0.5).sort((a, b) => a.y - b.y);
      const below = rows.filter((row) => row.y > junction + 0.5).sort((a, b) => b.y - a.y);
      above.forEach((row, k) => {
        points[`bus-above${k}`] = [[busX, row.y], [busX, above[k + 1]?.y ?? junction]];
      });
      below.forEach((row, k) => {
        points[`bus-below${k}`] = [[busX, row.y], [busX, below[k + 1]?.y ?? junction]];
      });
      if (narrow) {
        points.grid = elbow(grid.r, grid.cy, home.l, home.cy);
      } else {
        points.trunk = [[busX, junction], [home.l, junction]];
        points.grid = vertical(grid.cx, grid.t, home.b);
      }
      bus = { above: above.map((row) => row.index), below: below.map((row) => row.index) };
      consumerWires(points, nodes, home);
    }
    geometry = points;
  }

  /** Home's wires to the consumer nodes: one bus beside them, joined at Home's side, or below it on a phone. */
  function consumerWires(points, nodes, home) {
    const rows = consumerNodes.map((node, index) => ({ index, box: nodes[node.id] })).filter((row) => row.box);
    if (!rows.length) return;
    const busX = Math.round(narrow ? home.cx : home.r + (rows[0].box.l - home.r) / 2);
    const junction = narrow ? home.b : home.cy;
    rows.forEach(({ index, box: row }) => {
      points[consumerNodes[index].id] = narrow ? [[busX, row.cy], [row.r, row.cy]] : [[busX, row.cy], [row.l, row.cy]];
    });
    const above = rows.filter((row) => row.box.cy < junction - 0.5).sort((a, b) => a.box.cy - b.box.cy);
    const below = rows.filter((row) => row.box.cy > junction + 0.5).sort((a, b) => b.box.cy - a.box.cy);
    above.forEach((row, k) => {
      points[`c-bus-above${k}`] = [[busX, row.box.cy], [busX, above[k + 1]?.box.cy ?? junction]];
    });
    below.forEach((row, k) => {
      points[`c-bus-below${k}`] = [[busX, row.box.cy], [busX, below[k + 1]?.box.cy ?? junction]];
    });
    if (!narrow) points["c-trunk"] = [[home.r, home.cy], [busX, home.cy]];
    consumerBus = { above: above.map((row) => row.index), below: below.map((row) => row.index) };
  }

  $effect(() => {
    if (!stage) return;
    const observer = new ResizeObserver(() => {
      size = { width: stage.clientWidth, height: stage.clientHeight };
      measure();
    });
    observer.observe(stage);
    return () => observer.disconnect();
  });

  $effect(() => {
    void mode;
    void deviceKey;
    void consumerCount;
    void narrow;
    void prefs.density;
    void prefs.lang;
    void snapshot !== null;
    requestAnimationFrame(measure);
  });

  const drawn = $derived(
    wireSpecs
      .filter((spec) => geometry[spec.id])
      .map((spec) => ({ ...spec, points: geometry[spec.id], d: roundedPath(geometry[spec.id]), runs: runs(geometry[spec.id]) })),
  );

  const f = $derived(fmt());
  const batteryWord = (w) => t(`flow.${batteryDirection(w)}`);
  const gridWord = (w, valid) => t(`flow.${gridDirection(w, valid)}`);
  const socText = (device) => (!device.online ? "—" : device.soc !== null ? f.percent(device.soc) : t("flow.noSoc"));
  const consumerLabel = (node) => (node.kind === "other" ? t("flow.otherConsumers") : node.kind === "total" ? t("flow.consumers") : node.name);
  const leftRow = (index, offset, alone) => (alone ? `${index * 2 + 1} / span 2` : `${index * 2 + 1 + offset}`);
  const ariaLabel = $derived(
    system
      ? [
          [
            ...(hardware.pv ? [`${t("flow.solar")} ${f.power(system.pvW)}`] : []),
            ...(hardware.battery ? [`${t("flow.battery")} ${f.power(system.batteryW, { signed: true })}`] : []),
            `${t("flow.home")} ${f.power(system.homeW)}`,
            ...consumerNodes.map((node) => `${consumerLabel(node)} ${node.watts === null ? t("device.offline") : f.power(node.watts)}`),
            `${t("flow.grid")} ${system.gridValid ? f.power(system.gridW, { signed: true }) : t("flow.offline")}`,
          ].join(", "),
          ...(mode === "devices"
            ? deviceList.filter((device) => device.hasBattery).map((device) => t("flow.ariaSoc", { name: device.name, soc: device.online ? socText(device) : t("device.offline") }))
            : []),
        ].join("; ")
      : t("flow.waiting"),
  );
  const pvToday = $derived(channelKwh(today, "pv_yield").kwh);
  const homeToday = $derived(channelKwh(today, "home_consumption").kwh);
  const importToday = $derived(channelKwh(today, "grid_import").kwh);
  const exportToday = $derived(channelKwh(today, "grid_export").kwh);
</script>

{#snippet actions()}
  <Segmented
    options={[{ value: "system", label: t("flow.system") }, { value: "devices", label: t("flow.perDevice") }]}
    value={flowPref.mode}
    label={t("flow.title")}
    onchange={setFlowMode}
  />
{/snippet}

<Card icon="zap" tone="c-out" title={t("flow.title")} subtitle={t("flow.sub")} {span} actions={fixedMode ? undefined : actions} className="flow-card">
  {#if !system}
    <div class="skeleton flow-skeleton" aria-busy="true" aria-label={t("flow.waiting")}></div>
  {:else}
    <div
      class="flow-stage {mode}"
      class:consumers={consumerCount > 0}
      class:narrow
      class:stale
      bind:this={stage}
      role="img"
      aria-label={ariaLabel}
      data-testid="energy-flow"
      data-mode={mode}
    >
      <svg class="wires" aria-hidden="true" width={size.width} height={size.height}>
        {#each drawn as wire (wire.id)}
          {#if wire.active}
            {#each narrow ? NARROW_GLOW_BANDS : GLOW_BANDS as band (band.grow)}
              <path class="wire-glow" d={wire.d} stroke={`var(${wire.token})`} stroke-width={wire.width + band.grow} stroke-opacity={wire.glow * band.share}></path>
            {/each}
          {/if}
        {/each}
        {#each drawn as wire (wire.id)}
          <path class="wire-track" class:idle={!wire.active} d={wire.d} stroke={`var(${wire.token})`} stroke-width={wire.active ? wire.width + 2 : wire.width} data-wire={wire.id}></path>
        {/each}
      </svg>
      <div class="dash-layer" aria-hidden="true">
        {#each drawn as wire (wire.id)}
          {#if wire.active}
            {#each wire.runs as run, index (index)}
              <div
                class="run"
                data-run={wire.id}
                style:left={`${run.x}px`}
                style:top={`${run.y - wire.width / 2}px`}
                style:width={`${run.length}px`}
                style:height={`${wire.width}px`}
                style:transform={`rotate(${run.angle}deg)`}
                style:opacity={wire.alpha}
                style:--c={`var(${wire.token})`}
              >
                <div
                  class="dashes"
                  style:width={`${run.length + DASH_PERIOD_PX}px`}
                  style:background-image={wire.texture.image}
                  style:background-size={wire.texture.size}
                  style:background-position={dashPhase(run.before)}
                  style:transform={`translateX(-${DASH_PERIOD_PX}px)`}
                  use:flowDashes={{ active: wire.active, reverse: wire.reverse, animate: prefs.animate && !stale, slow: prefs.serverAnimation === "reduced", speed: wire.speed }}
                ></div>
              </div>
            {/each}
          {/if}
        {/each}
      </div>

      {#if mode === "system"}
        {#if hardware.pv}
          <svelte:element this={links.solar ? "a" : "div"} class="node c-pv n-pv" data-node="pv" {...opens(links.solar)}>
            <div class="icon-tile"><Icon name="solar-panel" /></div>
            <div class="node-label">{t("flow.solar")}</div>
            <div class="node-value num">{f.power(system.pvW)}</div>
            <div class="node-foot"><span>{t("common.today")}</span><b class="num">{f.energy(pvToday)}</b></div>
          </svelte:element>
        {/if}
        {#if hardware.battery}
          <svelte:element this={links.battery ? "a" : "div"} class="node c-bat n-bat" data-node="bat" {...opens(links.battery)}>
            <div class="icon-tile"><Icon name="battery-charging" /></div>
            <div class="node-label"><span class="node-name">{t("flow.battery")}</span><span class="node-state"><span class="sep">{" · "}</span>{batteryWord(system.batteryW)}</span></div>
            <div class="node-value num">{f.power(system.batteryW, { signed: true })}</div>
            <div class="node-foot"><span>{t("flow.soc")}</span><b class="num">{f.percent(system.soc)}</b></div>
          </svelte:element>
        {/if}
        <div class="hub c-inv" data-node="hub">
          <div>
            <Icon name="zap" />
            <div class="hub-value num">{f.power(system.outputW)}</div>
            <div class="hub-label">{t("flow.inverter")}</div>
            {#if system.chargeW >= 8}<div class="hub-charge num c-grid">{t("flow.acCharging", { v: f.power(system.chargeW) })}</div>{/if}
          </div>
        </div>
        <svelte:element this={links.home ? "a" : "div"} class="node c-out n-home" data-node="home" {...opens(links.home)}>
          <div class="icon-tile"><Icon name="house" /></div>
          <div class="node-label">{t("flow.home")}</div>
          <div class="node-value num">{f.power(system.homeW)}</div>
          <div class="node-foot"><span>{t("common.today")}</span><b class="num">{f.energy(homeToday)}</b></div>
        </svelte:element>
        <svelte:element this={links.grid ? "a" : "div"} class="node c-grid n-grid" class:offline={!system.gridValid} data-node="grid" {...opens(links.grid)}>
          <div class="icon-tile"><Icon name="utility-pole" /></div>
          <div class="node-label"><span class="node-name">{t("flow.grid")}</span><span class="node-state"><span class="sep">{" · "}</span>{gridWord(system.gridW, system.gridValid)}</span></div>
          <div class="node-value num">{system.gridValid ? f.power(system.gridW, { signed: true }) : "—"}</div>
          <div class="node-foot" data-testid="grid-imported-today"><span>{t("flow.importedToday")}</span><b class="num">{f.energy(importToday)}</b></div>
          <div class="node-foot next" data-testid="grid-exported-today"><span>{t("flow.exportedToday")}</span><b class="num">{f.energy(exportToday)}</b></div>
        </svelte:element>
        {#if consumerCount}
          <a class="node c-out n-cons" href={href("consumers")} data-node="cons" data-testid="flow-consumers">
            <div class="icon-tile"><Icon name="plug-zap" /></div>
            <div class="node-label">{t("flow.consumers")}</div>
            <div class="node-value num">{f.power(consumerNodes[0].watts)}</div>
            <div class="node-foot"><span>{t("common.today")}</span><b class="num">{f.energy(consumersToday)}</b></div>
          </a>
        {/if}
      {:else}
        {#each deviceList as device, index (device.name)}
          {#if device.hasPv}
            <svelte:element this={pageOf(device).inverter ? "a" : "div"} class="node c-pv col-l" class:offline={!device.online} data-node={`pv${index}`} style:grid-row={leftRow(index, 0, !device.hasBattery)} {...opens(pageOf(device).inverter)}>
              <div class="icon-tile sm"><Icon name="solar-panel" /></div>
              <div class="node-label ellipsis" title={`${device.name} · ${t("flow.solar")}`}>{device.name} · {t("flow.solar")}</div>
              <div class="node-value num">{device.online ? f.power(device.pvW) : "—"}</div>
            </svelte:element>
          {/if}
          {#if device.hasBattery}
            <svelte:element this={pageOf(device).battery ? "a" : "div"} class="node c-bat col-l" class:offline={!device.online} data-node={`bat${index}`} style:grid-row={leftRow(index, 1, !device.hasPv)} {...opens(pageOf(device).battery)}>
              <div class="icon-tile sm"><Icon name="battery-charging" /></div>
              <div class="node-label ellipsis" title={`${device.name} · ${device.online ? batteryWord(device.batteryW) : t("device.offline")}`}><span class="node-name">{device.name}</span><span class="node-state"><span class="sep">{" · "}</span>{device.online ? batteryWord(device.batteryW) : t("device.offline")}</span></div>
              <div class="node-value num">{device.online ? f.power(device.batteryW, { signed: true }) : "—"}</div>
              <div class="soc-row">
                {#if !device.online || device.soc !== null}
                  <Bar value={device.online ? device.soc : null} label={`${device.name} ${t("flow.soc")}`} />
                {/if}
                <b class="soc-value num ellipsis">{socText(device)}</b>
              </div>
            </svelte:element>
          {/if}
          <div class="hub small c-inv" class:offline={!device.online} data-node={`hub${index}`} style:grid-row={`${index * 2 + 1} / span 2`}>
            <div>
              <Icon name={device.online ? "zap" : "wifi-off"} />
              <div class="hub-value num">{device.online ? (houses.get(device.name)?.charging ? f.power(-houses.get(device.name).watts, { signed: true }) : f.power(device.outputW)) : "—"}</div>
              <div class="hub-label ellipsis" title={device.name}>{device.name}</div>
            </div>
          </div>
        {/each}
        <svelte:element this={links.home ? "a" : "div"} class="node c-out col-r home-node" data-node="home" style:grid-row={narrow ? `${deviceList.length * 2 + 1}` : `1 / span ${deviceList.length}`} {...opens(links.home)}>
          <div class="icon-tile sm"><Icon name="house" /></div>
          <div class="node-label">{t("flow.home")}</div>
          <div class="node-value num">{f.power(system.homeW)}</div>
          <div class="node-foot"><span>{t("common.today")}</span><b class="num">{f.energy(homeToday)}</b></div>
        </svelte:element>
        <svelte:element this={links.grid ? "a" : "div"} class="node c-grid col-r grid-node" class:offline={!system.gridValid} data-node="grid" style:grid-row={narrow ? `${deviceList.length * 2 + 1}` : `${deviceList.length + 1} / span ${deviceList.length}`} {...opens(links.grid)}>
          <div class="icon-tile sm"><Icon name="utility-pole" /></div>
          <div class="node-label ellipsis" title={`${t("flow.grid")} · ${gridWord(system.gridW, system.gridValid)}`}><span class="node-name">{t("flow.grid")}</span><span class="node-state"><span class="sep">{" · "}</span>{gridWord(system.gridW, system.gridValid)}</span></div>
          <div class="node-value num">{system.gridValid ? f.power(system.gridW, { signed: true }) : "—"}</div>
          <div class="node-foot" data-testid="grid-imported-today"><span>{t("flow.importedToday")}</span><b class="num">{f.energy(importToday)}</b></div>
          <div class="node-foot next" data-testid="grid-exported-today"><span>{t("flow.exportedToday")}</span><b class="num">{f.energy(exportToday)}</b></div>
        </svelte:element>
        {#if consumerCount}
          <div class="consumer-column" data-testid="flow-consumers" style:grid-row={narrow ? `${deviceList.length * 2 + 2}` : `1 / span ${deviceList.length * 2}`}>
            {#each consumerNodes as node (node.id)}
              <a
                class="node consumer {node.kind === 'other' ? 'c-idle' : 'c-out'}"
                class:other={node.kind === "other"}
                class:offline={node.kind === "consumer" && !node.online}
                href={href("consumers")}
                data-node={node.id}
                data-consumer={node.kind === "consumer" ? node.name : undefined}
                data-testid={node.kind === "other" ? "flow-consumers-other" : "flow-consumer"}
              >
                <div class="node-label ellipsis" title={consumerLabel(node)}>{consumerLabel(node)}</div>
                <div class="node-value num">{node.watts === null ? "—" : f.power(node.watts)}</div>
              </a>
            {/each}
          </div>
        {/if}
      {/if}
    </div>
  {/if}
</Card>

<style>
  .flow-skeleton { height: 360px; }
  :global(.flow-card) { display: flex; flex-direction: column; }
  .flow-stage { position: relative; margin: auto 0; }
  .flow-stage.system { height: 360px; }
  .flow-stage.stale { opacity: 0.55; }
  .wires { position: absolute; inset: 0; overflow: visible; pointer-events: none; }
  .wire-glow, .wire-track { fill: none; stroke-linecap: round; stroke-linejoin: round; }
  .wire-track { opacity: 0.22; }
  .wire-track.idle { stroke-dasharray: 3 7; opacity: 0.35; }
  .dash-layer { position: absolute; inset: 0; pointer-events: none; }
  .run { position: absolute; transform-origin: 0 50%; overflow: hidden; border-radius: 999px; }
  .dashes { height: 100%; background-repeat: repeat-x; will-change: transform; }

  .node {
    position: absolute; width: 214px; padding: 14px 16px; border-radius: 16px; z-index: 1;
    background: color-mix(in srgb, var(--c) 7%, var(--m-surface-2));
    border: 1px solid color-mix(in srgb, var(--c) 38%, transparent);
    box-shadow: 0 0 0 4px color-mix(in srgb, var(--c) 4%, transparent), 0 12px 32px color-mix(in srgb, var(--c) 9%, transparent);
    display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 4px 12px; align-items: center;
  }
  .node .icon-tile { grid-row: span 2; }
  .node.offline { opacity: 0.55; border-style: dashed; box-shadow: none; }
  .node-label { font-size: 12.5px; color: var(--m-muted); font-weight: 500; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .node-value { font-size: 22px; font-weight: 650; letter-spacing: -0.02em; line-height: 1.15; white-space: nowrap; }
  .node-foot { grid-column: 1 / -1; display: flex; justify-content: space-between; gap: 8px; font-size: 12px; color: var(--m-muted); border-top: 1px solid var(--m-line); margin-top: 8px; padding-top: 8px; }
  .node-foot b { color: var(--m-text); font-weight: 600; white-space: nowrap; }
  .node-foot.next { border-top: 0; margin-top: 2px; padding-top: 0; }
  .n-pv { left: 0; top: 8px; }
  .n-bat { left: 0; bottom: 8px; }
  .flow-stage.system:not(.narrow):not(:has(.n-bat)) .n-pv,
  .flow-stage.system:not(.narrow):not(:has(.n-pv)) .n-bat { top: 50%; bottom: auto; transform: translateY(-50%); }
  .n-home { right: 0; top: 8px; }
  .n-grid { right: 0; bottom: 8px; }
  .hub {
    position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%); z-index: 1;
    width: 136px; height: 136px; border-radius: 50%; display: grid; place-items: center; text-align: center;
    background: radial-gradient(circle at 50% 35%, color-mix(in srgb, var(--c) 16%, var(--m-surface-2)), var(--m-surface-2) 70%);
    border: 1px solid color-mix(in srgb, var(--c) 38%, transparent);
    box-shadow: 0 0 0 8px color-mix(in srgb, var(--c) 5%, transparent), 0 0 48px color-mix(in srgb, var(--c) 13%, transparent);
  }
  .hub :global(svg.i) { width: 24px; height: 24px; color: var(--c); }
  .hub-label { font-size: 11.5px; color: var(--m-muted); margin-top: 2px; max-width: 110px; }
  .hub-value { font-size: 18px; font-weight: 650; }
  .hub-charge { font-size: 11px; color: var(--m-muted); margin-top: 2px; }
  .hub-charge::before { content: ""; display: inline-block; width: 6px; height: 6px; border-radius: 50%; background: var(--c); margin-right: 5px; vertical-align: 1px; }
  .hub.offline { opacity: 0.55; border-style: dashed; }
  .soc-row { grid-column: 1 / -1; display: flex; align-items: center; gap: 8px; margin-top: 4px; }
  .soc-row :global(.bar) { flex: 1 1 auto; min-width: 0; height: 5px; }
  .soc-value { font-size: 12px; font-weight: 600; }

  a.node { color: inherit; text-decoration: none; }
  a.node:hover { border-color: var(--c); }
  a.node:focus-visible { outline: 2px solid var(--c); outline-offset: 2px; }
  .flow-stage.system.consumers:not(.narrow) {
    --side: clamp(140px, 22%, 214px);
    --gap: clamp(20px, 4%, 40px);
  }
  .flow-stage.system.consumers:not(.narrow) .node { width: var(--side); padding: 12px 14px; }
  .flow-stage.system.consumers:not(.narrow) .node-value { font-size: 19px; }
  .flow-stage.system.consumers:not(.narrow) :is(.n-home, .n-grid) { right: calc(var(--side) + var(--gap)); }
  .flow-stage.system.consumers:not(.narrow) .hub { left: calc((100% - var(--side) - var(--gap)) / 2); width: 120px; height: 120px; }
  .n-cons { right: 0; top: 8px; }
  .flow-stage.system.narrow .n-cons { grid-column: 3; grid-row: 4; margin-top: 14px; }
  .consumer-column { display: flex; flex-direction: column; justify-content: center; gap: 8px; min-width: 0; z-index: 1; }
  .flow-stage.devices .node.consumer { padding: 8px 12px; grid-template-columns: minmax(0, 1fr); gap: 0; box-shadow: none; }
  .flow-stage.devices .node.consumer .node-value { font-size: 16px; }

  .flow-stage.devices {
    display: grid; grid-template-columns: minmax(0, 214px) minmax(40px, 1fr) 112px minmax(40px, 1fr) minmax(0, 214px);
    row-gap: 14px; align-items: center; padding: 4px 0;
  }
  .flow-stage.devices .node, .flow-stage.devices .hub { position: relative; left: auto; right: auto; top: auto; bottom: auto; transform: none; }
  .flow-stage.devices .node { width: 100%; padding: 11px 14px; }
  .flow-stage.devices .node-value { font-size: 18px; }
  .flow-stage.devices .hub { width: 104px; height: 104px; justify-self: center; grid-column: 3; }
  .flow-stage.devices .hub-value { font-size: 15px; }
  .flow-stage.devices .col-l { grid-column: 1; }
  .flow-stage.devices .col-r { grid-column: 5; }
  .flow-stage.devices.consumers:not(.narrow) {
    grid-template-columns: minmax(0, 190px) minmax(24px, 1fr) 104px minmax(24px, 1fr) minmax(0, 180px) minmax(20px, 0.5fr) minmax(0, 150px);
  }
  .flow-stage.devices.consumers:not(.narrow) .consumer-column { grid-column: 7; align-self: center; }

  .flow-stage.system.narrow { height: auto; display: grid; grid-template-columns: minmax(0, 1fr) 32px 128px; row-gap: 10px; align-items: center; }
  .flow-stage.system.narrow .node, .flow-stage.system.narrow .hub { position: relative; left: auto; right: auto; top: auto; bottom: auto; transform: none; }
  .flow-stage.system.narrow .node { width: 100%; padding: 10px 12px; grid-template-columns: minmax(0, 1fr); }
  .flow-stage.system.narrow .node .icon-tile { display: none; }
  .flow-stage.system.narrow .node-value { font-size: 19px; }
  .flow-stage.system.narrow .node-foot { flex-direction: column; gap: 0; }
  .flow-stage.system.narrow .hub { width: 104px; height: 104px; grid-column: 3; grid-row: 1 / span 2; justify-self: center; }
  .flow-stage.system.narrow:is(:not(:has(.n-pv)), :not(:has(.n-bat))) .hub { grid-row: 1; }
  .flow-stage.system.narrow .n-pv { grid-column: 1; grid-row: 1; }
  .flow-stage.system.narrow .n-bat { grid-column: 1; grid-row: 2; }
  .flow-stage.system.narrow:not(:has(.n-pv)) .n-bat { grid-row: 1; }
  .flow-stage.system.narrow :is(.n-home, .n-grid) { grid-row: 3; align-self: stretch; margin-top: 14px; grid-template-rows: auto auto 1fr; }
  .flow-stage.system.narrow :is(.n-home, .n-grid) .node-foot { align-self: end; }
  .flow-stage.system.narrow:not(:has(.n-pv, .n-bat)) :is(.n-home, .n-grid) { grid-row: 2; }
  .flow-stage.system.narrow .n-home { grid-column: 3; }
  .flow-stage.system.narrow .n-grid { grid-column: 1; }
  .flow-stage.narrow :is(.node-name, .node-state) { display: block; overflow: hidden; text-overflow: ellipsis; }
  .flow-stage.narrow .node-state .sep { display: none; }
  .flow-stage.devices.narrow { grid-template-columns: minmax(0, 1fr) 32px 80px 48px; row-gap: 10px; }
  .flow-stage.devices.narrow .node { padding: 9px 12px; grid-template-columns: minmax(0, 1fr); }
  .flow-stage.devices.narrow .node .icon-tile { display: none; }
  .flow-stage.devices.narrow .node-value { font-size: 17px; }
  .flow-stage.devices.narrow .hub { width: 80px; height: 80px; }
  .flow-stage.devices.narrow .hub :global(svg.i) { display: none; }
  .flow-stage.devices.narrow .hub-label { max-width: 64px; margin-top: 0; }
  .flow-stage.devices.narrow .hub-value { font-size: 14px; }
  .flow-stage.devices.narrow .node-foot { flex-direction: column; gap: 0; }
  .flow-stage.devices.narrow .home-node, .flow-stage.devices.narrow .grid-node { align-self: stretch; margin-top: 14px; grid-template-rows: auto auto 1fr; }
  .flow-stage.devices.narrow :is(.home-node, .grid-node) .node-foot { align-self: end; }
  .flow-stage.devices.narrow .home-node { grid-column: 3 / 5; }
  .flow-stage.devices.narrow .grid-node { grid-column: 1; }
  .flow-stage.devices.narrow .consumer-column { grid-column: 1; margin-top: 14px; }
</style>

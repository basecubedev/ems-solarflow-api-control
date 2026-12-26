<!-- SPDX-FileCopyrightText: 2026 basecubedev -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
<script>
  import Icon from "../../../shared/ui/Icon.svelte";
  import DeviceCard from "./DeviceCard.svelte";
  import SettingField from "./SettingField.svelte";
  import CatalogText from "./CatalogText.svelte";
  import HomeWizardPairing from "./HomeWizardPairing.svelte";
  import { HOMEWIZARD_TYPE, PAIRING_NAME_FIELD, SERIAL_FIELD, TOKEN_FIELD } from "../lib/homewizard.js";
  import { t, say, catalogText } from "../i18n/i18n.svelte.js";
  import { settings, setHardwareValues, operatingLine } from "../state/settings.svelte.js";
  import { sources, saveCredential } from "../state/sources.svelte.js";
  import BridgePasswordField from "./BridgePasswordField.svelte";
  import PvInputsField from "./PvInputsField.svelte";
  import PvInputHints from "./PvInputHints.svelte";
  import { activateConnection, KEEP_PREVIOUS, samePaths } from "../lib/discovery.js";
  import {
    NO_GRID_METER,
    activateGridMeter,
    gridAlternatives,
    meterSetUp,
    parkGridMeter,
    removeGridAlternative,
    commonDefaults,
    connectionSource,
    d0Serial,
    deviceFallbacks,
    deviceFields,
    deviceKind,
    E3DC_DEFAULTS,
    SUNSPEC_DEFAULTS,
    newSunSpec,
    fieldKey,
    generations,
    gridFields,
    gridIsMqtt,
    gridValue,
    gridVariant,
    hardwareModel,
    maturityWords,
    modelsForGeneration,
    mqttControl,
    newE3dc,
    newLocalInverter,
    newMqttInverter,
    newOpenDtu,
    newAhoyDtu,
    newEz1,
    newModbusInverter,
    newMarstek,
    newAnker,
    MARSTEK_DEFAULTS,
    ANKER_DEFAULTS,
    manualBroker,
    mqttDefaultPort,
    mqttUsesTls,
    operationWords,
    onLocalBroker,
    OPENDTU_DEFAULTS,
    AHOYDTU_DEFAULTS,
    EZ1_DEFAULTS,
    MODBUS_INVERTER_DEFAULTS,
    PV_INPUT_KINDS,
    pvHints,
    reasonKey,
    removeDevice,
    savedByOriginalName,
    setBroker,
    setD0Serial,
    setDeviceValue,
    setGridPassword,
    setGridPort,
    setGridValue,
    setInputEmpty,
    setMqttValue,
    switchGridType,
    UNUSED_PV_INPUTS,
    VALIDATION_MATURITIES,
  } from "../lib/devices.js";
  import { CONSUMER_FAMILY } from "../lib/mqtt.js";
  import { unreadableInput } from "../../../shared/lib/forms.js";
  import { CONNECTION_RULES } from "../../../shared/lib/valueRules.js";

  /** focus: a device's index and a field path to open its card at, as the Customized tab's Show asks. */
  let { config, focus = null } = $props();


  const catalog = $derived(config.catalog);
  const draft = $derived(settings.draft);
  const devices = $derived(Array.isArray(draft?.devices) ? draft.devices : []);
  const meter = $derived(draft?.grid_meter || {});
  const alternatives = $derived(gridAlternatives(draft));
  const meterTls = $derived(mqttUsesTls(meter.mqtt));
  const broker = $derived(draft?.zendure_mqtt || {});
  const fields = $derived(deviceFields(catalog));
  const defaults = $derived(deviceFallbacks(commonDefaults(catalog), draft?.features, settings.fields));
  const savedDevices = $derived(savedByOriginalName(settings.editable?.devices));
  const variants = $derived(Object.values(catalog?.grid_meter_variants || {}));
  const meterType = $derived(String(meter.type || ""));
  const meterModel = $derived(gridVariant(catalog, meterType)?.label ? catalogText(gridVariant(catalog, meterType).label) : { text: t("devices.grid.none") });
  const portHelp = $derived(gridVariant(catalog, meterType)?.port_description ? catalogText(gridVariant(catalog, meterType).port_description) : { text: t("devices.field.port.hint") });
  const meterIsMqtt = $derived(gridIsMqtt(catalog, meterType));
  const meterFields = $derived(gridFields(catalog, meter).filter((field) => field.path !== SERIAL_FIELD && field.path !== PAIRING_NAME_FIELD));
  const named = $derived(broker.managed === "named");
  const hints = $derived(Array.isArray(config.pv_input_hints) ? config.pv_input_hints : []);
  let ports = {};
  let added = $state(-1);
  let keys = $state([]);
  let made = 0;

  /**
   * A key per device that stays with it when another one is removed, so a
   * card's open state and inputs never pass to its neighbour. Devices the
   * page did not add here (loaded, discarded, found) get theirs when they appear.
   */
  $effect.pre(() => {
    const count = devices.length;
    if (keys.length === count) return;
    keys = count < keys.length ? keys.slice(0, count) : [...keys, ...Array.from({ length: count - keys.length }, () => `device-${(made += 1)}`)];
  });

  let mqttForm = $state(null);
  let mqttError = $state("");
  let mqttBusy = $state(false);

  function openMqttForm() {
    mqttForm = { name: "", host: "", port: "", security: "plain", username: "", password: "" };
    mqttError = "";
  }

  /**
   * A new MQTT inverter, on a local broker when one is typed. Its username and
   * password are saved as a discovery credential first, and the device names
   * that credential, so no password enters the settings draft.
   */
  async function addMqtt(event) {
    event.preventDefault();
    if (unreadableInput(event.currentTarget)) return;
    const broker = manualBroker(mqttForm);
    if (broker?.authPartial) {
      mqttError = "partial";
      return;
    }
    let credential = "";
    if (broker?.hasAuth) {
      mqttBusy = true;
      const saved = await saveCredential({ label: broker.ref, username: broker.username, password: broker.password });
      mqttBusy = false;
      const match = (saved || []).find((entry) => String(entry.id) === broker.ref);
      if (!match) {
        mqttError = "credential";
        return;
      }
      credential = String(match.id);
    }
    const device = newMqttInverter(devices, catalog);
    add(broker ? onLocalBroker(device, broker, credential) : device);
    mqttForm = null;
  }

  function update(index, next) {
    const list = [...devices];
    list[index] = next;
    setHardwareValues({ devices: list });
  }

  function add(device) {
    added = devices.length;
    setHardwareValues({ devices: [...devices, device] });
  }

  function remove(index) {
    added = -1;
    keys = keys.filter((_, position) => position !== index);
    setHardwareValues(removeDevice(draft, index));
  }

  function markInput(index, device, number, empty) {
    update(index, setInputEmpty(device, number, empty, savedDevices.get(device.original_name) ?? null));
  }

  function hintFlag(device) {
    return pvHints(hints, device).length ? t("devices.pvHint.flag") : "";
  }

  /** Whether a folded group of a device's fields holds the field Show asked for. */
  function focused(target, group) {
    return target.index !== undefined && focus?.device === target.index && group.some((field) => field.path === focus.path);
  }

  /** The inverters read over their makers' Modbus register maps: one card, their names, hints and defaults. */
  const MODBUS_CARDS = {
    huawei_sun2000_modbus: { key: "huawei", defaults: MODBUS_INVERTER_DEFAULTS.huawei_sun2000_modbus, model: () => t("devices.model.huawei") },
    sungrow_modbus: { key: "sungrow", defaults: MODBUS_INVERTER_DEFAULTS.sungrow_modbus, model: () => t("devices.model.sungrow") },
    victron_gx_modbus: { key: "victron", defaults: MODBUS_INVERTER_DEFAULTS.victron_gx_modbus, model: () => t("devices.model.victron") },
  };

  /** The two DTUs' cards differ only in their names, hints and defaults. */
  const DTU_CARDS = {
    opendtu_http: { key: "opendtu", defaults: OPENDTU_DEFAULTS, model: () => t("devices.model.opendtu") },
    ahoydtu_http: { key: "ahoydtu", defaults: AHOYDTU_DEFAULTS, model: () => t("devices.model.ahoydtu") },
  };

  function sourceLabel(device) {
    const source = connectionSource(device);
    if (source === "zendure_mqtt") return t("settings.source.zendure_cloud_mqtt");
    if (source === "local_mqtt") return t("settings.source.local_mqtt");
    if (source === "modbus_tcp") return t("settings.kind.e3dc_modbus");
    if (source === "opendtu_http") return t("settings.kind.opendtu_http");
    if (source === "sunspec_modbus") return t("settings.kind.sunspec_modbus");
    if (source === "ahoydtu_http") return t("settings.kind.ahoydtu_http");
    if (source === "apsystems_ez1") return t("settings.kind.apsystems_ez1");
    if (source === "huawei_sun2000_modbus") return t("settings.kind.huawei_sun2000_modbus");
    if (source === "sungrow_modbus") return t("settings.kind.sungrow_modbus");
    if (source === "victron_gx_modbus") return t("settings.kind.victron_gx_modbus");
    if (source === "marstek_venus") return t("settings.kind.marstek_venus");
    if (source === "anker_solix") return t("settings.kind.anker_solix");
    if (source === "local_api") return t("settings.kind.local_api");
    return "";
  }

  function endpoint(item) {
    const address = String(item?.ip || "") + (item?.port ? `:${item.port}` : "");
    return address || t("devices.addressMissing");
  }

  function localSummary(device) {
    const parts = [device.name || t("settings.unnamed"), endpoint(device), device.sn ? `SN ${device.sn}` : t("devices.serialMissing")];
    if (device.max_power != null && device.max_power !== "") parts.push(`${device.max_power} W`);
    return parts.join(" · ");
  }

  function mqttSummary(device) {
    const identity = device.serial_number || device.device_id || "";
    const generation = generations(catalog).find((entry) => entry.id === device.hardware_generation);
    return [device.name || t("settings.unnamed"), identity ? `ID ${identity}` : t("devices.idMissing"), generation?.label ? catalogText(generation.label).text : ""].filter(Boolean).join(" · ");
  }

  function externalState(device) {
    if (!device.entry) return "added";
    if (device.proposal_id) return device.catalog_retired ? "readOnApply" : "moves";
    return device.catalog_retired ? "notRead" : "read";
  }

  function meterMeta(item = meter) {
    const type = String(item.type || "");
    if (gridIsMqtt(catalog, type)) {
      const mqtt = item.mqtt || {};
      if (mqtt.broker_ref) return t("devices.grid.brokerProfile", { ref: mqtt.broker_ref });
      if (mqtt.host) return String(mqtt.host) + (mqtt.port ? `:${mqtt.port}` : "");
      return type ? t("devices.grid.brokerMissing") : t("devices.notConfigured");
    }
    if (!item.ip) return type ? t("devices.addressMissing") : t("devices.notConfigured");
    return endpoint(item);
  }

  function meterWords(item) {
    const variant = gridVariant(catalog, String(item.type || ""));
    return variant?.label ? catalogText(variant.label) : { text: t("devices.grid.none") };
  }

  /** A path switched on: only one path to an inverter is active, so the one in use goes off (#430). */
  function switchDevice(index, device, value) {
    if (!value) return update(index, { ...device, enabled: false });
    const result = activateConnection(devices, index, catalog);
    if (result) setHardwareValues({ devices: result.devices });
  }

  /** For a switched-off path to an inverter: the entry that is its path in use, named. */
  function keptFor(index) {
    const device = devices[index];
    if (!device || device.enabled !== false) return "";
    const active = samePaths(devices, index).find((position) => position !== index && devices[position]?.enabled !== false);
    return active === undefined ? "" : t("devices.keptPath", { name: devices[active].name || t("settings.unnamed") });
  }

  function chooseMeterType(type) {
    const result = switchGridType(meter, type, catalog, ports);
    ports = result.ports;
    setHardwareValues({ grid_meter: result.meter });
  }

  function own(key, description = true) {
    return { path: key, label: t(`devices.field.${key}`), description: description ? t(`devices.field.${key}.hint`) : "" };
  }
</script>

{#snippet row(target, field)}
  {#if target.grid}{@render gridField(field)}{:else}{@render deviceField(target.device, target.index, field)}{/if}
{/snippet}

{#snippet levelled(list, target)}
  {@const normal = list.filter((field) => !["advanced", "expert", "internal"].includes(field.level))}
  {@const advanced = list.filter((field) => field.level === "advanced")}
  {@const expert = list.filter((field) => field.level === "expert")}
  {#if normal.length}<div class="fields">{#each normal as field (field.path)}{@render row(target, field)}{/each}</div>{/if}
  {#each [["advanced", advanced], ["expert", expert]] as [level, group] (level)}
    {#if group.length}
      <details class="level" open={focused(target, group)}>
        <summary>{t(`settings.edit.level.${level}`)} <span class="muted num">({group.length})</span></summary>
        <div class="fields">{#each group as field (field.path)}{@render row(target, field)}{/each}</div>
      </details>
    {/if}
  {/each}
{/snippet}

{#snippet deviceField(device, index, field)}
  {@const key = fieldKey(field.path)}
  {#if key === UNUSED_PV_INPUTS}
    <PvInputsField {device} onchange={(number, empty) => markInput(index, device, number, empty)} />
  {:else}
    <SettingField {field} value={device[key]} operating={operatingLine(config.operating, key, device?.original_name ?? "")} defaultValue={defaults[key]} onchange={(value) => update(index, setDeviceValue(device, key, value, savedDevices.get(device.original_name) ?? null))} />
  {/if}
{/snippet}

{#snippet inputHints(device, index)}
  {#if PV_INPUT_KINDS.includes(deviceKind(device))}<PvInputHints hints={pvHints(hints, device)} onchange={(number, empty) => markInput(index, device, number, empty)} />{/if}
{/snippet}

{#snippet gridField(field)}
  {#if field.path === TOKEN_FIELD && meterType === HOMEWIZARD_TYPE}
    <HomeWizardPairing ip={meter.ip} port={meter.port} paired={Boolean(meter.token || meter.has_token)} serial={meter.serial || ""} pairingName={meter.pairing_name || ""} onpaired={({ serial, token, pairingName }) => setHardwareValues({ grid_meter: { ...meter, serial, token, pairing_name: pairingName } })} />
  {:else if field.path === TOKEN_FIELD}
    <SettingField {field} type="password" value={meter.token || ""} placeholder={meter.has_token ? t("devices.passwordKeep") : ""} onchange={(value) => setHardwareValues({ grid_meter: { ...meter, token: value } })} />
  {:else if field.path === "grid_meter.mqtt.password"}
    <SettingField field={{ path: field.path, label: t("devices.field.password"), description: t("devices.field.password.hint") }} lang={null} type="password" value={meter.mqtt?.password || ""} disabled={meter.mqtt?.clear_password === true} placeholder={meter.mqtt?.has_password ? t("devices.passwordKeep") : t("devices.passwordOptional")} onchange={(value) => setHardwareValues({ grid_meter: setGridPassword(meter, { password: value }) })} />
    {#if meter.mqtt?.has_password}
      <SettingField field={{ path: "grid_meter.mqtt.clear_password", type: "boolean", label: t("devices.field.clearPassword"), description: t("devices.field.clearPassword.hint") }} lang={null} value={meter.mqtt?.clear_password === true} onchange={(value) => setHardwareValues({ grid_meter: setGridPassword(meter, { clear: value }) })} />
    {/if}
  {:else if field.path === "grid_meter.credentials_ref"}
    <BridgePasswordField {field} value={gridValue(meter, field.path)} onchange={(value) => setHardwareValues({ grid_meter: setGridValue(meter, field.path, value) })} />
  {:else}
    <SettingField {field} value={gridValue(meter, field.path)} defaultValue={field.path === "grid_meter.mqtt.port" ? mqttDefaultPort(meterTls) : undefined} onchange={(value) => setHardwareValues({ grid_meter: setGridValue(meter, field.path, value) })} />
    {#if field.path === "grid_meter.ip"}
      <SettingField field={{ path: "grid_meter.port", type: "number", ...CONNECTION_RULES.port, label: t("devices.field.port"), description: portHelp.text }} lang={null} descriptionLang={portHelp.lang ?? null} value={meter.port} defaultValue={gridVariant(catalog, meterType)?.default_port ?? null} onchange={(value) => setHardwareValues({ grid_meter: setGridPort(meter, value, settings.editable?.grid_meter) })} />
    {/if}
  {/if}
{/snippet}

{#snippet fact(label, value, hint, raw)}
  <div class="fact-line"><span class="fact-name">{label}</span><span class="fact-text" lang={raw ? "en" : null}>{value}</span>{#if hint}<span class="muted small">{hint}</span>{/if}</div>
{/snippet}

{#snippet modbusCard(device, index, { key, defaults, model })}
  <DeviceCard id={`${key}-${index}`} icon="solar-panel" tone="c-pv" title={t("devices.readOnlyDevice", { n: index + 1 })} model={model()} meta={[device.name || t("settings.unnamed"), endpoint(device), t("devices.readOnly")].join(" · ")} enabled={device.enabled !== false} onenable={(value) => switchDevice(index, device, value)} connection={sourceLabel(device)} flag={hintFlag(device)} open={added === index} onremove={() => remove(index)}>
    {@render inputHints(device, index)}
    <div class="fields">
      {@render enabledField(device, index, key)}
      <SettingField field={own("name")} lang={null} value={device.name || ""} onchange={(value) => update(index, { ...device, name: value })} />
      <SettingField field={own(`${key}Host`)} lang={null} value={device.ip || ""} onchange={(value) => update(index, { ...device, ip: value })} />
      <SettingField field={{ ...own(`${key}Port`), type: "number", ...CONNECTION_RULES.port }} lang={null} value={device.port ?? ""} defaultValue={defaults.port} onchange={(value) => update(index, { ...device, port: value })} />
      <SettingField field={{ ...own(`${key}Unit`), type: "number", ...CONNECTION_RULES.modbus_unit_id }} lang={null} value={device.unit_id ?? ""} defaultValue={defaults.unit_id} onchange={(value) => update(index, { ...device, unit_id: value })} />
      <PvInputsField {device} onchange={(number, empty) => markInput(index, device, number, empty)} />
    </div>
  </DeviceCard>
{/snippet}

{#snippet marstekCard(device, index)}
  <DeviceCard id={`marstek-${index}`} icon="battery" tone="c-bat" title={t("devices.marstekDevice", { n: index + 1 })} model={t("devices.model.marstek")} meta={[device.name || t("settings.unnamed"), endpoint(device), device.control ? t("devices.batteryControlled") : t("devices.readOnly")].join(" · ")} enabled={device.enabled !== false} onenable={(value) => switchDevice(index, device, value)} connection={sourceLabel(device)} flag={hintFlag(device)} open={added === index} onremove={() => remove(index)}>
    <div class="fields">
      {@render enabledField(device, index, "marstek")}
      <SettingField field={own("name")} lang={null} value={device.name || ""} onchange={(value) => update(index, { ...device, name: value })} />
      <SettingField field={own("batteryHost")} lang={null} value={device.ip || ""} onchange={(value) => update(index, { ...device, ip: value })} />
      <SettingField field={{ ...own("marstekPort"), type: "number", ...CONNECTION_RULES.port }} lang={null} value={device.port ?? ""} defaultValue={MARSTEK_DEFAULTS.port} onchange={(value) => update(index, { ...device, port: value })} />
      <SettingField field={{ ...own("marstekPoll"), type: "number", min: 30, max: 600, step: 1 }} lang={null} value={device.poll_seconds ?? ""} defaultValue={MARSTEK_DEFAULTS.poll_seconds} onchange={(value) => update(index, { ...device, poll_seconds: value })} />
      <SettingField field={{ ...own("batteryMaxPower"), type: "number", min: 0, max: 10000, step: 1 }} lang={null} value={device.max_power ?? ""} defaultValue={MARSTEK_DEFAULTS.max_power} onchange={(value) => update(index, { ...device, max_power: value })} />
      <SettingField field={{ ...own("batteryChargePower"), type: "number", min: 0, max: 10000, step: 1 }} lang={null} value={device.rated_charge_power_w ?? ""} defaultValue={MARSTEK_DEFAULTS.rated_charge_power_w} onchange={(value) => update(index, { ...device, rated_charge_power_w: value })} />
      <SettingField field={{ ...own("batteryCapacity"), type: "number", min: 0.1, max: 100, step: 0.01 }} lang={null} value={device.battery_kwh ?? ""} defaultValue={MARSTEK_DEFAULTS.battery_kwh} onchange={(value) => update(index, { ...device, battery_kwh: value })} />
      <SettingField field={{ ...own("batteryMinSoc"), type: "number", min: 0, max: 100, step: 1 }} lang={null} value={device.min_soc ?? ""} defaultValue={MARSTEK_DEFAULTS.min_soc} onchange={(value) => update(index, { ...device, min_soc: value })} />
      <SettingField field={{ ...own("batteryMaxSoc"), type: "number", min: 0, max: 100, step: 1 }} lang={null} value={device.max_soc ?? ""} defaultValue={MARSTEK_DEFAULTS.max_soc} onchange={(value) => update(index, { ...device, max_soc: value })} />
      <SettingField field={{ ...own("marstekControl"), type: "boolean" }} lang={null} value={device.control === true} onchange={(value) => update(index, { ...device, control: value === true })} />
    </div>
  </DeviceCard>
{/snippet}

{#snippet ankerCard(device, index)}
  <DeviceCard id={`anker-${index}`} icon="battery" tone="c-bat" title={t("devices.ankerDevice", { n: index + 1 })} model={t("devices.model.anker")} meta={[device.name || t("settings.unnamed"), endpoint(device), device.control ? t("devices.batteryControlled") : t("devices.readOnly")].join(" · ")} enabled={device.enabled !== false} onenable={(value) => switchDevice(index, device, value)} connection={sourceLabel(device)} flag={hintFlag(device)} open={added === index} onremove={() => remove(index)}>
    <div class="fields">
      {@render enabledField(device, index, "anker")}
      <SettingField field={own("name")} lang={null} value={device.name || ""} onchange={(value) => update(index, { ...device, name: value })} />
      <SettingField field={own("batteryHost")} lang={null} value={device.ip || ""} onchange={(value) => update(index, { ...device, ip: value })} />
      <SettingField field={{ ...own("ankerPort"), type: "number", ...CONNECTION_RULES.port }} lang={null} value={device.port ?? ""} defaultValue={ANKER_DEFAULTS.port} onchange={(value) => update(index, { ...device, port: value })} />
      <SettingField field={{ ...own("ankerUnit"), type: "number", min: 1, max: 247, step: 1 }} lang={null} value={device.unit_id ?? ""} defaultValue={ANKER_DEFAULTS.unit_id} onchange={(value) => update(index, { ...device, unit_id: value })} />
      <SettingField field={{ ...own("ankerPoll"), type: "number", min: 5, max: 600, step: 1 }} lang={null} value={device.poll_seconds ?? ""} defaultValue={ANKER_DEFAULTS.poll_seconds} onchange={(value) => update(index, { ...device, poll_seconds: value })} />
      <SettingField field={{ ...own("batteryMaxPower"), type: "number", min: 0, max: 10000, step: 1 }} lang={null} value={device.max_power ?? ""} defaultValue={ANKER_DEFAULTS.max_power} onchange={(value) => update(index, { ...device, max_power: value })} />
      <SettingField field={{ ...own("batteryChargePower"), type: "number", min: 0, max: 10000, step: 1 }} lang={null} value={device.rated_charge_power_w ?? ""} defaultValue={ANKER_DEFAULTS.rated_charge_power_w} onchange={(value) => update(index, { ...device, rated_charge_power_w: value })} />
      <SettingField field={{ ...own("batteryCapacity"), type: "number", min: 0.1, max: 100, step: 0.01 }} lang={null} value={device.battery_kwh ?? ""} defaultValue={ANKER_DEFAULTS.battery_kwh} onchange={(value) => update(index, { ...device, battery_kwh: value })} />
      <SettingField field={{ ...own("batteryMinSoc"), type: "number", min: 0, max: 100, step: 1 }} lang={null} value={device.min_soc ?? ""} defaultValue={ANKER_DEFAULTS.min_soc} onchange={(value) => update(index, { ...device, min_soc: value })} />
      <SettingField field={{ ...own("batteryMaxSoc"), type: "number", min: 0, max: 100, step: 1 }} lang={null} value={device.max_soc ?? ""} defaultValue={ANKER_DEFAULTS.max_soc} onchange={(value) => update(index, { ...device, max_soc: value })} />
      <SettingField field={{ ...own("ankerControl"), type: "boolean" }} lang={null} value={device.control === true} onchange={(value) => update(index, { ...device, control: value === true })} />
    </div>
  </DeviceCard>
{/snippet}

{#snippet dtuCard(device, index, { key, defaults, model })}
  <DeviceCard id={`${key}-${index}`} icon="solar-panel" tone="c-pv" title={t("devices.readOnlyDevice", { n: index + 1 })} model={model()} meta={[device.name || t("settings.unnamed"), endpoint(device), device.serial ? `SN ${device.serial}` : "", t("devices.readOnly")].filter(Boolean).join(" · ")} enabled={device.enabled !== false} onenable={(value) => switchDevice(index, device, value)} connection={sourceLabel(device)} flag={hintFlag(device)} open={added === index} onremove={() => remove(index)}>
    {@render inputHints(device, index)}
    <div class="fields">
      {@render enabledField(device, index, key)}
      <SettingField field={own("name")} lang={null} value={device.name || ""} onchange={(value) => update(index, { ...device, name: value })} />
      <SettingField field={own(`${key}Host`)} lang={null} value={device.ip || ""} onchange={(value) => update(index, { ...device, ip: value })} />
      <SettingField field={own(`${key}Serial`)} lang={null} value={device.serial ?? ""} onchange={(value) => update(index, { ...device, serial: value })} />
      <SettingField field={{ ...own(`${key}Port`), type: "number", ...CONNECTION_RULES.port }} lang={null} value={device.port ?? ""} defaultValue={defaults.port} onchange={(value) => update(index, { ...device, port: value })} />
      <SettingField field={{ ...own(`${key}MaxAge`), type: "number", ...CONNECTION_RULES.opendtu_max_age_seconds }} lang={null} value={device.max_age_seconds ?? ""} defaultValue={defaults.max_age_seconds} onchange={(value) => update(index, { ...device, max_age_seconds: value })} />
      <PvInputsField {device} onchange={(number, empty) => markInput(index, device, number, empty)} />
    </div>
  </DeviceCard>
{/snippet}

{#snippet enabledField(device, index, kind)}
  {@const line = operatingLine(config.operating, "control", device?.original_name ?? "")}
  <p class="enabled-note"><span>{t(`devices.enabledHint.${kind}`)}</span>{#if line}<span class="badge operating num" title={line.hint} data-testid="operating-value">{line.text}</span>{/if}</p>
{/snippet}

<div class="editor" data-testid="devices-editor">
  <DeviceCard id="grid-meter" icon="gauge" tone="c-grid" title={t("devices.grid.title")} model={meterModel.text} modelLang={meterModel.lang} meta={meterMeta()} enabled={Boolean(meterType)} onremove={meter.present || meterType || meter.ip ? () => setHardwareValues({ grid_meter: { ...NO_GRID_METER } }) : null}>
    <div class="fields">
      <div class="setting">
        <label class="head" for="grid-type">{t("devices.grid.type")}</label>
        <select id="grid-type" class="input" value={meterType} onchange={(event) => chooseMeterType(event.currentTarget.value)} data-testid="grid-type">
          <option value="">{t("devices.grid.noneOption")}</option>
          {#each variants as variant (variant.id)}<option value={variant.id} lang={catalogText(variant.label).lang}>{catalogText(variant.label).text}</option>{/each}
        </select>
        <p class="desc">{t("devices.grid.typeHint")}</p>
      </div>
      {#if meterType === "zendure_smartmeter_d0"}
        <SettingField field={own("d0Serial")} lang={null} value={d0Serial(meter.mqtt?.topic)} onchange={(value) => setHardwareValues({ grid_meter: setD0Serial(meter, value) })} />
      {/if}
    </div>
    {#if meterIsMqtt && meter.mqtt?.broker_ref}<p class="note"><Icon name="info" />{t("devices.grid.brokerManaged", { ref: meter.mqtt.broker_ref })}</p>{/if}
    {@render levelled(meterFields, { grid: true })}
  </DeviceCard>

  {#if meterSetUp(meter)}
    <div class="row-actions"><button class="btn secondary small" type="button" onclick={() => setHardwareValues(parkGridMeter(draft))} data-testid="grid-meter-add"><Icon name="plus" size="sm" />{t("devices.grid.addAnother")}</button></div>
  {/if}
  {#each alternatives as alternative, position (alternative.source || `new-${position}`)}
    {@const words = meterWords(alternative)}
    <DeviceCard id={`grid-meter-off-${position}`} icon="gauge" tone="c-grid" title={t("devices.grid.kept")} model={words.text} modelLang={words.lang} meta={meterMeta(alternative)} enabled={false} onenable={(value) => value && setHardwareValues(activateGridMeter(draft, position))} onremove={() => setHardwareValues(removeGridAlternative(draft, position))}>
      <p class="muted small">{t("devices.grid.keptHint")}</p>
    </DeviceCard>
  {/each}
  <DeviceCard id="zendure-broker" icon="radio-tower" tone="c-soc" title={t("devices.broker.title")} model={named ? t("devices.broker.named") : broker.present ? t("devices.broker.local") : t("devices.notConfigured")} meta={broker.host ? String(broker.host) + (broker.port == null ? "" : `:${broker.port}`) : ""} enabled={named || broker.enabled !== false} status={named ? t("devices.readOnly") : ""}>
      <p class="note"><Icon name="info" />{#if named}{t("devices.broker.namedHelp")}{:else}<CatalogText text={catalog?.zendure_mqtt_broker?.help || ""} />{/if}</p>
      {#if broker.tls_stored_invalid && !named}<p class="note warn"><Icon name="triangle-alert" />{t("devices.broker.tlsInvalid")}</p>{/if}
      <div class="fields">
        <SettingField field={own("host", false)} lang={null} value={broker.host || ""} disabled={named} onchange={(value) => setHardwareValues({ zendure_mqtt: setBroker(broker, "host", value) })} />
        <SettingField field={{ ...own("port", false), type: "number", ...CONNECTION_RULES.port }} lang={null} value={broker.port ?? ""} defaultValue={mqttDefaultPort(mqttUsesTls(broker))} disabled={named} onchange={(value) => setHardwareValues({ zendure_mqtt: setBroker(broker, "port", value, settings.editable?.zendure_mqtt) })} />
        <div class="setting">
          <label class="head" for="broker-security">{t("devices.field.security")}</label>
          <select id="broker-security" class="input" value={broker.tls ? "tls" : "plain"} disabled={named} onchange={(event) => setHardwareValues({ zendure_mqtt: setBroker(broker, "security", event.currentTarget.value) })}>
            <option value="plain">{t("devices.security.plain")}</option>
            <option value="tls">TLS</option>
          </select>
        </div>
        <SettingField field={own("username", false)} lang={null} value={broker.username || ""} disabled={named} onchange={(value) => setHardwareValues({ zendure_mqtt: setBroker(broker, "username", value) })} />
        <SettingField field={{ path: "zendure_mqtt.password", label: t("devices.field.password"), description: t("devices.field.password.hint") }} lang={null} type="password" value={broker.password || ""} disabled={named || broker.clear_password === true} placeholder={broker.has_password ? t("devices.passwordKeep") : t("devices.passwordOptional")} onchange={(value) => setHardwareValues({ zendure_mqtt: setBroker(broker, "password", value) })} />
        {#if broker.has_password}
          <SettingField field={{ path: "zendure_mqtt.clear_password", type: "boolean", label: t("devices.field.clearPassword"), description: t("devices.field.clearPassword.hint") }} lang={null} value={broker.clear_password === true} disabled={named} onchange={(value) => setHardwareValues({ zendure_mqtt: setBroker(broker, "clear", value) })} />
        {/if}
      </div>
    </DeviceCard>

  {#each devices as device, index (keys[index] ?? `extra-${index}`)}
    {@const kind = deviceKind(device)}
    {#if kind === "local_api"}
      <DeviceCard id={`inverter-${index}`} note={keptFor(index) || (device[KEEP_PREVIOUS] ? t("devices.keepsPrevious") : "")} icon="zap" tone="c-inv" title={t("devices.inverter", { n: index + 1 })} model={t("devices.model.local")} meta={localSummary(device)} enabled={device.enabled !== false} onenable={(value) => switchDevice(index, device, value)} connection={sourceLabel(device)} flag={hintFlag(device)} open={added === index || focus?.device === index} onremove={() => remove(index)}>
        {@render inputHints(device, index)}
        <div class="fields">{@render enabledField(device, index, "local")}</div>
        {@render levelled(fields.identity, { device, index })}
        {@render levelled(fields.common, { device, index })}
      </DeviceCard>
    {:else if kind === "zendure_mqtt"}
      {@const control = mqttControl(device, catalog)}
      {@const model = hardwareModel(catalog, device.hardware_model)}
      {@const modelWords = model?.label ? catalogText(model.label) : { text: t("devices.mqtt.unknownModel") }}
      <DeviceCard id={`mqtt-${index}`} note={keptFor(index) || (device[KEEP_PREVIOUS] ? t("devices.keepsPrevious") : "")} icon="zap" tone="c-inv" title={t("devices.inverter", { n: index + 1 })} model={modelWords.text + (device.alternative_layout ? ` · ${t("devices.mqtt.alternativeLayout")}` : "")} modelLang={modelWords.lang} meta={mqttSummary(device)} enabled={device.enabled !== false} onenable={(value) => switchDevice(index, device, value)} connection={sourceLabel(device)} flag={hintFlag(device)} open={added === index || focus?.device === index} onremove={() => remove(index)}>
        {@render inputHints(device, index)}
        <div class="fields">
          <SettingField field={own("name")} lang={null} value={device.name || ""} onchange={(value) => update(index, { ...device, name: value })} />
          <SettingField field={own("serial")} lang={null} value={device.serial_number || ""} onchange={(value) => update(index, { ...device, serial_number: value })} />
          <SettingField field={own("deviceId")} lang={null} value={device.mqtt?.device_id || ""} onchange={(value) => update(index, setMqttValue(device, "device_id", value, catalog))} />
          <div class="setting">
            <label class="head" for={`generation-${index}`}>{t("devices.field.generation")}</label>
            <select id={`generation-${index}`} class="input" value={device.hardware_generation || ""} onchange={(event) => update(index, setMqttValue(device, "hardware_generation", event.currentTarget.value, catalog))}>
              {#if !device.hardware_generation}<option value="">—</option>{/if}
              {#each generations(catalog) as generation (generation.id)}<option value={generation.id} lang={catalogText(generation.label).lang}>{catalogText(generation.label).text}</option>{/each}
            </select>
            <p class="desc">{t("devices.field.generation.hint")}</p>
          </div>
          <div class="setting">
            <label class="head" for={`model-${index}`}>{t("devices.field.model")}</label>
            <select id={`model-${index}`} class="input" value={device.hardware_model || ""} onchange={(event) => update(index, setMqttValue(device, "hardware_model", event.currentTarget.value, catalog))}>
              {#each modelsForGeneration(catalog, device.hardware_generation) as option (option.id)}<option value={option.id} lang={catalogText(option.label).lang}>{catalogText(option.label).text}</option>{/each}
            </select>
            <p class="desc">{t("devices.field.model.hint")}</p>
          </div>
          {#if control.showProductKey}
            <SettingField field={own("productKey")} lang={null} value={device.product_key || ""} onchange={(value) => update(index, setMqttValue(device, "product_key", value, catalog))} />
          {/if}
          {@render enabledField(device, index, "mqtt")}
        </div>
        <div class="facts-list">
          {@render fact(t("devices.mqtt.protocol"), model?.power_write_profile || t("devices.mqtt.noProtocol"), "", Boolean(model?.power_write_profile))}
          {@render fact(t("devices.mqtt.maturity"), model?.validation_maturity ? say(maturityWords(model.validation_maturity)) : t("devices.mqtt.unknown"), "", Boolean(model?.validation_maturity) && !VALIDATION_MATURITIES.includes(model.validation_maturity))}
          {@render fact(t("devices.mqtt.operations"), operationWords(model?.supported_operations).map(say).join(", ") || t("devices.mqtt.none"), "", operationWords(model?.supported_operations).some((words) => words.lang))}
          {@render fact(t("devices.mqtt.readiness"), t(`devices.mqtt.state.${control.state}`), "", false)}
          {@render fact(t("devices.mqtt.control"), control.shouldControl ? t("devices.mqtt.available") : t("devices.mqtt.unavailable", { reason: t(reasonKey(control.blockReason)) }), t("devices.mqtt.controlHint"), false)}
        </div>
        <p class="note"><Icon name="info" />{t(`devices.mqtt.note.${control.state === "routeMissing" ? "routeMissing" : control.shouldControl ? "controlled" : control.supported ? "completeRoute" : "telemetryOnly"}`)}</p>
        {@render levelled(fields.common, { device, index })}
      </DeviceCard>
    {:else if kind === "external_mqtt"}
      {@const mqtt = device.mqtt || device.entry?.mqtt || {}}
      {@const state = externalState(device)}
      {@const consumer = mqtt.topic_family === CONSUMER_FAMILY}
      <DeviceCard id={`external-${index}`} icon={consumer ? "plug-zap" : "zap"} tone={consumer ? "c-out" : "c-inv"} title={t(consumer ? "devices.consumer" : "devices.inverter", { n: index + 1 })} model={`${device.catalog_label || device.display_name || t("devices.external.label")} · ${t(`devices.external.model.${device.catalog_retired ? (device.proposal_id ? "readOnApply" : "notRead") : "read"}`)}`} meta={[device.name || t("settings.unnamed"), mqtt.device_id ? `ID ${mqtt.device_id}` : t("devices.idMissing"), t("devices.external.broker", { ref: mqtt.broker_ref || "default" }), t(`devices.external.state.${state}`)].join(" · ")} enabled={device.enabled !== false} onenable={(value) => switchDevice(index, device, value)} flag={consumer ? "" : hintFlag(device)} onremove={() => remove(index)}>
        {#if !consumer}{@render inputHints(device, index)}{/if}
        <p class="note"><Icon name="info" />{t(`devices.external.note.${device.catalog_retired ? (device.proposal_id ? "moving" : "retired") : device.entry ? "installed" : "added"}`)}</p>
        <div class="fields">
          <SettingField field={own("name")} lang={null} value={device.name || ""} onchange={(value) => update(index, { ...device, name: value })} />
          {@render enabledField(device, index, "external")}
          {#if !consumer}<PvInputsField {device} onchange={(number, empty) => markInput(index, device, number, empty)} />{/if}
        </div>
        <div class="facts-list">
          {@render fact(t("devices.external.profile"), String(mqtt.broker_ref || "default"), t("devices.external.profileHint"), true)}
          {@render fact(t("devices.external.deviceId"), String(mqtt.device_id || "") || t("devices.external.missing"), t("devices.external.deviceIdHint"), Boolean(mqtt.device_id))}
        </div>
      </DeviceCard>
    {:else if kind === "opendtu_http" || kind === "ahoydtu_http"}
      {@render dtuCard(device, index, DTU_CARDS[kind])}
    {:else if kind === "huawei_sun2000_modbus" || kind === "sungrow_modbus" || kind === "victron_gx_modbus"}
      {@render modbusCard(device, index, MODBUS_CARDS[kind])}
    {:else if kind === "marstek_venus"}
      {@render marstekCard(device, index)}
    {:else if kind === "anker_solix"}
      {@render ankerCard(device, index)}
    {:else if kind === "apsystems_ez1"}
      <DeviceCard id={`ez1-${index}`} icon="solar-panel" tone="c-pv" title={t("devices.readOnlyDevice", { n: index + 1 })} model={t("devices.model.ez1")} meta={[device.name || t("settings.unnamed"), endpoint(device), t("devices.readOnly")].join(" · ")} enabled={device.enabled !== false} onenable={(value) => switchDevice(index, device, value)} connection={sourceLabel(device)} flag={hintFlag(device)} open={added === index} onremove={() => remove(index)}>
        {@render inputHints(device, index)}
        <div class="fields">
          {@render enabledField(device, index, "ez1")}
          <SettingField field={own("name")} lang={null} value={device.name || ""} onchange={(value) => update(index, { ...device, name: value })} />
          <SettingField field={own("ez1Host")} lang={null} value={device.ip || ""} onchange={(value) => update(index, { ...device, ip: value })} />
          <SettingField field={{ ...own("ez1Port"), type: "number", ...CONNECTION_RULES.port }} lang={null} value={device.port ?? ""} defaultValue={EZ1_DEFAULTS.port} onchange={(value) => update(index, { ...device, port: value })} />
          <PvInputsField {device} onchange={(number, empty) => markInput(index, device, number, empty)} />
        </div>
      </DeviceCard>
    {:else if kind === "e3dc_modbus"}
      <DeviceCard id={`e3dc-${index}`} icon="battery" tone="c-bat" title={t("devices.readOnlyDevice", { n: index + 1 })} model={t("devices.model.e3dc")} meta={[device.name || t("settings.unnamed"), endpoint(device), t("devices.readOnly")].join(" · ")} enabled={device.enabled !== false} onenable={(value) => switchDevice(index, device, value)} connection={sourceLabel(device)} flag={hintFlag(device)} open={added === index} onremove={() => remove(index)}>
        {@render inputHints(device, index)}
        <div class="fields">
          {@render enabledField(device, index, "e3dc")}
          <SettingField field={own("e3dcName")} lang={null} value={device.name || ""} onchange={(value) => update(index, { ...device, name: value })} />
          <SettingField field={own("e3dcHost")} lang={null} value={device.ip || ""} onchange={(value) => update(index, { ...device, ip: value })} />
          <SettingField field={{ ...own("e3dcPort"), type: "number", ...CONNECTION_RULES.port }} lang={null} value={device.port ?? ""} defaultValue={E3DC_DEFAULTS.port} onchange={(value) => update(index, { ...device, port: value })} />
          <SettingField field={{ ...own("e3dcUnit"), type: "number", ...CONNECTION_RULES.modbus_unit_id }} lang={null} value={device.unit_id ?? ""} defaultValue={E3DC_DEFAULTS.unit_id} onchange={(value) => update(index, { ...device, unit_id: value })} />
          <PvInputsField {device} onchange={(number, empty) => markInput(index, device, number, empty)} />
        </div>
      </DeviceCard>
    {:else if kind === "sunspec_modbus"}
      <DeviceCard id={`sunspec-${index}`} icon="solar-panel" tone="c-pv" title={t("devices.readOnlyDevice", { n: index + 1 })} model={t("devices.model.sunspec")} meta={[device.name || t("settings.unnamed"), endpoint(device), t("devices.readOnly")].join(" · ")} enabled={device.enabled !== false} onenable={(value) => switchDevice(index, device, value)} connection={sourceLabel(device)} flag={hintFlag(device)} open={added === index} onremove={() => remove(index)}>
        {@render inputHints(device, index)}
        <div class="fields">
          {@render enabledField(device, index, "sunspec")}
          <SettingField field={own("name")} lang={null} value={device.name || ""} onchange={(value) => update(index, { ...device, name: value })} />
          <SettingField field={own("sunspecHost")} lang={null} value={device.ip || ""} onchange={(value) => update(index, { ...device, ip: value })} />
          <SettingField field={{ ...own("sunspecPort"), type: "number", ...CONNECTION_RULES.port }} lang={null} value={device.port ?? ""} defaultValue={SUNSPEC_DEFAULTS.port} onchange={(value) => update(index, { ...device, port: value })} />
          <SettingField field={{ ...own("sunspecUnit"), type: "number", ...CONNECTION_RULES.modbus_unit_id }} lang={null} value={device.unit_id ?? ""} defaultValue={SUNSPEC_DEFAULTS.unit_id} onchange={(value) => update(index, { ...device, unit_id: value })} />
          <PvInputsField {device} onchange={(number, empty) => markInput(index, device, number, empty)} />
        </div>
      </DeviceCard>
    {/if}
  {/each}

  <div class="row-wrap add">
    <button class="btn secondary small" type="button" onclick={() => add(newLocalInverter(devices, catalog))} data-testid="add-inverter"><Icon name="package-plus" size="sm" />{t("devices.add.local")}</button>
    <button class="btn secondary small" type="button" onclick={openMqttForm} disabled={Boolean(mqttForm)} data-testid="add-mqtt-inverter"><Icon name="radio-tower" size="sm" />{t("devices.add.mqtt")}</button>
    <button class="btn secondary small" type="button" onclick={() => add(newE3dc(devices))} data-testid="add-e3dc"><Icon name="eye" size="sm" />{t("devices.add.e3dc")}</button>
    <button class="btn secondary small" type="button" onclick={() => add(newOpenDtu(devices))} data-testid="add-opendtu"><Icon name="eye" size="sm" />{t("devices.add.opendtu")}</button>
    <button class="btn secondary small" type="button" onclick={() => add(newAhoyDtu(devices))} data-testid="add-ahoydtu"><Icon name="eye" size="sm" />{t("devices.add.ahoydtu")}</button>
    <button class="btn secondary small" type="button" onclick={() => add(newSunSpec(devices))} data-testid="add-sunspec"><Icon name="eye" size="sm" />{t("devices.add.sunspec")}</button>
    <button class="btn secondary small" type="button" onclick={() => add(newEz1(devices))} data-testid="add-ez1"><Icon name="eye" size="sm" />{t("devices.add.ez1")}</button>
    <button class="btn secondary small" type="button" onclick={() => add(newModbusInverter(devices, "huawei_sun2000_modbus"))} data-testid="add-huawei"><Icon name="eye" size="sm" />{t("devices.add.huawei")}</button>
    <button class="btn secondary small" type="button" onclick={() => add(newModbusInverter(devices, "sungrow_modbus"))} data-testid="add-sungrow"><Icon name="eye" size="sm" />{t("devices.add.sungrow")}</button>
    <button class="btn secondary small" type="button" onclick={() => add(newModbusInverter(devices, "victron_gx_modbus"))} data-testid="add-victron"><Icon name="eye" size="sm" />{t("devices.add.victron")}</button>
    <button class="btn secondary small" type="button" onclick={() => add(newMarstek(devices))} data-testid="add-marstek"><Icon name="battery" size="sm" />{t("devices.add.marstek")}</button>
    <button class="btn secondary small" type="button" onclick={() => add(newAnker(devices))} data-testid="add-anker"><Icon name="battery" size="sm" />{t("devices.add.anker")}</button>
  </div>
</div>

{#if mqttForm}
  <form class="inner mqtt-form" onsubmit={addMqtt} data-testid="mqtt-form">
    <p class="muted small">{t("devices.mqttForm.lead")}</p>
    <div class="fields">
      <SettingField field={{ path: "broker.name", label: t("devices.mqttForm.name"), description: t("devices.mqttForm.nameHint") }} lang={null} value={mqttForm.name} onchange={(value) => (mqttForm.name = value)} />
      <SettingField field={own("host", false)} lang={null} value={mqttForm.host} onchange={(value) => (mqttForm.host = value)} />
      <SettingField field={{ ...own("port", false), type: "number", ...CONNECTION_RULES.port }} lang={null} value={mqttForm.port} defaultValue={mqttDefaultPort(mqttForm.security === "tls")} onchange={(value) => (mqttForm.port = value)} />
      <div class="setting">
        <label class="head" for="mqtt-form-security">{t("devices.field.security")}</label>
        <select id="mqtt-form-security" class="input" value={mqttForm.security} onchange={(event) => (mqttForm.security = event.currentTarget.value)}>
          <option value="plain">{t("devices.security.plain")}</option>
          <option value="tls">TLS</option>
        </select>
      </div>
      <SettingField field={own("username", false)} lang={null} value={mqttForm.username} onchange={(value) => (mqttForm.username = value)} />
      <SettingField field={{ path: "broker.password", label: t("devices.field.password") }} lang={null} type="password" value={mqttForm.password} onchange={(value) => (mqttForm.password = value)} />
    </div>
    {#if mqttError}<p class="form-error">{t(`devices.mqttForm.error.${mqttError}`)}</p>{/if}
    <div class="row-wrap add">
      <button class="btn small" type="submit" disabled={mqttBusy || Boolean(sources.busy)} data-testid="mqtt-form-add"><Icon name="package-plus" size="sm" />{t("devices.mqttForm.add")}</button>
      <button class="btn secondary small" type="button" onclick={() => (mqttForm = null)}>{t("auth.cancel")}</button>
    </div>
  </form>
{/if}

<style>
  .mqtt-form { display: flex; flex-direction: column; gap: var(--s3); margin-top: var(--s3); }
  .editor { display: flex; flex-direction: column; gap: var(--s3); }
  .fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--s4) var(--s5); }
  .setting { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
  .head { font-size: 13.5px; font-weight: 560; }
  .desc { margin: 0; color: var(--m-muted); font-size: 12.5px; }
  .enabled-note { display: flex; flex-wrap: wrap; align-items: baseline; gap: var(--s2); margin: 0; color: var(--m-muted); font-size: 12.5px; grid-column: 1 / -1; }
  .level summary { cursor: pointer; font-size: 13px; font-weight: 600; margin-bottom: var(--s3); }
  .facts-list { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--s3) var(--s5); }
  .fact-line { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
  .fact-name { font-size: 12.5px; color: var(--m-muted); }
  .fact-text { font-weight: 560; overflow-wrap: anywhere; }
  .small { font-size: 12px; }
  .add { gap: var(--s2); }
  @container content (max-width: 720px) { .fields, .facts-list { grid-template-columns: minmax(0, 1fr); } }
</style>

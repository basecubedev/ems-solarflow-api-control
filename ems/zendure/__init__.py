# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Zendure: what the EMS knows and does only for a Zendure device.

The control loop regulates every device it controls through the contract of
:mod:`ems.device_contract`; this package holds the rest, which is Zendure
firmware: how a signed power target becomes ``smartMode``/``acMode``/
``outputLimit``/``inputLimit`` (``power_command``), the AC role
(``runtime_intents``), the firmware bypass (``surplus_export``), light, fan,
buzzer and battery heating (``device_settings``). Its MQTT transport is
:mod:`ems.zendure_mqtt`.
"""

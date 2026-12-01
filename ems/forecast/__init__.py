# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""PV, load and battery forecast: learned from the installation's own history in InfluxDB.

Display and publishing only. Nothing here feeds the control loop, writes to a
device or decides a write; the controller does not import this package.
"""

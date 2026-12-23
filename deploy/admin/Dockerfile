# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
# EMS SolarFlow Admin device-discovery container. Stdlib http.server,
# requests, and zeroconf: no Node, no build toolchain, no database.
# Copies just the files needed for discovery so the image stays small enough for
# a Raspberry Pi. mDNS needs host networking to see LAN devices.
#
# Docker-out-of-Docker: the Admin container controls the *host* Docker engine
# through the mounted /var/run/docker.sock (see docker-compose.deployment.yml).
# It ships only the Docker CLI and the Compose plugin — never a daemon: no
# dockerd, no Docker-in-Docker, no privileged mode. In discovery-only preview
# mode the socket is simply not mounted and the CLI reports it as unavailable.
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV EMS_ADMIN_DATA_DIR=/data

# BuildKit provides TARGETARCH; pin the client versions for reproducible builds.
ARG TARGETARCH
ARG DOCKER_CLI_VERSION=27.5.1
ARG DOCKER_COMPOSE_VERSION=2.32.4

WORKDIR /app

# Docker client (CLI + Compose plugin) as static binaries — no daemon package.
# Both downloads retry: one 5xx from a release host otherwise fails the build.
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl; \
    case "${TARGETARCH:-amd64}" in \
      amd64) dockerArch=x86_64; composeArch=x86_64 ;; \
      arm64) dockerArch=aarch64; composeArch=aarch64 ;; \
      arm) dockerArch=armhf; composeArch=armv7 ;; \
      *) echo "unsupported TARGETARCH: ${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    curl -fsSL --retry 5 --retry-all-errors \
      "https://download.docker.com/linux/static/stable/${dockerArch}/docker-${DOCKER_CLI_VERSION}.tgz" -o /tmp/docker.tgz; \
    tar -xzf /tmp/docker.tgz -C /tmp docker/docker; \
    install -m 0755 /tmp/docker/docker /usr/local/bin/docker; \
    mkdir -p /usr/local/lib/docker/cli-plugins; \
    curl -fsSL --retry 5 --retry-all-errors \
      "https://github.com/docker/compose/releases/download/v${DOCKER_COMPOSE_VERSION}/docker-compose-linux-${composeArch}" \
      -o /usr/local/lib/docker/cli-plugins/docker-compose; \
    chmod 0755 /usr/local/lib/docker/cli-plugins/docker-compose; \
    apt-get purge -y curl; apt-get autoremove -y; \
    rm -rf /tmp/docker.tgz /tmp/docker /var/lib/apt/lists/*; \
    docker --version; docker compose version
COPY third_party/docker-cli/ /usr/share/doc/docker-cli/
COPY third_party/docker-compose/ /usr/share/doc/docker-compose/
COPY scripts/binary_notices.py /tmp/binary_notices.py
RUN python3 /tmp/binary_notices.py check --component docker-cli \
      --binary /usr/local/bin/docker --notices /usr/share/doc/docker-cli/THIRD_PARTY_NOTICES \
    && python3 /tmp/binary_notices.py check --component docker-compose \
      --binary /usr/local/lib/docker/cli-plugins/docker-compose \
      --notices /usr/share/doc/docker-compose/THIRD_PARTY_NOTICES \
    && rm /tmp/binary_notices.py

COPY deploy/admin/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir --no-compile -r requirements.txt \
    && addgroup --system admin \
    && adduser --system --ingroup admin --home /app --no-create-home admin \
    && mkdir -p /data/releases /data/state \
    && chown -R admin:admin /data

COPY admin/ ./admin/
COPY mqtt_mapping/ ./mqtt_mapping/
COPY dashboard/__init__.py ./dashboard/__init__.py
COPY dashboard/static_files.py ./dashboard/static_files.py
# The console serves the dashboard's pages too: it forwards the EMS's API paths
# (api_paths, forwarding) and serves the chart library the dashboard pages load
# from the root.
COPY dashboard/api_paths.py ./dashboard/api_paths.py
COPY dashboard/forwarding.py ./dashboard/forwarding.py
COPY dashboard/static/uPlot.iife.min.js dashboard/static/uPlot.min.css dashboard/static/uPlot.LICENSE ./dashboard/static/
# Admin install-context detection reuses the central EMS path resolver, the
# setup config UI reads the central config catalog, and the guided upgrade reuses
# the EMS config upgrade/render helpers. The Admin backup/restore workflow drives
# the EMS backup core directly against the mounted standard layout (it never
# invents a new archive format), so the EMS backup module and its import chain are
# copied too. Still not the whole EMS core (no controller/target-control/MQTT).
COPY ems/__init__.py ./ems/__init__.py
COPY ems/paths.py ./ems/paths.py
COPY ems/storage.py ./ems/storage.py
COPY ems/config_catalog.py ./ems/config_catalog.py
# The winter policy registry the catalog offers its policy options from.
COPY ems/winter_policies.py ./ems/winter_policies.py
COPY ems/config.py ./ems/config.py
COPY ems/diagnostics_section.py ./ems/diagnostics_section.py
COPY ems/retired_defaults.py ./ems/retired_defaults.py
COPY ems/read_only_devices.py ./ems/read_only_devices.py
COPY ems/http_inverter.py ./ems/http_inverter.py
COPY ems/opendtu_http.py ./ems/opendtu_http.py
COPY ems/ahoydtu_http.py ./ems/ahoydtu_http.py
COPY ems/apsystems_ez1.py ./ems/apsystems_ez1.py
COPY ems/sunspec_inverter.py ./ems/sunspec_inverter.py
COPY ems/modbus_inverters.py ./ems/modbus_inverters.py
# Which PV inputs a device entry marks empty, read by the config checks.
COPY ems/pv_inputs.py ./ems/pv_inputs.py
COPY ems/e3dc_modbus.py ./ems/e3dc_modbus.py
COPY ems/sunspec.py ./ems/sunspec.py
COPY ems/modbus_meters.py ./ems/modbus_meters.py
COPY ems/homewizard.py ./ems/homewizard.py
COPY ems/template_addresses.py ./ems/template_addresses.py
# The canonical config mutation semantics both Admin workflows apply changes
# through; Core-owned and client-free.
COPY ems/config_mutation.py ./ems/config_mutation.py
# The one check of an operator's value every writer and form runs.
COPY ems/value_rules.py ./ems/value_rules.py
COPY ems/time_zone.py ./ems/time_zone.py
# Shared Admin/Core identity and browser/support redaction contracts. Admin
# derives opaque scoped device tokens and sanitizes diagnostics through these
# modules; they contain no network client or broker connection code.
COPY ems/device_identity.py ./ems/device_identity.py
COPY ems/external_status.py ./ems/external_status.py
COPY ems/backup.py ./ems/backup.py
COPY ems/backup_crypto.py ./ems/backup_crypto.py
COPY ems/backup_staging.py ./ems/backup_staging.py
COPY ems/influx_setup.py ./ems/influx_setup.py
# The bundled InfluxDB pin and version order the Admin reads.
COPY ems/influx_image.py ./ems/influx_image.py
COPY ems/build_info.py ./ems/build_info.py
COPY ems/diagnostics.py ./ems/diagnostics.py
# Where the support bundle finds the frost trace's older file; it imports no controller.
COPY ems/frost_recorder.py ./ems/frost_recorder.py
# The schema of the live control snapshot diagnose reads; it imports no controller.
COPY ems/control_status.py ./ems/control_status.py
# The full-charge assist's phase diagnose names; the store imports no controller.
COPY ems/state_store.py ./ems/state_store.py
COPY ems/device_fingerprints.py ./ems/device_fingerprints.py
COPY ems/health.py ./ems/health.py
COPY ems/grid_reading.py ./ems/grid_reading.py
COPY ems/clients.py ./ems/clients.py
# The network scan opens a found Tibber Pulse bridge through the EMS's bridge reader.
COPY ems/sml.py ./ems/sml.py
COPY ems/tibber_pulse.py ./ems/tibber_pulse.py
COPY ems/models.py ./ems/models.py
COPY ems/device_contract.py ./ems/device_contract.py
COPY ems/marstek.py ./ems/marstek.py
COPY ems/paced_battery.py ./ems/paced_battery.py
COPY ems/anker.py ./ems/anker.py
COPY ems/zendure/__init__.py ./ems/zendure/__init__.py
COPY ems/zendure/capabilities.py ./ems/zendure/capabilities.py
COPY ems/zendure/device_settings.py ./ems/zendure/device_settings.py
COPY ems/logging_utils.py ./ems/logging_utils.py
# Config->runtime convergence: admin.runtime_convergence reconciles the
# whitelisted maintenance keys into runtime-state via the EMS runtime-state
# reader/writer, so it must ship in the Admin image.
COPY ems/file_io.py ./ems/file_io.py
COPY ems/runtime_state.py ./ems/runtime_state.py
COPY ems/runtime_devices.py ./ems/runtime_devices.py
COPY ems/history/__init__.py ./ems/history/__init__.py
COPY ems/history/provider.py ./ems/history/provider.py
COPY ems/history/schema.py ./ems/history/schema.py
COPY ems/history/confirmed_retention.py ./ems/history/confirmed_retention.py
COPY ems/forecast/__init__.py ./ems/forecast/__init__.py
COPY ems/forecast/weather.py ./ems/forecast/weather.py
# Offline Zendure MQTT setup proposals + config-derived runtime status: Admin
# turns discovery telemetry into preview-only config fragments and builds the
# Maintenance telemetry status view with the EMS code instead of duplicating
# its rules. Only the parsing/status subset is shipped — service/runtime import
# the paho-backed client lazily (factory/start only), so no paho-mqtt or
# network client module is pulled into the Admin image and nothing here can
# open a broker connection.
COPY ems/zendure_mqtt/__init__.py ./ems/zendure_mqtt/__init__.py
COPY ems/zendure_mqtt/topics.py ./ems/zendure_mqtt/topics.py
COPY ems/zendure_mqtt/external_catalog.py ./ems/zendure_mqtt/external_catalog.py
COPY ems/zendure_mqtt/payload_values.py ./ems/zendure_mqtt/payload_values.py
COPY ems/zendure_mqtt/builtin_broker.py ./ems/zendure_mqtt/builtin_broker.py
COPY ems/zendure_mqtt/payloads.py ./ems/zendure_mqtt/payloads.py
COPY ems/zendure_mqtt/snapshot.py ./ems/zendure_mqtt/snapshot.py
COPY ems/zendure_mqtt/write_protocols.py ./ems/zendure_mqtt/write_protocols.py
COPY ems/zendure_mqtt/capability.py ./ems/zendure_mqtt/capability.py
COPY ems/zendure_mqtt/config_mapping.py ./ems/zendure_mqtt/config_mapping.py
COPY ems/zendure_mqtt/config_entries.py ./ems/zendure_mqtt/config_entries.py
# EMS-owned config migration. Admin's migration review/apply and the Guided
# Upgrade preflight orchestrate this module; they never reimplement it.
COPY ems/zendure_mqtt/migration.py ./ems/zendure_mqtt/migration.py
COPY ems/zendure_mqtt/config.py ./ems/zendure_mqtt/config.py
COPY ems/zendure_mqtt/service.py ./ems/zendure_mqtt/service.py
COPY ems/zendure_mqtt/runtime.py ./ems/zendure_mqtt/runtime.py
# Model-aware power-control registry + capability authority. Admin's config
# mapping/validation resolves hardware profiles and write capability from here.
# The registry reads the transport-neutral power direction vocabulary, so that
# leaf module travels with it.
COPY ems/power_direction.py ./ems/power_direction.py
COPY ems/mqtt_control/__init__.py ./ems/mqtt_control/__init__.py
COPY ems/mqtt_control/dispatch.py ./ems/mqtt_control/dispatch.py
COPY ems/mqtt_control/topic_families.py ./ems/mqtt_control/topic_families.py
COPY ems/mqtt_control/zendure_profiles.py ./ems/mqtt_control/zendure_profiles.py
COPY ems/mqtt_control/power_capability.py ./ems/mqtt_control/power_capability.py
COPY ems/mqtt_credentials.py ./ems/mqtt_credentials.py
COPY dashboard/auth.py ./dashboard/auth.py
# Config->runtime convergence: Admin Maintenance apply mirrors whitelisted keys
# into runtime-state through the EMS's one runtime command path (the whitelist
# the Dashboard and emsctl use), reached from admin.config_runtime_overlap during
# startup, so the image must ship it or `python -m admin` fails to import.
COPY ems/runtime_commands.py ./ems/runtime_commands.py
COPY ems/schedule_actions.py ./ems/schedule_actions.py
COPY ems/schedule_recurrence.py ./ems/schedule_recurrence.py
COPY ems/schedule_model.py ./ems/schedule_model.py
COPY ems/schedule_store.py ./ems/schedule_store.py
# Shared HTTPS helper: the optional Admin HTTPS listener reuses the Dashboard's
# certificate generation and SSLContext code instead of duplicating it.
COPY dashboard/https.py ./dashboard/https.py
# Maintenance asks before a change joins or parts a consumer's recorded values
# (admin.consumer_history); it reads them, never writes, through the store
# that owns them; a store it opens reads its switch with ems.config, copied above.
COPY dashboard/sqlite_store.py ./dashboard/sqlite_store.py
COPY LICENSE THIRD_PARTY_LICENSES.md ./

# --- Paired system-build identity + embedded Setup resources -------------
# CI passes the SAME values as build args to the Admin AND EMS image builds, so
# the two images form one verifiable system build (matching revision/build_id/
# channel/release_tag). The embedded bundle lets Fresh/Automated Setup and Guided
# Upgrade run with no GitHub access once Admin has aligned to the selected build.
# Direct source builds have a deterministic, internally-consistent fallback.
# The developer launcher replaces these with the repository's real Git identity.
ARG EMS_REVISION=0000000000000000000000000000000000000000
ARG EMS_BUILD_ID=local-0000000
ARG EMS_BUILD_SERIAL=0
ARG EMS_CHANNEL=development
ARG EMS_RELEASE_TAG=local
ARG EMS_SYSTEM_TAG=local
ARG ADMIN_IMAGE_REPO=ghcr.io/basecubedev/ems-solarflow-admin
ARG EMS_IMAGE_REPO=ghcr.io/basecubedev/ems-solarflow-api-control

# Stage the Setup resources at their bundle paths, then generate the
# hash-verified bundle + descriptors from the same build args as the labels.
COPY config/config.template.json /tmp/release-src/config.template.json
COPY docker-compose.example.yml /tmp/release-src/docker-compose.example.yml
COPY install-docker.sh /tmp/release-src/install-docker.sh
COPY install-docker.ps1 /tmp/release-src/install-docker.ps1
COPY deploy/docker/ /tmp/release-src/deploy/docker/
COPY scripts/generate_release_resources.py ./scripts/generate_release_resources.py
RUN python scripts/generate_release_resources.py \
      --source-root /tmp/release-src \
      --output-dir /app/release-resources \
      --system-tag "${EMS_SYSTEM_TAG}" \
      --channel "${EMS_CHANNEL}" \
      --revision "${EMS_REVISION}" \
      --build-id "${EMS_BUILD_ID}" \
      --release-tag "${EMS_RELEASE_TAG}" \
      --admin-image "${ADMIN_IMAGE_REPO}:${EMS_SYSTEM_TAG}" \
      --ems-image "${EMS_IMAGE_REPO}:${EMS_SYSTEM_TAG}" \
    && rm -rf /tmp/release-src \
    && chown -R admin:admin /app/release-resources
RUN python -c 'import json, os; json.dump({"version": os.environ["EMS_RELEASE_TAG"], "revision": os.environ["EMS_REVISION"], "build_id": os.environ["EMS_BUILD_ID"], "build_serial": os.environ["EMS_BUILD_SERIAL"], "channel": os.environ["EMS_CHANNEL"]}, open("/app/admin/static/modern/build.json", "w"))'

# OCI + EMS build-identity labels; identical stamping is applied to the EMS
# image so a paired system build validates by identity, not tag name.
LABEL org.opencontainers.image.version="${EMS_SYSTEM_TAG}" \
      org.opencontainers.image.revision="${EMS_REVISION}" \
      de.basecubedev.ems.build_id="${EMS_BUILD_ID}" \
      de.basecubedev.ems.channel="${EMS_CHANNEL}" \
      de.basecubedev.ems.release_tag="${EMS_RELEASE_TAG}"

USER admin

# 8090 HTTP always; 8091 optional HTTPS (started only when EMS_ADMIN_HTTPS_ENABLED).
EXPOSE 8090 8091

HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=6 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8090/api/admin/auth/status', timeout=2).read()"

# Bind inside the container; Compose limits the bridge preview to host loopback.
CMD ["python", "-B", "-m", "admin", "--host", "0.0.0.0", "--port", "8090"]

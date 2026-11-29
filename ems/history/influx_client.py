# SPDX-FileCopyrightText: 2026 basecubedev
# SPDX-License-Identifier: AGPL-3.0-or-later
"""InfluxDB 2.x HTTP client for the history/analytics backend.

Builds on the dependency-light ``InfluxHTTPClient`` already used by the
developer telemetry scripts (``scripts/influx_utils.py``) and adds the
operations the config-driven schema reconciler needs but the script client
lacks: updating retention on an existing bucket, and full task lifecycle
(list / create / update / delete).

Import-side-effect-free.
"""

import json
from datetime import datetime, timezone

from scripts.influx_utils import (  # noqa: F401  (re-exported for convenience)
    InfluxHTTPClient,
    build_line_protocol,
    coerce_value,
    parse_influx_csv,
    wait_for_influx_ready,
)


DAY_SECONDS = 86400


def shard_group_seconds(retention_seconds):
    """The shard-group duration InfluxDB itself gives a bucket with this retention.

    InfluxDB refuses a retention shorter than the bucket's shard groups, and a
    bucket made to keep its data forever has week-long ones; asking for the
    duration InfluxDB would pick for the new retention lets it shorten.
    """

    if retention_seconds >= 180 * DAY_SECONDS:
        return 7 * DAY_SECONDS
    if retention_seconds >= 2 * DAY_SECONDS:
        return DAY_SECONDS
    return 3600


def epoch_seconds(stamp):
    """An RFC 3339 time as InfluxDB writes it, to whole epoch seconds.

    InfluxDB gives nanoseconds, more digits than ``datetime`` reads, so the
    fraction is left off.
    """

    text = str(stamp).strip()
    whole = text.split(".", 1)[0].rstrip("Z")
    return int(datetime.fromisoformat(whole).replace(tzinfo=timezone.utc).timestamp())


class HistoryInfluxClient(InfluxHTTPClient):
    """InfluxHTTPClient extended with retention-update and task management."""

    def _json_headers(self, accept="application/json"):
        return {
            "Authorization": f"Token {self.token}",
            "Content-Type": "application/json",
            "Accept": accept,
        }

    # -- buckets -----------------------------------------------------------

    def update_bucket_retention(self, bucket_id, retention_seconds):
        """Set a bucket's retention; 0 keeps its data forever.

        InfluxDB answers an empty rule list with success and keeps the old
        retention, so forever is asked for as an expiry of 0.
        """

        every_seconds = int(retention_seconds or 0)
        rule = {"type": "expire", "everySeconds": every_seconds}
        if every_seconds > 0:
            rule["shardGroupDurationSeconds"] = shard_group_seconds(every_seconds)
        retention_rules = [rule]

        response = self.session.patch(
            f"{self.base_url}/api/v2/buckets/{bucket_id}",
            json={"retentionRules": retention_rules},
            headers=self._json_headers(),
            timeout=self.timeout,
        )
        response.raise_for_status()
        return response.json()

    def bucket_retention_seconds(self, bucket):
        """Return the configured expiry (seconds) for a bucket payload, 0 = infinite."""
        for rule in bucket.get("retentionRules", []) or []:
            if rule.get("type") == "expire":
                return int(rule.get("everySeconds", 0) or 0)
        return 0

    def ensure_bucket_retention(self, bucket_name, retention_seconds):
        """Create the bucket or align its retention. Returns (bucket, action)."""
        existing = self.find_bucket(bucket_name)

        if existing is None:
            bucket, _ = self.ensure_bucket(bucket_name, retention_seconds)
            return bucket, "created"

        current = self.bucket_retention_seconds(existing)
        if current == int(retention_seconds or 0):
            return existing, "unchanged"

        updated = self.update_bucket_retention(
            existing.get("id"), retention_seconds
        )
        return updated, "updated"

    def has_points_before(self, bucket_name, seconds_ago, timeout=10):
        """Whether the bucket holds any point older than ``seconds_ago``.

        ``first()`` is answered by the storage engine, one point per series,
        so a bucket holding months of data is not read through. The timeout is
        its own: a probe that does not answer leaves the retention as it is.
        """

        flux = (
            f"from(bucket: {json.dumps(bucket_name)}) "
            f"|> range(start: 0, stop: -{int(seconds_ago)}s) "
            "|> first() |> keep(columns: [\"_time\"]) |> group() |> limit(n: 1)"
        )
        response = self.session.post(
            f"{self.base_url}/api/v2/query",
            params={"org": self.org},
            json={"query": flux},
            headers=self.headers,
            timeout=timeout,
        )
        response.raise_for_status()
        return bool(parse_influx_csv(response.text))

    def latest_point_time(self, bucket_name, seconds_back):
        """The newest point's time in the last ``seconds_back``, or None."""

        flux = (
            f"from(bucket: {json.dumps(bucket_name)}) "
            f"|> range(start: -{int(seconds_back)}s) "
            "|> last() |> keep(columns: [\"_time\"]) |> group() "
            "|> sort(columns: [\"_time\"], desc: true) |> limit(n: 1)"
        )
        rows = parse_influx_csv(self.query_csv(flux))
        return rows[0].get("_time") if rows else None

    def oldest_point_time(self, bucket_name, seconds_back, timeout=None):
        """The oldest point's time in the last ``seconds_back``, as epoch seconds, or None.

        ``first()`` is answered by the storage engine, one point per series.
        ``timeout`` replaces the client's own for this look.
        """

        flux = (
            f"from(bucket: {json.dumps(bucket_name)}) "
            f"|> range(start: -{int(seconds_back)}s) "
            "|> first() |> keep(columns: [\"_time\"]) |> group() "
            "|> sort(columns: [\"_time\"]) |> limit(n: 1)"
        )
        response = self.session.post(
            f"{self.base_url}/api/v2/query",
            params={"org": self.org},
            json={"query": flux},
            headers=self.headers,
            timeout=self.timeout if timeout is None else timeout,
        )
        response.raise_for_status()
        rows = parse_influx_csv(response.text)
        if not rows or not rows[0].get("_time"):
            return None
        return epoch_seconds(rows[0]["_time"])

    def run_flux(self, flux, timeout):
        """Run a Flux script for what it writes, with a timeout of its own; returns nothing."""

        response = self.session.post(
            f"{self.base_url}/api/v2/query",
            params={"org": self.org},
            json={"query": flux},
            headers=self.headers,
            timeout=timeout,
        )
        response.raise_for_status()

    # -- tasks -------------------------------------------------------------

    def list_tasks(self, limit=500, timeout=None):
        response = self.session.get(
            f"{self.base_url}/api/v2/tasks",
            params={"org": self.org, "limit": limit},
            headers=self._json_headers(),
            timeout=self.timeout if timeout is None else timeout,
        )
        response.raise_for_status()
        return response.json().get("tasks", [])

    def create_task(self, flux, status="active", org_id=None):
        response = self.session.post(
            f"{self.base_url}/api/v2/tasks",
            json={
                "orgID": org_id or self.get_org_id(),
                "flux": flux,
                "status": status,
            },
            headers=self._json_headers(),
            timeout=self.timeout,
        )
        response.raise_for_status()
        return response.json()

    def update_task(self, task_id, flux=None, status=None):
        body = {}
        if flux is not None:
            body["flux"] = flux
        if status is not None:
            body["status"] = status

        response = self.session.patch(
            f"{self.base_url}/api/v2/tasks/{task_id}",
            json=body,
            headers=self._json_headers(),
            timeout=self.timeout,
        )
        response.raise_for_status()
        return response.json()

    def delete_task(self, task_id):
        response = self.session.delete(
            f"{self.base_url}/api/v2/tasks/{task_id}",
            headers=self._json_headers(),
            timeout=self.timeout,
        )
        response.raise_for_status()

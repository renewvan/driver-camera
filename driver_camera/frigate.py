"""Frigate's raw MQTT -> camera entity values (hub ADR 0040). Pure functions.

Frigate publishes under its topic_prefix:
  <prefix>/available           online | stopped | offline
  <prefix>/<camera>/person     count of people in view
  <prefix>/<camera>/motion     ON | OFF
  <prefix>/events              {"type": new|update|end, "before": {...}, "after": {...}}
The camera name in Frigate's config is the go2rtc stream prefix (`ws01`).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone


def iso_utc(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def person_from_count(payload: str) -> bool | None:
    try:
        return int(payload) > 0
    except ValueError:
        return None


def motion_from_state(payload: str) -> bool | None:
    return {"ON": True, "OFF": False}.get(payload.strip().upper())


def detection_from_event(payload: str) -> tuple[str, dict] | None:
    """(camera id, Detection) for a person event, else None.

    Frigate first reports an object as a possible false positive; it becomes a
    Detection once Frigate confirms it and will keep it: `has_snapshot` or
    `has_clip`, set on every update. An event with neither (a "person" that never
    moved) is deleted at Frigate's next cleanup, so it never becomes one.
    """
    try:
        after = json.loads(payload)["after"]
        if after.get("label") != "person" or after.get("false_positive"):
            return None
        if not (after.get("has_snapshot") or after.get("has_clip")):
            return None
        event_id = str(after["id"])
        end = after.get("end_time")
        return after["camera"], {
            "id": event_id,
            "label": "person",
            "started_at": iso_utc(after["start_time"]),
            "ended_at": iso_utc(end) if end else None,
            # Served by the hub's Caddy /frigate proxy, behind the login; opaque to consumers.
            "snapshot": f"/frigate/api/events/{event_id}/snapshot.jpg",
            "clip": f"/frigate/api/events/{event_id}/clip.mp4",
        }
    except (ValueError, KeyError, TypeError):
        return None

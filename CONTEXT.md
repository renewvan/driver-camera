# driver-camera

Domain glossary for driver-camera. The entity contract is the hub's
`schema/camera.schema.json` and ADR 0040; this file only records how this
Driver computes each field.

## Language

**Camera**:
An `<id>` with both an `<id>_main` and an `<id>_sub` stream in go2rtc. go2rtc's
config is the one list of cameras; this Driver discovers, never configures them.

**Reachable**:
go2rtc gets video from the camera: it answers an RTSP `DESCRIBE` for the sub
stream (which it can only do by reaching the camera), and no stream with an
active producer is **Stalled**. A per-camera flag, not the Driver's health.
_Avoid_: online/offline for a camera; those are the Driver's health words.

**Stalled**:
A camera stream whose active go2rtc producer received no new video bytes for 2
polls. The Driver then restarts go2rtc (`POST /api/restart`, which drops every
session), at most once per 10 min and at most 3 times in a row without video
coming back. A stream with no producer is never judged.

**Detection**:
One Frigate person event, from start to end, published as `last_detection`.
Its `id` is Frigate's event id. Possible false positives are skipped until
Frigate confirms them, and so is an event Frigate will not keep (no snapshot
or clip yet: a "person" that never moved, deleted at Frigate's next cleanup).

**Pan/tilt**:
A camera that publishes `pan_deg` can be moved: today only `gp5`, through its
firmware's `/ptz` HTTP API. The position is always the one read back, never the
one commanded.
_Avoid_: preset, speed (not in v1).

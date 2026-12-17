# driver-camera

Domain glossary for driver-camera. The entity contract is the hub's
`schema/camera.schema.json` and ADR 0040; this file only records how this
Driver computes each field.

## Language

**Camera**:
An `<id>` with both an `<id>_main` and an `<id>_sub` stream in go2rtc. go2rtc's
config is the one list of cameras; this Driver discovers, never configures them.

**Reachable**:
go2rtc answered an RTSP `DESCRIBE` for the camera's sub stream, which it can
only do by reaching the camera. A per-camera flag, not the Driver's health.
_Avoid_: online/offline for a camera; those are the Driver's health words.

**Detection**:
One Frigate person event, from start to end, published as `last_detection`.
Its `id` is Frigate's event id. Possible false positives are skipped until
Frigate confirms them.

**Pan/tilt**:
A camera that publishes `pan_deg` can be moved: today only `gp5`, through its
firmware's `/ptz` HTTP API. The position is always the one read back, never the
one commanded.
_Avoid_: preset, speed (not in v1).

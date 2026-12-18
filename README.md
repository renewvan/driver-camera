# driver-camera

Bridges the hub's go2rtc and Frigate onto the camera entity

Scaffolded from `renewvan/driver-template` via `renewvan/skills`'
`renewvan-create-driver` skill (per the **Device** term in `hub/docs/architecture.md`'s
Terminology section: "anything that publishes one specific device or feed
onto the Renewvan bus, normalized into the device model"). Layout: pure,
unit-testable conversion math with no I/O, a layered
`config.default.ini`/`config.ini` loader (`config.py`), a persistent MQTT
publisher with LWT (`publisher.py`), a thin publish loop (`driver.py`), a
systemd unit, and its own Dockerfile + CI publishing a versioned image.

## Topics published

This Driver's own topics, under `renewvan/driver/camera/` (hub ADR 0039):
`info` (retained Driver info, published before `online`) and `health`
(bare `online` / `offline`, retained, also the LWT).

One `camera` instance per camera (hub `schema/camera.schema.json`, ADR 0040),
under `renewvan/entity/camera/<id>/<property>`. The `<id>` is the go2rtc stream
prefix: a camera is any `<id>` with both `<id>_main` and `<id>_sub` streams in
the hub's `docker/go2rtc.yaml`. Every value is retained JSON, published on
change and all republished on every (re)connect.

| Property | Kind | Source |
| --- | --- | --- |
| `driver` | identity | always `"camera"` |
| `name` | identity, optional | `[camera.<id>] name` in config |
| `stream_main`, `stream_sub` | identity | `"<id>_main"`, `"<id>_sub"` |
| `ip`, `model` | identity, optional | `<ID>_HOST`, `<ID>_MODEL` in the environment (`WS01_HOST`) |
| `stream_main_format`, `stream_sub_format` | live, optional | see below; deleted while not `reachable` |
| `reachable` | live | go2rtc answers an RTSP `DESCRIBE` for `<id>_sub` and neither stream is stalled (every `poll_interval_s`; a stall restarts go2rtc, see CONTEXT.md) |
| `person` | live, only with Frigate | `<prefix>/<id>/person` count > 0 |
| `motion` | live, only with Frigate | `<prefix>/<id>/motion` `ON`/`OFF` |
| `detecting` | live, only with Frigate | `<prefix>/<id>/detect/state` `ON`/`OFF` |
| `last_detection` | live, only with Frigate | person events on `<prefix>/events` |

`<prefix>` is Frigate's `topic_prefix`, `renewvan/driver/camera/raw/frigate`.
When Frigate publishes `<prefix>/available` = `offline` or `stopped`, `person`, `motion` and
`detecting` are deleted (absent, not false); `last_detection` stays.

### Stream formats

`{"video": "H264", "width": 1920, "height": 1080, "fps": 20, "audio": "PCMA"}` (`audio` is
`null` without an audio track; `fps` only when the SPS carries VUI timing). Codecs come
from go2rtc's DESCRIBE SDP (its codec names). The cameras put no `sprop-parameter-sets`
in their SDP, so the size and fps come from the first in-band H.264 SPS: once per
reachable spell, a short RTSP `PLAY` of each stream on go2rtc's restream, read until the
SPS, then closed (`stream_format.py`, hub#313). Nothing is decoded. A failed read retries
on the next poll; a non-H.264 stream gets no format.

### Pan/tilt (GP5)

With `GP5_HOST` and `GP5_TOKEN` in the environment, camera `gp5` also publishes
`pan_deg`, `tilt_deg`, `pan_max_deg` and `tilt_max_deg`, read back from the GP5
firmware's `GET /ptz` (every poll while reachable, and every 0.5 s during a move).
It takes the Commands `pan_deg/set` and `tilt_deg/set` (absolute degrees,
clamped to 0..max) and `home/set` (`true`, re-homes), and sends them to
`POST /ptz` with the bearer token. Commands are dropped while the camera isn't
`reachable`; while it moves only the latest is kept, sent once it stops. They
are subscribed at QoS 0 and retained ones are ignored, so nothing is replayed
after a restart.

## Wiring

No hardware. In the hub compose file the container:

- mounts the `go2rtc-api` volume read-only (`/run/go2rtc/go2rtc.sock`) to list
  go2rtc's streams;
- reaches go2rtc's RTSP restream at `host.docker.internal:8554` (go2rtc runs on
  the host network; compose maps the name with `host-gateway`) as user
  `renewvan` with `GO2RTC_RTSP_PASSWORD` from the environment;
- reads `[mqtt]` (the `camera` broker account) from the mounted `config.ini`;
- reaches the GP5 at `GP5_HOST` with `GP5_TOKEN` for pan/tilt;
- publishes `<ID>_HOST` and `<ID>_MODEL` as each camera's `ip` and `model`.

## Development

```bash
git clone git@github.com:renewvan/driver-camera.git
cd driver-camera
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-test.txt
```

Keep conversion/decision logic in pure functions tested against fixture
values — no MQTT broker or real hardware required for any of it. Before
opening a PR: `pytest tests/ -v` must pass (same command CI runs), and any
change to a published field needs a matching
`hub/schema/camera.schema.json` update in a `hub` PR (per
`hub/docs/adr/0001-compose-services-via-pinned-images-not-git-submodules.md`,
the two repos are never coupled at build time, only at the schema-version
level).

## Configuration

`config.default.ini` ships every key with a default. Copy
`config.ini.example` to `config.ini` (gitignored) and override only what
differs.

## Running

```bash
pip install -r requirements.txt
python -m driver_camera.main --config config.ini
```

Install `driver_camera/systemd/driver-camera.service` to run at boot
(`Restart=on-failure`).

## Testing

```bash
pip install -r requirements.txt -r requirements-test.txt
pytest tests/ -v
```

## Releasing

Tagging a GitHub release builds and publishes
`ghcr.io/<owner>/driver-camera:<tag>`, which `hub`'s deployment compose file pins
by tag (never builds from source — see
`hub/docs/adr/0001-compose-services-via-pinned-images-not-git-submodules.md`).

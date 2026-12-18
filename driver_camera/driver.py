"""Bridge go2rtc and Frigate onto renewvan/entity/camera/<id>/<property> (hub ADR 0040).

Every poll rediscovers cameras from go2rtc's streams and probes each one's sub
stream for `reachable`; a camera whose video stalls is unreachable, and go2rtc is
restarted to recover it (watchdog.py). A reachable camera's stream formats are read
once (stream_format.py); `ip` and `model` come from the environment. Frigate's raw MQTT,
when it runs, sets `person`, `motion`, `detecting` and `last_detection`. Every property
is retained and published on change; the whole state is republished on every (re)connect.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from driver_camera import frigate, go2rtc, ptz, stream_format, watchdog
from driver_camera.config import AppConfig
from driver_camera.driver_info import build_info_payload
from driver_camera.publisher import Publisher

logger = logging.getLogger(__name__)

# This Driver's key: its repo name minus `driver-`, equal to manifest.json's `driver` and to the
# `renewvan/driver/<key>/` segment. Entity instances name it on
# `renewvan/entity/camera/<id>/driver`.
DRIVER_KEY = "camera"


def _topic(device_id: str, prop: str) -> str:
    return f"renewvan/entity/camera/{device_id}/{prop}"


class Bridge:
    """Retained camera state, published on change. Called from the poll loop and the MQTT thread."""

    def __init__(
        self,
        names: dict[str, str],
        out: Any = None,
        hosts: dict[str, str] | None = None,
        models: dict[str, str] | None = None,
    ) -> None:
        self.out = out  # a Publisher (publish/clear)
        self._names = names
        self._hosts = hosts or {}
        self._models = models or {}
        self._state: dict[tuple[str, str], Any] = {}
        self._lock = threading.Lock()

    @property
    def cameras(self) -> set[str]:
        with self._lock:
            return {cam for cam, prop in self._state if prop == "driver"}

    def get(self, cam: str, prop: str) -> Any:
        with self._lock:
            return self._state.get((cam, prop))

    def set(self, cam: str, prop: str, value: Any) -> None:
        """Publish a value if it changed; None deletes the retained topic (property absent)."""
        key = (cam, prop)
        with self._lock:
            if value is None:
                if key not in self._state:
                    return
                del self._state[key]
                self.out.clear(_topic(cam, prop))
            elif self._state.get(key, ...) != value:
                self._state[key] = value
                self.out.publish(_topic(cam, prop), json.dumps(value))

    def republish(self) -> None:
        with self._lock:
            for (cam, prop), value in self._state.items():
                self.out.publish(_topic(cam, prop), json.dumps(value))

    def add_camera(self, cam: str) -> None:
        if cam not in self.cameras:
            logger.info("Camera %s discovered", cam)
        self.set(cam, "driver", DRIVER_KEY)
        self.set(cam, "name", self._names.get(cam))
        self.set(cam, "ip", self._hosts.get(cam))
        self.set(cam, "model", self._models.get(cam))
        self.set(cam, "stream_main", f"{cam}_main")
        self.set(cam, "stream_sub", f"{cam}_sub")

    # Frigate's raw topics. Its zones also publish <prefix>/<zone>/person: unknown ids are ignored.

    def on_frigate_available(self, _topic_: str, payload: str) -> None:
        # "offline" is Frigate's last will, "stopped" a clean stop: either way detection is off.
        if payload.strip() != "online":
            for cam in self.cameras:
                self.set(cam, "person", None)
                self.set(cam, "motion", None)
                self.set(cam, "detecting", None)

    def on_frigate_person(self, topic: str, payload: str) -> None:
        cam = topic.split("/")[-2]
        value = frigate.person_from_count(payload)
        if cam in self.cameras and value is not None:
            self.set(cam, "person", value)

    def on_frigate_motion(self, topic: str, payload: str) -> None:
        cam = topic.split("/")[-2]
        value = frigate.motion_from_state(payload)
        if cam in self.cameras and value is not None:
            self.set(cam, "motion", value)

    def on_frigate_detect(self, topic: str, payload: str) -> None:
        cam = topic.split("/")[-3]
        value = frigate.motion_from_state(payload)  # the same ON/OFF
        if cam in self.cameras and value is not None:
            self.set(cam, "detecting", value)

    def on_frigate_event(self, _topic_: str, payload: str) -> None:
        found = frigate.detection_from_event(payload)
        if found and found[0] in self.cameras:
            self.set(found[0], "last_detection", found[1])


def poll(
    bridge: Bridge,
    config: AppConfig,
    ptzs: dict[str, ptz.PtzWorker] | None = None,
    watch: watchdog.StallWatch | None = None,
    restarter: watchdog.Restarter | None = None,
) -> None:
    g = config.go2rtc
    stalled: set[str] = set()
    flowing: set[str] = set()
    try:
        streams = go2rtc.get_streams(g.api_socket)
        cams = go2rtc.cameras_from_streams(streams)
        if watch:
            stalled, flowing = watch.update(streams)
    except (OSError, ValueError) as e:
        # go2rtc down: keep the known cameras; their probes fail and mark them unreachable.
        logger.warning("go2rtc API unavailable (%s); probing known cameras", e)
        cams = sorted(bridge.cameras)
    for cam in cams:
        bridge.add_camera(cam)
        stuck = {f"{cam}_main", f"{cam}_sub"} & stalled
        if stuck:
            logger.warning("Camera %s: no new video on %s", cam, ", ".join(sorted(stuck)))
        # `reachable` means go2rtc gets video from it (ADR 0040, amended by hub#309).
        reachable = not stuck and go2rtc.probe(
            g.rtsp_host, g.rtsp_port, f"{cam}_sub", g.rtsp_username, g.rtsp_password
        )
        bridge.set(cam, "reachable", reachable)
        for kind in ("main", "sub"):
            # Read once per reachable spell (retried each poll until it succeeds); deleted
            # while unreachable, so a page shows no stale format (hub#313).
            prop = f"stream_{kind}_format"
            if not reachable:
                bridge.set(cam, prop, None)
            elif bridge.get(cam, prop) is None:
                bridge.set(
                    cam,
                    prop,
                    stream_format.probe_format(
                        g.rtsp_host, g.rtsp_port, f"{cam}_{kind}", g.rtsp_username, g.rtsp_password
                    ),
                )
        if reachable and cam in (ptzs or {}):
            ptzs[cam].refresh()
    if restarter and restarter.should_restart(stalled, flowing, time.monotonic()):
        logger.warning("Restarting go2rtc to recover %s", ", ".join(sorted(stalled)))
        try:
            go2rtc.restart(g.api_socket)
        except OSError as e:
            logger.error("go2rtc restart failed: %s", e)


def run(config: AppConfig) -> None:
    # Board serial is read once, here: Publisher republishes this same payload on every reconnect.
    info_payload = build_info_payload(env=os.environ, cpuinfo_path=Path("/proc/cpuinfo"))
    bridge = Bridge(config.driver.names, hosts=config.driver.hosts, models=config.driver.models)
    publisher = Publisher(config.mqtt, info_payload, on_connected=bridge.republish)
    bridge.out = publisher
    ptzs = {
        cam: ptz.PtzWorker(cam, ptz.Gp5Api(c.host, c.token), bridge)
        for cam, c in config.driver.ptz.items()
    }
    watch, restarter = watchdog.StallWatch(), watchdog.Restarter()
    publisher.connect()
    try:
        poll(bridge, config, ptzs, watch, restarter)
        for cam, worker in ptzs.items():
            worker.start()
            for suffix in ptz.COMMANDS:
                # QoS 0 and never retained: a Command is not queued or replayed across a restart.
                publisher.subscribe(
                    _topic(cam, suffix),
                    lambda _t, p, w=worker, s=suffix: w.command(s, p),
                    qos=0,
                    retained=False,
                )
        # After the first discovery, so Frigate's retained messages find their cameras.
        prefix = config.driver.frigate_prefix
        publisher.subscribe(f"{prefix}/available", bridge.on_frigate_available)
        publisher.subscribe(f"{prefix}/+/person", bridge.on_frigate_person)
        publisher.subscribe(f"{prefix}/+/motion", bridge.on_frigate_motion)
        publisher.subscribe(f"{prefix}/+/detect/state", bridge.on_frigate_detect)
        publisher.subscribe(f"{prefix}/events", bridge.on_frigate_event)
        while True:
            time.sleep(config.driver.poll_interval_s)
            poll(bridge, config, ptzs, watch, restarter)
    except KeyboardInterrupt:
        logger.info("Shutting down")
    finally:
        publisher.disconnect()

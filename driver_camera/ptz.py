"""Pan/tilt for a GP5 through its firmware's token-protected HTTP API (hub#269, hub#275).

`GET /ptz` -> {pan_deg, tilt_deg, pan_max_deg, tilt_max_deg, moving}; `POST /ptz` takes
{pan_deg?, tilt_deg?} or {home: true} and answers 202. The position on the bus is always the
one read back from the camera, never the commanded one.

Command safety (hub#269): values are clamped to 0..max and non-numbers dropped; commands are
dropped while the camera isn't `reachable` or its limits are unknown; while it moves only the
latest command is kept and sent once it stops (so a move never interrupts homing). Commands are
never replayed after a restart: driver.run subscribes to them at QoS 0 and ignores retained ones.
"""

from __future__ import annotations

import http.client
import json
import logging
import math
import threading
import time
from typing import Any, Callable

logger = logging.getLogger(__name__)

COMMANDS = ("pan_deg/set", "tilt_deg/set", "home/set")
POSITION = ("pan_deg", "tilt_deg", "pan_max_deg", "tilt_max_deg")


class Gp5Api:
    def __init__(self, host: str, token: str, timeout: float = 5.0) -> None:
        self._host = host
        self._token = token
        self._timeout = timeout

    def _request(self, method: str, body: dict | None = None) -> tuple[int, bytes]:
        conn = http.client.HTTPConnection(self._host, timeout=self._timeout)
        try:
            headers = {"Authorization": f"Bearer {self._token}"}
            data = None
            if body is not None:
                data = json.dumps(body)
                headers["Content-Type"] = "application/json"
            conn.request(method, "/ptz", body=data, headers=headers)
            resp = conn.getresponse()
            return resp.status, resp.read()
        finally:
            conn.close()

    def get(self) -> dict:
        """The position JSON. Raises OSError or ValueError on failure."""
        status, data = self._request("GET")
        if status != 200:
            raise OSError(f"GET /ptz answered {status}")
        return json.loads(data)

    def post(self, body: dict) -> None:
        status, _ = self._request("POST", body)
        if status != 202:
            raise OSError(f"POST /ptz {body} answered {status}")


def _number(payload: str) -> float | None:
    try:
        value = json.loads(payload)
    except ValueError:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


class PtzWorker:
    """One PTZ camera. `command` runs on the MQTT thread; `drain` on this worker's own thread."""

    def __init__(
        self,
        cam: str,
        api: Any,
        bridge: Any,
        sleep: Callable[[float], None] = time.sleep,
        interval_s: float = 0.5,
    ) -> None:
        self.cam = cam
        self._api = api
        self._bridge = bridge
        self._sleep = sleep
        self._interval_s = interval_s
        self._pending: dict | None = None
        self._lock = threading.Lock()
        self._wake = threading.Event()

    def refresh(self) -> bool | None:
        """Read the position back and publish it. Returns `moving`, or None if the read failed."""
        try:
            pos = self._api.get()
            values = {k: int(pos[k]) for k in POSITION}
            moving = bool(pos["moving"])
        except (OSError, ValueError, KeyError, TypeError) as e:
            logger.warning("PTZ read of %s failed: %s", self.cam, e)
            return None
        for prop, value in values.items():
            self._bridge.set(self.cam, prop, value)
        return moving

    def command(self, suffix: str, payload: str) -> None:
        if self._bridge.get(self.cam, "reachable") is not True:
            logger.warning("PTZ %s on %s dropped: camera not reachable", suffix, self.cam)
            return
        if suffix == "home/set":
            if payload.strip() != "true":
                logger.warning("PTZ home on %s dropped: payload %r is not true", self.cam, payload)
                return
            cmd: dict = {"home": True}
        else:
            axis = suffix.removesuffix("/set")
            value = _number(payload)
            limit = self._bridge.get(self.cam, axis.replace("_deg", "_max_deg"))
            if value is None or limit is None:
                logger.warning(
                    "PTZ %s on %s dropped: %r (limit %s)", axis, self.cam, payload, limit
                )
                return
            cmd = {axis: round(min(max(value, 0), limit))}
        with self._lock:
            # Latest wins: home replaces everything; an axis merges into a pending move.
            if "home" in cmd or self._pending is None or "home" in self._pending:
                self._pending = cmd
            else:
                self._pending = {**self._pending, **cmd}
        self._wake.set()

    def drain(self) -> None:
        """Send the pending command once the camera is still; read back until it stops again."""
        while True:
            moving = self.refresh()
            with self._lock:
                if moving is None:
                    if self._pending:
                        logger.warning(
                            "PTZ %s on %s dropped: camera read failed", self._pending, self.cam
                        )
                    self._pending = None
                    return
                cmd = None if moving else self._pending
                self._pending = None if cmd else self._pending
                if not moving and cmd is None:
                    return
            if cmd:
                try:
                    self._api.post(cmd)
                    logger.info("PTZ %s on %s", cmd, self.cam)
                except OSError as e:
                    logger.warning("PTZ %s on %s failed: %s", cmd, self.cam, e)
            self._sleep(self._interval_s)

    def run(self) -> None:
        while True:
            self._wake.wait()
            self._wake.clear()
            self.drain()

    def start(self) -> None:
        threading.Thread(target=self.run, name=f"ptz-{self.cam}", daemon=True).start()

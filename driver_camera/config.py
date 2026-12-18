"""Layered INI config: config.default.ini (shipped) + config.ini (local
override).

Same two-file pattern as every renewvan/driver-* repo (see
driver-tank/driver_tank/config.py): config.default.ini ships every key with a
safe default and is never edited at an install; config.ini is a gitignored,
install-local file that overrides only what differs.

The go2rtc RTSP password is a hub secret: it comes from the environment
(GO2RTC_RTSP_PASSWORD, set by the hub compose file), else [go2rtc] rtsp_password.
So does the GP5's PTZ address and token (GP5_HOST, GP5_TOKEN): with both set, camera
`gp5` gets pan/tilt. Each camera's `ip` and `model` are <ID>_HOST and <ID>_MODEL.
"""

from __future__ import annotations

import configparser
import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.default.ini"


@dataclass(frozen=True)
class MqttConfig:
    host: str
    port: int
    username: str | None
    password: str | None
    client_id: str
    reconnect_min_delay: float
    reconnect_max_delay: float


@dataclass(frozen=True)
class Go2rtcConfig:
    api_socket: str
    rtsp_host: str
    rtsp_port: int
    rtsp_username: str
    rtsp_password: str | None


@dataclass(frozen=True)
class PtzConfig:
    host: str
    token: str


@dataclass(frozen=True)
class DriverConfig:
    poll_interval_s: float
    frigate_prefix: str
    # Human labels by camera id, from [camera.<id>] name = ...
    names: dict[str, str] = field(default_factory=dict)
    # PTZ cameras by id.
    ptz: dict[str, PtzConfig] = field(default_factory=dict)
    # `ip` and `model` by camera id, from <ID>_HOST / <ID>_MODEL in the environment.
    hosts: dict[str, str] = field(default_factory=dict)
    models: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class AppConfig:
    mqtt: MqttConfig
    go2rtc: Go2rtcConfig
    driver: DriverConfig


def _by_camera(env: Mapping[str, str], suffix: str) -> dict[str, str]:
    """{"ws01": v} for every non-empty WS01<suffix>=v. Only discovered ids are ever read, so
    MQTT_HOST and the like are harmless."""
    return {k.removesuffix(suffix).lower(): v for k, v in env.items() if k.endswith(suffix) and v}


def load_config(
    default_path: Path = DEFAULT_CONFIG_PATH,
    local_path: Path | None = None,
    env: Mapping[str, str] = os.environ,
) -> AppConfig:
    """Load config.default.ini, then layer config.ini (if present) on top."""
    parser = configparser.ConfigParser()
    parser.read(default_path)
    if local_path is not None and local_path.exists():
        parser.read(local_path)
    else:
        logger.info("No local config override at %s; using defaults only", local_path)

    mqtt = parser["mqtt"]
    go2rtc = parser["go2rtc"]
    driver = parser["driver"]
    names = {
        section.removeprefix("camera."): parser[section]["name"]
        for section in parser.sections()
        if section.startswith("camera.") and parser[section].get("name")
    }

    return AppConfig(
        mqtt=MqttConfig(
            host=mqtt.get("host", "localhost"),
            port=mqtt.getint("port", 1883),
            username=mqtt.get("username") or None,
            password=mqtt.get("password") or None,
            client_id=mqtt.get("client_id", "driver-camera"),
            reconnect_min_delay=mqtt.getfloat("reconnect_min_delay", 1.0),
            reconnect_max_delay=mqtt.getfloat("reconnect_max_delay", 30.0),
        ),
        go2rtc=Go2rtcConfig(
            api_socket=go2rtc.get("api_socket"),
            rtsp_host=go2rtc.get("rtsp_host"),
            rtsp_port=go2rtc.getint("rtsp_port"),
            rtsp_username=go2rtc.get("rtsp_username"),
            rtsp_password=env.get("GO2RTC_RTSP_PASSWORD") or go2rtc.get("rtsp_password") or None,
        ),
        driver=DriverConfig(
            poll_interval_s=driver.getfloat("poll_interval_s"),
            frigate_prefix=driver.get("frigate_prefix"),
            names=names,
            ptz={"gp5": PtzConfig(env["GP5_HOST"], env["GP5_TOKEN"])}
            if env.get("GP5_HOST") and env.get("GP5_TOKEN")
            else {},
            hosts=_by_camera(env, "_HOST"),
            models=_by_camera(env, "_MODEL"),
        ),
    )

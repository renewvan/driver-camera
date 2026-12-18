"""go2rtc: which cameras exist (its API, over a unix socket), whether each
answers (an RTSP DESCRIBE on its restream), and whether video still flows.

go2rtc's stream list carries no state for an idle stream, so reachability is a
DESCRIBE: go2rtc must reach the camera to answer it. A live camera answers 200
in well under a second, a dead one 404 after go2rtc's ~3 s dial timeout. No
video is decoded.
"""

from __future__ import annotations

import base64
import http.client
import json
import logging
import socket
from collections.abc import Iterable
from typing import Any

logger = logging.getLogger(__name__)


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float) -> None:
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)


def _request(api_socket: str, method: str, path: str, timeout: float) -> bytes:
    conn = _UnixHTTPConnection(api_socket, timeout)
    try:
        conn.request(method, path)
        resp = conn.getresponse()
        if resp.status != 200:
            raise OSError(f"go2rtc {method} {path} answered {resp.status}")
        return resp.read()
    finally:
        conn.close()


def get_streams(api_socket: str, timeout: float = 5.0) -> dict[str, Any]:
    """go2rtc's /api/streams, by stream name. Raises OSError or ValueError on failure."""
    streams = json.loads(_request(api_socket, "GET", "/api/streams", timeout))
    if not isinstance(streams, dict):
        raise ValueError("go2rtc /api/streams is not an object")
    return streams


def restart(api_socket: str, timeout: float = 5.0) -> None:
    """Re-exec go2rtc (POST /api/restart): closes every session. Raises OSError on failure."""
    _request(api_socket, "POST", "/api/restart", timeout)


def video_counter(stream: Any) -> tuple[Any, int] | None:
    """(producer id, video bytes received) of a stream's active producer, or None if none.

    An idle producer is only its `url`; a connected one has an `id` and, once a consumer
    asked for video, a video receiver whose `bytes` grow while frames arrive.
    """
    for prod in (stream or {}).get("producers") or []:
        if "id" not in prod:
            continue
        for rx in prod.get("receivers") or []:
            if (rx.get("codec") or {}).get("codec_type") == "video":
                return prod["id"], int(rx.get("bytes") or 0)
    return None


def cameras_from_streams(names: Iterable[str]) -> list[str]:
    """Camera ids: every <id> with both an <id>_main and an <id>_sub stream."""
    names_set = set(names)
    ids = {n.removesuffix("_main") for n in names_set if n.endswith("_main")}
    return sorted(i for i in ids if i and f"{i}_sub" in names_set)


def describe_status(reply: bytes) -> int | None:
    """Status code of an RTSP reply's first line, or None if it is not one."""
    parts = reply.split(b"\r\n", 1)[0].split()
    if len(parts) >= 2 and parts[0].startswith(b"RTSP/") and parts[1].isdigit():
        return int(parts[1])
    return None


def probe(
    host: str, port: int, stream: str, username: str, password: str | None, timeout: float = 10.0
) -> bool:
    """True when go2rtc answers DESCRIBE for this stream, i.e. it got the camera's stream."""
    lines = [
        f"DESCRIBE rtsp://{host}:{port}/{stream} RTSP/1.0",
        "CSeq: 1",
        "Accept: application/sdp",
    ]
    if password:
        token = base64.b64encode(f"{username}:{password}".encode()).decode()
        lines.append(f"Authorization: Basic {token}")
    try:
        with socket.create_connection((host, port), timeout=timeout) as s:
            s.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
            status = describe_status(s.recv(1024))
    except OSError as e:
        logger.warning("RTSP probe of %s failed: %s", stream, e)
        return False
    if status == 401:
        logger.error("go2rtc refused the RTSP login: check GO2RTC_RTSP_PASSWORD")
    return status == 200

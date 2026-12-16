"""go2rtc: which cameras exist (its API, over a unix socket) and whether each
answers (an RTSP DESCRIBE on its restream).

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

logger = logging.getLogger(__name__)


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float) -> None:
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)


def list_streams(api_socket: str, timeout: float = 5.0) -> list[str]:
    """Stream names from go2rtc's /api/streams. Raises OSError or ValueError on failure."""
    conn = _UnixHTTPConnection(api_socket, timeout)
    try:
        conn.request("GET", "/api/streams")
        resp = conn.getresponse()
        if resp.status != 200:
            raise OSError(f"go2rtc /api/streams answered {resp.status}")
        return list(json.loads(resp.read()))
    finally:
        conn.close()


def cameras_from_streams(names: list[str]) -> list[str]:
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

"""A stream's format (hub#312, #313): codecs from go2rtc's DESCRIBE SDP, and width,
height and fps from the first in-band H.264 SPS.

The cameras put no `sprop-parameter-sets` (and no `a=framerate`) in their SDP, so
the size is read from the video: one short RTSP PLAY on go2rtc's restream, read
until the first SPS NAL, then close. Nothing is decoded.
"""

from __future__ import annotations

import base64
import logging
import re
import socket
import time

logger = logging.getLogger(__name__)

# go2rtc's codec names for the rtpmap encodings that differ from them.
_CODEC_NAMES = {"MPEG4-GENERIC": "AAC"}
# RFC 3551 static payload types, for an SDP without an rtpmap line.
_STATIC_PT = {"0": "PCMU", "8": "PCMA"}


def sdp_codecs(sdp: str) -> dict:
    """{"video": codec or None, "audio": codec or None}, from each m= section's first format."""
    found: dict = {"video": None, "audio": None}
    for section in re.split(r"\r?\n(?=m=)", sdp):
        m = re.match(r"m=(video|audio) \S+ \S+ (\S+)", section)
        if not m or found[m.group(1)]:
            continue
        pt = m.group(2)
        rtpmap = re.search(rf"^a=rtpmap:{pt} ([^/\s]+)", section, re.M)
        name = rtpmap.group(1).upper() if rtpmap else _STATIC_PT.get(pt)
        found[m.group(1)] = _CODEC_NAMES.get(name, name) if name else None
    return found


class _Bits:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def u(self, n: int) -> int:
        v = 0
        for _ in range(n):
            byte = self.data[self.pos >> 3]  # IndexError on a truncated SPS
            v = (v << 1) | ((byte >> (7 - (self.pos & 7))) & 1)
            self.pos += 1
        return v

    def ue(self) -> int:
        zeros = 0
        while self.u(1) == 0:
            zeros += 1
        return (1 << zeros) - 1 + self.u(zeros)

    def se(self) -> int:
        k = self.ue()
        return (k + 1) // 2 if k % 2 else -(k // 2)


def sps_info(nal: bytes) -> dict:
    """{"width", "height"} and "fps" when the SPS carries VUI timing, from an SPS NAL unit
    (with its 1-byte header). ITU-T H.264 7.3.2.1.1. Raises ValueError/IndexError on junk."""
    if not nal or nal[0] & 0x1F != 7:
        raise ValueError("not an SPS NAL unit")
    rbsp = re.sub(b"\x00\x00\x03", b"\x00\x00", nal[1:])  # drop emulation prevention bytes
    b = _Bits(rbsp)
    profile = b.u(8)
    b.u(16)  # constraint flags, level
    b.ue()  # seq_parameter_set_id
    chroma = 1
    if profile in (100, 110, 122, 244, 44, 83, 86, 118, 128, 138, 139, 134, 135):
        chroma = b.ue()
        if chroma == 3:
            b.u(1)  # separate_colour_plane_flag
        b.ue()
        b.ue()  # bit depths
        b.u(1)  # qpprime_y_zero_transform_bypass_flag
        if b.u(1):  # seq_scaling_matrix_present_flag
            for i in range(8 if chroma != 3 else 12):
                if b.u(1):
                    last = nxt = 8
                    for _ in range(16 if i < 6 else 64):
                        if nxt:
                            nxt = (last + b.se()) % 256
                        last = nxt or last
    b.ue()  # log2_max_frame_num_minus4
    poc = b.ue()
    if poc == 0:
        b.ue()
    elif poc == 1:
        b.u(1)
        b.se()
        b.se()
        for _ in range(b.ue()):
            b.se()
    b.ue()  # max_num_ref_frames
    b.u(1)  # gaps_in_frame_num_value_allowed_flag
    mb_w = b.ue() + 1
    map_h = b.ue() + 1
    frame_mbs_only = b.u(1)
    if not frame_mbs_only:
        b.u(1)  # mb_adaptive_frame_field_flag
    b.u(1)  # direct_8x8_inference_flag
    crop = [0, 0, 0, 0]
    if b.u(1):
        crop = [b.ue() for _ in range(4)]  # left, right, top, bottom
    crop_x = 1 if chroma == 0 else 2 if chroma in (1, 2) else 1
    crop_y = (1 if chroma in (0, 2, 3) else 2) * (2 - frame_mbs_only)
    info = {
        "width": mb_w * 16 - crop_x * (crop[0] + crop[1]),
        "height": (2 - frame_mbs_only) * map_h * 16 - crop_y * (crop[2] + crop[3]),
    }
    try:
        if b.u(1):  # vui_parameters_present_flag
            if b.u(1) and b.u(8) == 255:  # aspect_ratio_info, Extended_SAR
                b.u(32)
            if b.u(1):  # overscan_info_present_flag
                b.u(1)
            if b.u(1):  # video_signal_type_present_flag
                b.u(4)
                if b.u(1):
                    b.u(24)
            if b.u(1):  # chroma_loc_info_present_flag
                b.ue()
                b.ue()
            if b.u(1):  # timing_info_present_flag
                tick, scale = b.u(32), b.u(32)
                if tick:
                    info["fps"] = round(scale / (2 * tick))
    except IndexError:
        pass  # a truncated VUI only costs the fps
    if info.get("fps") is not None and not 1 <= info["fps"] <= 240:
        del info["fps"]  # cameras fill timing with nonsense; fps is shown only when plausible
    return info


def sps_from_rtp(payload: bytes) -> bytes | None:
    """The SPS NAL unit in an H.264 RTP payload (single NAL or STAP-A), else None.

    An SPS fits one packet, so a fragmented (FU-A) one is not reassembled."""
    if not payload:
        return None
    kind = payload[0] & 0x1F
    if kind == 7:
        return payload
    if kind == 24:  # STAP-A: 16-bit size, NAL, repeated
        i = 1
        while i + 2 <= len(payload):
            size = int.from_bytes(payload[i : i + 2], "big")
            nal = payload[i + 2 : i + 2 + size]
            if nal and nal[0] & 0x1F == 7:
                return nal
            i += 2 + size
    return None


class _Rtsp:
    def __init__(self, sock: socket.socket, auth: str | None) -> None:
        self.sock = sock
        self.auth = auth
        self.buf = b""
        self.cseq = 0

    def _read(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise OSError("RTSP connection closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def request(self, method: str, url: str, *headers: str) -> tuple[int, dict, str]:
        self.cseq += 1
        lines = [f"{method} {url} RTSP/1.0", f"CSeq: {self.cseq}", *headers]
        if self.auth:
            lines.append(f"Authorization: Basic {self.auth}")
        self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        while True:
            if self.buf[:1] == b"$":  # an interleaved packet before the reply
                self.packet()
                continue
            while b"\r\n\r\n" not in self.buf:
                chunk = self.sock.recv(65536)
                if not chunk:
                    raise OSError("RTSP connection closed")
                self.buf += chunk
            head, self.buf = self.buf.split(b"\r\n\r\n", 1)
            lines_ = head.decode(errors="replace").split("\r\n")
            parts = lines_[0].split()
            if len(parts) < 2 or not parts[1].isdigit():
                raise OSError(f"bad RTSP reply: {lines_[0]!r}")
            pairs = (h.partition(":") for h in lines_[1:])
            hdrs = {k.strip().lower(): v.strip() for k, _, v in pairs}
            body = self._read(int(hdrs.get("content-length", 0))).decode(errors="replace")
            return int(parts[1]), hdrs, body

    def packet(self) -> tuple[int, bytes]:
        """The next interleaved packet (channel, payload)."""
        while self._read(1) != b"$":
            pass  # skip anything that is not a frame
        head = self._read(3)
        return head[0], self._read(int.from_bytes(head[1:], "big"))


def probe_format(
    host: str,
    port: int,
    stream: str,
    username: str,
    password: str | None,
    timeout: float = 10.0,
) -> dict | None:
    """The stream's format for the `camera` contract, or None when it can't be read in time.

    shortcut: only H.264 video gets a size; another codec returns None, until a camera needs it."""
    url = f"rtsp://{host}:{port}/{stream}"
    auth = base64.b64encode(f"{username}:{password}".encode()).decode() if password else None
    deadline = time.monotonic() + timeout
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            rtsp = _Rtsp(sock, auth)
            status, _, sdp = rtsp.request("DESCRIBE", url, "Accept: application/sdp")
            if status != 200:
                return None
            codecs = sdp_codecs(sdp)
            if codecs["video"] != "H264":
                return None
            video = re.split(r"\r?\nm=", sdp.split("\nm=video", 1)[1])[0]
            control = re.search(r"^a=control:(\S+)", video, re.M)
            track = control.group(1) if control else "trackID=0"
            track_url = track if "://" in track else f"{url}/{track}"
            status, hdrs, _ = rtsp.request(
                "SETUP", track_url, "Transport: RTP/AVP/TCP;unicast;interleaved=0-1"
            )
            if status != 200:
                return None
            session = hdrs.get("session", "").split(";")[0]
            status, _, _ = rtsp.request("PLAY", url, f"Session: {session}")
            if status != 200:
                return None
            while time.monotonic() < deadline:
                channel, data = rtsp.packet()
                if channel != 0 or len(data) < 12:
                    continue
                start = 12 + 4 * (data[0] & 0x0F)
                if data[0] & 0x10:  # RTP header extension
                    start += 4 + 4 * int.from_bytes(data[start + 2 : start + 4], "big")
                sps = sps_from_rtp(data[start:])
                if sps:
                    return {"video": "H264", **sps_info(sps), "audio": codecs["audio"]}
    except (OSError, ValueError, IndexError) as e:
        logger.warning("Reading the format of %s failed: %s", stream, e)
        return None
    logger.warning("No SPS on %s within %.0f s", stream, timeout)
    return None

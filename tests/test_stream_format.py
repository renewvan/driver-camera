import pytest

from driver_camera.stream_format import sdp_codecs, sps_from_rtp, sps_info

# go2rtc's restream DESCRIBE for the GP5, as driver-camera reads it (hub#313).
GP5_SDP = (
    "v=0\r\no=- 1 1 IN IP4 0.0.0.0\r\ns=go2rtc/1.9.15\r\nc=IN IP4 0.0.0.0\r\nt=0 0\r\n"
    "m=video 0 RTP/AVP 96\r\na=rtpmap:96 H264/90000\r\n"
    "a=fmtp:96 packetization-mode=1;profile-level-id=420028\r\n"
    "a=recvonly\r\na=control:trackID=0\r\n"
    "m=audio 0 RTP/AVP 97\r\na=rtpmap:97 PCMA/8000\r\na=recvonly\r\na=control:trackID=1\r\n"
)
# The GP5's in-band SPS NAL units, captured from its RTP.
GP5_MAIN_SPS = bytes.fromhex(
    "674d0028e7403c0113f2e029c04080bc000003000400000300a0e280fa0177ffff0280"
)
GP5_SUB_SPS = bytes.fromhex(
    "674d001ee7405017fcb27010202f0000030001000003002831300186a000927ffffc0a"
)


def test_codecs_come_from_each_sections_rtpmap() -> None:
    assert sdp_codecs(GP5_SDP) == {"video": "H264", "audio": "PCMA"}


def test_no_audio_section_and_static_payload_types() -> None:
    video_only = GP5_SDP.split("m=audio")[0]
    assert sdp_codecs(video_only) == {"video": "H264", "audio": None}
    static = "v=0\r\nm=video 0 RTP/AVP 96\r\na=rtpmap:96 H265/90000\r\nm=audio 0 RTP/AVP 0\r\n"
    assert sdp_codecs(static) == {"video": "H265", "audio": "PCMU"}
    aac = "m=audio 0 RTP/AVP 97\na=rtpmap:97 mpeg4-generic/16000/1\n"
    assert sdp_codecs(aac)["audio"] == "AAC"


def test_the_gp5_sps_gives_size_and_fps() -> None:
    assert sps_info(GP5_MAIN_SPS) == {"width": 1920, "height": 1080, "fps": 20}
    assert sps_info(GP5_SUB_SPS) == {"width": 640, "height": 360, "fps": 20}


def test_an_sps_without_vui_has_no_fps() -> None:
    # go2rtc's placeholder SPS: 128x96 baseline, no VUI.
    assert sps_info(bytes.fromhex("6742000af841a2")) == {"width": 128, "height": 96}


def test_not_an_sps_is_rejected() -> None:
    with pytest.raises(ValueError):
        sps_info(bytes.fromhex("68ce3880"))  # a PPS


def test_sps_is_found_alone_or_in_a_stap_a() -> None:
    assert sps_from_rtp(GP5_SUB_SPS) == GP5_SUB_SPS
    pps = bytes.fromhex("68ce3880")
    stap = b"\x18" + len(GP5_SUB_SPS).to_bytes(2, "big") + GP5_SUB_SPS + b"\x00\x04" + pps
    assert sps_from_rtp(stap) == GP5_SUB_SPS
    assert sps_from_rtp(b"\x18\x00\x04" + pps) is None
    assert sps_from_rtp(b"\x65\x88") is None  # an IDR slice
    assert sps_from_rtp(b"") is None

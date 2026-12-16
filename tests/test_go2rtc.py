from driver_camera.go2rtc import cameras_from_streams, describe_status


def test_a_camera_needs_both_main_and_sub_streams() -> None:
    names = ["ws01_main", "ws01_sub", "gp5_main", "gp5_sub", "lonely_main", "other_sub"]
    assert cameras_from_streams(names) == ["gp5", "ws01"]


def test_describe_status_reads_the_rtsp_status_line() -> None:
    assert describe_status(b"RTSP/1.0 200 OK\r\nCseq: 1\r\n\r\n") == 200
    assert describe_status(b"RTSP/1.0 404 Not Found\r\n") == 404
    assert describe_status(b"HTTP/1.1 200 OK\r\n") is None
    assert describe_status(b"") is None

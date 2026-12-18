import json
from driver_camera import driver, watchdog
from driver_camera.go2rtc import video_counter


def stream(pid: int | None, video: int | None = None) -> dict:
    if pid is None:
        return {"producers": [{"url": "rtsp://cam/main"}], "consumers": []}
    rx = [{"codec": {"codec_type": "audio"}, "bytes": 999}]
    if video is not None:
        rx.append({"codec": {"codec_type": "video"}, "bytes": video})
    return {"producers": [{"id": pid, "receivers": rx}]}


def test_video_counter_reads_the_active_producers_video_bytes() -> None:
    assert video_counter(stream(7, 100)) == (7, 100)
    assert video_counter(stream(None)) is None  # idle producer
    assert video_counter(stream(7)) is None  # no video receiver yet
    assert video_counter({}) is None


def test_two_polls_without_new_video_is_a_stall() -> None:
    w = watchdog.StallWatch()
    assert w.update({"a": stream(1, 100)}) == (set(), {"a"})
    assert w.update({"a": stream(1, 100)}) == (set(), {"a"})
    assert w.update({"a": stream(1, 100)}) == ({"a"}, set())
    assert w.update({"a": stream(1, 101)}) == (set(), {"a"})  # video back


def test_a_new_producer_or_no_producer_is_never_stalled() -> None:
    w = watchdog.StallWatch()
    w.update({"a": stream(1, 100)})
    w.update({"a": stream(1, 100)})
    assert w.update({"a": stream(2, 100)}) == (set(), {"a"})  # reconnected: fresh count
    w.update({"a": stream(2, 100)})
    assert w.update({"a": stream(None)}) == (set(), set())


def test_restarts_are_rate_limited_and_give_up_after_three() -> None:
    r = watchdog.Restarter(min_interval_s=600, max_tries=3)
    s = {"a"}
    assert r.should_restart(set(), {"a"}, 0) is False
    assert r.should_restart(s, set(), 0) is True
    assert r.should_restart(s, set(), 599) is False
    assert r.should_restart(s, set(), 600) is True
    assert r.should_restart(s, set(), 1200) is True
    assert r.should_restart(s, set(), 9999) is False  # gave up
    assert r.should_restart(set(), set(), 10000) is False  # no producer: not "video back"
    assert r.should_restart(s, set(), 10600) is False
    assert r.should_restart(set(), {"a"}, 10700) is False  # video back resets
    assert r.should_restart(s, set(), 10800) is True


class FakeOut:
    def __init__(self) -> None:
        self.sent: dict[str, str] = {}

    def publish(self, topic: str, payload: str) -> None:
        self.sent[topic] = payload

    def clear(self, topic: str) -> None:
        self.sent.pop(topic, None)


class Cfg:
    class go2rtc:  # noqa: N801
        api_socket, rtsp_host, rtsp_port, rtsp_username, rtsp_password = "s", "h", 1, "u", None


def test_poll_marks_a_stalled_camera_unreachable_and_restarts_go2rtc(monkeypatch) -> None:
    feed = {"ws01_main": stream(1, 100), "ws01_sub": stream(2, 50)}
    restarts: list[str] = []
    monkeypatch.setattr(driver.go2rtc, "get_streams", lambda _s: dict(feed))
    monkeypatch.setattr(driver.go2rtc, "probe", lambda *a: True)
    monkeypatch.setattr(driver.go2rtc, "restart", restarts.append)
    monkeypatch.setattr(driver.stream_format, "probe_format", lambda *a: None)
    out = FakeOut()
    b = driver.Bridge({}, out)
    w, r = watchdog.StallWatch(), watchdog.Restarter()
    topic = "renewvan/entity/camera/ws01/reachable"
    for i in range(3):
        feed["ws01_sub"] = stream(2, 50 + i)  # sub flows, main is stuck
        driver.poll(b, Cfg, None, w, r)
    assert out.sent[topic] == "false"
    assert restarts == ["s"]
    feed["ws01_main"] = stream(9, 10)  # go2rtc reconnected
    driver.poll(b, Cfg, None, w, r)
    assert out.sent[topic] == "true"
    assert restarts == ["s"]


def test_formats_are_read_once_while_reachable_and_deleted_when_not(monkeypatch) -> None:
    up = {"v": True}
    reads: list[str] = []
    fmt = {"video": "H264", "width": 640, "height": 360, "audio": None}
    monkeypatch.setattr(driver.go2rtc, "get_streams", lambda _s: {"gp5_main": {}, "gp5_sub": {}})
    monkeypatch.setattr(driver.go2rtc, "probe", lambda *a: up["v"])
    monkeypatch.setattr(driver.stream_format, "probe_format", lambda *a: reads.append(a[2]) or fmt)
    out = FakeOut()
    b = driver.Bridge({}, out)
    topic = "renewvan/entity/camera/gp5/stream_sub_format"
    driver.poll(b, Cfg)
    driver.poll(b, Cfg)
    assert reads == ["gp5_main", "gp5_sub"]
    assert json.loads(out.sent[topic]) == fmt
    up["v"] = False
    driver.poll(b, Cfg)
    assert topic not in out.sent
    assert "renewvan/entity/camera/gp5/stream_main_format" not in out.sent

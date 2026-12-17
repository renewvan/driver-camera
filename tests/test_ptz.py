import pytest

from driver_camera.ptz import PtzWorker
from tests.test_bridge import FakeOut, bridge

T = "renewvan/entity/camera/gp5"


class FakeApi:
    def __init__(self, moving: list[bool]) -> None:
        self.moving = moving  # one `moving` per GET, the last repeats
        self.posts: list[dict] = []
        self.fail = False

    def get(self) -> dict:
        if self.fail:
            raise OSError("401")
        moving = self.moving.pop(0) if len(self.moving) > 1 else self.moving[0]
        return {
            "pan_deg": 10,
            "tilt_deg": 20,
            "pan_max_deg": 355,
            "tilt_max_deg": 85,
            "moving": moving,
        }

    def post(self, body: dict) -> None:
        self.posts.append(body)


def worker(moving: list[bool], reachable: bool = True) -> tuple[PtzWorker, FakeApi, FakeOut]:
    b, out = bridge()
    b.set("gp5", "reachable", reachable)
    api = FakeApi(moving)
    w = PtzWorker("gp5", api, b, sleep=lambda _s: None)
    w.refresh()  # learns the limits
    out.sent.clear()
    return w, api, out


def test_refresh_publishes_the_read_back_position() -> None:
    b, out = bridge()
    PtzWorker("gp5", FakeApi([False]), b).refresh()
    assert (f"{T}/pan_deg", 10) in out.sent
    assert (f"{T}/tilt_max_deg", 85) in out.sent


@pytest.mark.parametrize(
    ("suffix", "payload", "sent"),
    [
        ("pan_deg/set", "400", {"pan_deg": 355}),
        ("tilt_deg/set", "-5", {"tilt_deg": 0}),
        ("pan_deg/set", "90.4", {"pan_deg": 90}),
        ("home/set", "true", {"home": True}),
    ],
)
def test_commands_are_clamped_and_sent(suffix: str, payload: str, sent: dict) -> None:
    w, api, _ = worker([False])
    w.command(suffix, payload)
    w.drain()
    assert api.posts == [sent]


@pytest.mark.parametrize(
    ("suffix", "payload"),
    [
        ("pan_deg/set", '"90"'),
        ("pan_deg/set", "true"),
        ("pan_deg/set", "nope"),
        ("home/set", "false"),
    ],
)
def test_bad_payloads_are_dropped(suffix: str, payload: str) -> None:
    w, api, _ = worker([False])
    w.command(suffix, payload)
    w.drain()
    assert api.posts == []


def test_commands_are_dropped_while_unreachable_or_before_the_limits_are_known() -> None:
    w, api, _ = worker([False], reachable=False)
    w.command("pan_deg/set", "90")
    b, _ = bridge()
    b.set("gp5", "reachable", True)
    fresh = PtzWorker("gp5", api, b, sleep=lambda _s: None)
    fresh.command("pan_deg/set", "90")
    w.drain()
    fresh.drain()
    assert api.posts == []


def test_while_moving_only_the_latest_command_is_sent_once_it_stops() -> None:
    w, api, out = worker([True, True, False])
    w.command("pan_deg/set", "90")
    w.command("tilt_deg/set", "30")
    w.command("pan_deg/set", "120")
    w.drain()
    assert api.posts == [{"pan_deg": 120, "tilt_deg": 30}]
    w.command("pan_deg/set", "1")
    w.command("home/set", "true")
    w.drain()
    assert api.posts[-1] == {"home": True}


def test_a_failed_read_drops_the_pending_command() -> None:
    w, api, _ = worker([False])
    w.command("pan_deg/set", "90")
    api.fail = True
    w.drain()
    api.fail = False
    w.drain()
    assert api.posts == []

import json

from driver_camera.driver import Bridge

P = "renewvan/driver/camera/raw/frigate"


class FakeOut:
    def __init__(self) -> None:
        self.sent: list[tuple[str, object]] = []

    def publish(self, topic: str, payload: str) -> None:
        self.sent.append((topic, json.loads(payload)))

    def clear(self, topic: str) -> None:
        self.sent.append((topic, None))


def bridge() -> tuple[Bridge, FakeOut]:
    out = FakeOut()
    b = Bridge({"ws01": "Rear camera"}, out)
    b.add_camera("ws01")
    b.add_camera("gp5")
    out.sent.clear()
    return b, out


def test_discovery_publishes_identity_and_names_the_driver() -> None:
    out = FakeOut()
    b = Bridge({"ws01": "Rear camera"}, out)
    b.add_camera("ws01")
    assert out.sent == [
        ("renewvan/entity/camera/ws01/driver", "camera"),
        ("renewvan/entity/camera/ws01/name", "Rear camera"),
        ("renewvan/entity/camera/ws01/stream_main", "ws01_main"),
        ("renewvan/entity/camera/ws01/stream_sub", "ws01_sub"),
    ]
    b.add_camera("ws01")  # rediscovery publishes nothing new
    assert len(out.sent) == 4


def test_values_publish_on_change_only_and_all_on_reconnect() -> None:
    b, out = bridge()
    b.set("ws01", "reachable", True)
    b.set("ws01", "reachable", True)
    b.set("ws01", "reachable", False)
    assert out.sent == [
        ("renewvan/entity/camera/ws01/reachable", True),
        ("renewvan/entity/camera/ws01/reachable", False),
    ]
    out.sent.clear()
    b.republish()
    assert ("renewvan/entity/camera/ws01/reachable", False) in out.sent
    assert ("renewvan/entity/camera/gp5/driver", "camera") in out.sent


def test_frigate_maps_onto_known_cameras_only() -> None:
    b, out = bridge()
    b.on_frigate_person(f"{P}/ws01/person", "1")
    b.on_frigate_motion(f"{P}/ws01/motion", "ON")
    b.on_frigate_person(f"{P}/driveway_zone/person", "1")
    assert out.sent == [
        ("renewvan/entity/camera/ws01/person", True),
        ("renewvan/entity/camera/ws01/motion", True),
    ]


def test_frigate_offline_clears_person_and_motion_but_keeps_the_detection() -> None:
    b, out = bridge()
    b.on_frigate_person(f"{P}/ws01/person", "1")
    b.on_frigate_event(
        f"{P}/events",
        json.dumps(
            {
                "after": {
                    "id": "e1",
                    "camera": "ws01",
                    "label": "person",
                    "start_time": 0,
                    "end_time": None,
                }
            }
        ),
    )
    out.sent.clear()
    b.on_frigate_available(f"{P}/available", "offline")
    assert out.sent == [("renewvan/entity/camera/ws01/person", None)]


def test_frigate_stopped_also_clears_person_and_motion() -> None:
    b, out = bridge()
    b.on_frigate_motion(f"{P}/ws01/motion", "ON")
    out.sent.clear()
    b.on_frigate_available(f"{P}/available", "online")
    assert out.sent == []
    b.on_frigate_available(f"{P}/available", "stopped")
    assert out.sent == [("renewvan/entity/camera/ws01/motion", None)]


def test_ip_and_model_come_with_discovery() -> None:
    out = FakeOut()
    b = Bridge({}, out, hosts={"gp5": "192.0.2.10"}, models={"gp5": "GP5"})
    b.add_camera("gp5")
    b.add_camera("ws01")
    assert ("renewvan/entity/camera/gp5/ip", "192.0.2.10") in out.sent
    assert ("renewvan/entity/camera/gp5/model", "GP5") in out.sent
    assert not [t for t, _ in out.sent if t.startswith("renewvan/entity/camera/ws01/ip")]


def test_frigate_detect_state_is_detecting_and_cleared_when_frigate_stops() -> None:
    b, out = bridge()
    b.on_frigate_detect(f"{P}/ws01/detect/state", "OFF")
    b.on_frigate_detect(f"{P}/nope/detect/state", "ON")
    assert out.sent == [("renewvan/entity/camera/ws01/detecting", False)]
    out.sent.clear()
    b.on_frigate_available(f"{P}/available", "offline")
    assert out.sent == [("renewvan/entity/camera/ws01/detecting", None)]

import json

from driver_camera.frigate import detection_from_event, motion_from_state, person_from_count


def event(**after) -> str:
    base = {
        "id": "1718000000.1-abc",
        "camera": "ws01",
        "label": "person",
        "start_time": 1718000000.5,
        "end_time": None,
        "false_positive": False,
        "has_snapshot": True,
        "has_clip": False,
    }
    return json.dumps({"type": "new", "before": {}, "after": {**base, **after}})


def test_person_event_becomes_a_detection() -> None:
    cam, det = detection_from_event(event())
    assert cam == "ws01"
    assert det == {
        "id": "1718000000.1-abc",
        "label": "person",
        "started_at": "2024-06-10T06:13:20+00:00",
        "ended_at": None,
        "snapshot": "/frigate/api/events/1718000000.1-abc/snapshot.jpg",
        "clip": "/frigate/api/events/1718000000.1-abc/clip.mp4",
    }


def test_ended_event_carries_its_end() -> None:
    _, det = detection_from_event(event(end_time=1718000060.0))
    assert det["ended_at"] == "2024-06-10T06:14:20+00:00"


def test_a_person_frigate_will_not_keep_is_not_a_detection_yet() -> None:
    # Never moved: Frigate saves no snapshot or clip and deletes the event at its next cleanup.
    assert detection_from_event(event(has_snapshot=False, has_clip=False)) is None
    # Kept once either turns true, on the first update that says so.
    assert detection_from_event(event(has_snapshot=False, has_clip=True)) is not None


def test_other_labels_false_positives_and_junk_are_ignored() -> None:
    assert detection_from_event(event(label="car")) is None
    assert detection_from_event(event(false_positive=True)) is None
    assert detection_from_event("not json") is None
    assert detection_from_event(json.dumps({"type": "new"})) is None


def test_person_count_and_motion_state() -> None:
    assert person_from_count("2") is True
    assert person_from_count("0") is False
    assert person_from_count("x") is None
    assert motion_from_state("ON") is True
    assert motion_from_state("OFF") is False
    assert motion_from_state("?") is None

"""The Renewvan bus topic kinds (hub ADR 0039): entity instances under
renewvan/entity/<entity>/<id>/<property>, this Driver's own topics (info,
health and its LWT) under renewvan/driver/<key>/.
"""

from driver_camera.driver import DRIVER_KEY, _topic
from driver_camera.publisher import HEALTH_TOPIC, INFO_TOPIC


def test_entity_instances_are_published_under_renewvan_entity() -> None:
    assert _topic("front", "level_pct") == "renewvan/entity/camera/front/level_pct"


def test_driver_info_and_health_are_under_renewvan_driver_key() -> None:
    assert INFO_TOPIC == f"renewvan/driver/{DRIVER_KEY}/info"
    assert HEALTH_TOPIC == f"renewvan/driver/{DRIVER_KEY}/health"

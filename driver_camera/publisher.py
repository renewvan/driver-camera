"""Persistent MQTT connection with LWT and a retained-topic publish helper.

Shared boilerplate across every renewvan/driver-* repo (see
driver-tank/driver_tank/publisher.py): connect with retry/backoff, an LWT on a
health topic so downstream consumers can detect a dead device, and a
long-lived connection -- this device is the source of truth, not a
re-publisher.
"""

from __future__ import annotations

import logging
from typing import Callable

import paho.mqtt.client as mqtt

from driver_camera.config import MqttConfig

logger = logging.getLogger(__name__)

# A Driver's own topics live under renewvan/driver/<key>/ (hub ADR 0039).
HEALTH_TOPIC = "renewvan/driver/camera/health"
INFO_TOPIC = "renewvan/driver/camera/info"


class Publisher:
    def __init__(
        self,
        config: MqttConfig,
        info_payload: str,
        on_connected: Callable[[], None] = lambda: None,
    ) -> None:
        self._config = config
        self._info_payload = info_payload
        # Runs after info and `online` on every (re)connect: the driver republishes its entities.
        self._on_connected = on_connected
        self._client = mqtt.Client(client_id=config.client_id, clean_session=False)
        if config.username:
            self._client.username_pw_set(config.username, config.password)
        self._client.will_set(HEALTH_TOPIC, payload="offline", qos=1, retain=True)
        self._client.reconnect_delay_set(
            min_delay=config.reconnect_min_delay, max_delay=config.reconnect_max_delay
        )
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_message = self._on_message
        # Topic filter (wildcards allowed) -> (callback(topic, payload), qos, accepts retained).
        self._subscriptions: dict[str, tuple[Callable[[str, str], None], int, bool]] = {}

    def _on_connect(self, client, userdata, flags, rc):  # noqa: ANN001
        if rc == 0:
            logger.info("Connected to MQTT broker %s:%s", self._config.host, self._config.port)
            # Info first, so a consumer that sees `online` always already has it.
            # Retained and never cleared: "offline, last seen vX" depends on it.
            client.publish(INFO_TOPIC, payload=self._info_payload, qos=1, retain=True)
            client.publish(HEALTH_TOPIC, payload="online", qos=1, retain=True)
            for topic, (_, qos, _) in self._subscriptions.items():
                client.subscribe(topic, qos=qos)
            self._on_connected()
        else:
            logger.error("MQTT connect failed with rc=%s", rc)

    def _on_disconnect(self, client, userdata, rc):  # noqa: ANN001
        if rc != 0:
            logger.warning("Unexpected MQTT disconnect (rc=%s); paho will auto-reconnect", rc)

    def _on_message(self, client, userdata, msg):  # noqa: ANN001
        topic = msg.topic
        payload = msg.payload.decode("utf-8", errors="replace")
        for topic_filter, (callback, _, retained) in list(self._subscriptions.items()):
            if mqtt.topic_matches_sub(topic_filter, topic) and (retained or not msg.retain):
                try:
                    callback(topic, payload)
                except Exception:
                    logger.exception(f"Error handling message on topic {topic}")

    def connect(self) -> None:
        self._client.connect(self._config.host, self._config.port)
        self._client.loop_start()

    def publish(self, topic: str, payload: str) -> None:
        self._client.publish(topic, payload=payload, qos=1, retain=True)

    def clear(self, topic: str) -> None:
        """Delete a retained topic (an absent optional property)."""
        self._client.publish(topic, payload=None, qos=1, retain=True)

    def subscribe(
        self,
        topic: str,
        callback: Callable[[str, str], None],
        qos: int = 1,
        retained: bool = True,
    ) -> None:
        self._subscriptions[topic] = (callback, qos, retained)
        self._client.subscribe(topic, qos=qos)
        logger.info(f"Subscribed to {topic}")

    def disconnect(self) -> None:
        self._client.publish(HEALTH_TOPIC, payload="offline", qos=1, retain=True)
        self._client.loop_stop()
        self._client.disconnect()

"""The live stream of the Typhur cloud: AWS IoT over MQTT with the account's client certificate.

paho-mqtt runs in its own thread; every result goes to the Home Assistant loop.
"""

from __future__ import annotations

from collections.abc import Callable
import json
import logging
import ssl
import time
from typing import Any

import paho.mqtt.client as mqtt

from homeassistant.core import HomeAssistant

from .api import topic_candidates

_LOGGER = logging.getLogger(__name__)


class CloudStream:
    """One connection for all thermometers of an account."""

    def __init__(self, hass: HomeAssistant, *, client_id: str, broker: str, port: int, cert_file: str,
                 key_file: str, devices: list[dict[str, Any]], known_topics: dict[str, str],
                 on_status: Callable[[str, dict[str, Any]], None], on_topic: Callable[[str, str], None]) -> None:
        self.hass = hass
        self._client_id = client_id
        self._broker = broker
        self._port = port
        self._cert = cert_file
        self._key = key_file
        self._devices = {str(d["deviceId"]): d for d in devices}
        self._known = dict(known_topics)
        self._idx: dict[str, int] = {}
        self._pending: dict[int, str] = {}
        self._current: dict[str, str] = {}
        self._on_status = on_status
        self._on_topic = on_topic
        self._client: mqtt.Client | None = None
        self._connected_at = 0.0
        self.connected = False

    def _ssl(self) -> ssl.SSLContext:
        ctx = ssl.create_default_context()
        ctx.load_cert_chain(self._cert, self._key)
        return ctx

    async def async_start(self) -> None:
        ctx = await self.hass.async_add_executor_job(self._ssl)
        try:
            client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=self._client_id)
        except AttributeError:  # paho-mqtt 1.x
            client = mqtt.Client(client_id=self._client_id)
        client.tls_set_context(ctx)
        # paho doubles the wait between tries: 5 s up to 15 min, so a broken setup never hammers Typhur
        client.reconnect_delay_set(min_delay=5, max_delay=900)
        client.on_connect = self._connect
        client.on_disconnect = self._disconnect
        client.on_subscribe = self._subscribed
        client.on_message = self._message
        self._client = client
        await self.hass.async_add_executor_job(client.connect_async, self._broker, self._port, 60)
        client.loop_start()

    async def async_stop(self) -> None:
        if (client := self._client) is None:
            return
        self._client = None
        await self.hass.async_add_executor_job(self._stop, client)

    @staticmethod
    def _stop(client: mqtt.Client) -> None:
        client.disconnect()
        client.loop_stop()

    # ---- paho callbacks (paho thread) ----
    def _topic(self, dev_id: str) -> str:
        cands = topic_candidates(self._devices[dev_id], self._known.get(dev_id))
        return cands[self._idx.get(dev_id, 0) % len(cands)]

    def _connect(self, client, _userdata, _flags, reason, _props=None) -> None:
        if getattr(reason, "is_failure", False) or (isinstance(reason, int) and reason != 0):
            _LOGGER.warning("Typhur cloud: connection refused (%s)", reason)
            return
        self.connected = True
        self._connected_at = time.monotonic()
        self._pending = {}
        for dev_id in self._devices:
            topic = self._topic(dev_id)
            self._current[dev_id] = topic
            _res, mid = client.subscribe(topic)
            if mid is not None:
                self._pending[mid] = dev_id
            _LOGGER.debug("Typhur cloud: subscribe %s", topic)

    def _subscribed(self, _client, _userdata, mid, reasons=None, _props=None) -> None:
        dev_id = self._pending.pop(mid, None)
        if dev_id is None:
            return
        first = reasons[0] if isinstance(reasons, (list, tuple)) and reasons else None
        if getattr(first, "is_failure", False):
            _LOGGER.warning("Typhur cloud: subscribe refused for %s", dev_id)
            return
        self._found(dev_id, self._current.get(dev_id))

    def _found(self, dev_id: str, topic: str | None) -> None:
        if topic and self._known.get(dev_id) != topic:
            self._known[dev_id] = topic
            self.hass.loop.call_soon_threadsafe(self._on_topic, dev_id, topic)

    def _disconnect(self, _client, _userdata, *args) -> None:
        self.connected = False
        uptime = time.monotonic() - self._connected_at
        # Dropped right after connect: AWS IoT refused a topic. Try the next one for each device without SUBACK.
        if uptime < 30 and self._pending:
            for dev_id in set(self._pending.values()):
                self._idx[dev_id] = self._idx.get(dev_id, 0) + 1
                _LOGGER.info("Typhur cloud: topic %s refused, next try %s", self._current.get(dev_id), self._topic(dev_id))
            self._pending = {}
        else:
            _LOGGER.debug("Typhur cloud: disconnected after %.0f s", uptime)

    def _message(self, _client, _userdata, msg) -> None:
        try:
            data = json.loads(msg.payload)
        except (TypeError, ValueError):
            return
        if not isinstance(data, dict):
            return
        parts = msg.topic.split("/")
        dev_id = parts[2] if len(parts) >= 4 else str(data.get("deviceId", ""))
        if dev_id not in self._devices:
            return
        self._found(dev_id, msg.topic)
        self.hass.loop.call_soon_threadsafe(self._on_status, dev_id, data)

"""Encja „Ostatni udany import” Zakupów przez MQTT: fałszywy klient (bez brokera i sieci)."""

import asyncio
import json
from pathlib import Path

import pytest

from lidl import ha_mqtt
from lidl.history import History
from lidl.sync import LAST_ATTEMPT_KEY, LAST_ERROR_KEY, LAST_OK_KEY

STATE_TOPIC = "zakupy/last_ok/state"
ATTR_TOPIC = "zakupy/last_ok/attributes"
DISCOVERY_TOPIC = "homeassistant/sensor/zakupy_last_ok/config"


class FakeClient:
    def __init__(self) -> None:
        self.published: list[tuple[str, str, bool]] = []

    async def publish(self, topic: str, payload: str, retain: bool = False) -> None:
        self.published.append((topic, payload, retain))

    def payloads(self, topic: str) -> list[str]:
        return [p for t, p, _ in self.published if t == topic]


@pytest.fixture
def history(tmp_path: Path) -> History:
    return History(tmp_path / "h.db")


def _publish(history: History, client: FakeClient) -> None:
    publisher = ha_mqtt.Publisher(history, service=lambda: None)
    asyncio.run(publisher.publish_all(client))  # type: ignore[arg-type]


def test_discovery_and_none_before_first_success(history: History) -> None:
    client = FakeClient()
    _publish(history, client)
    config = json.loads(client.payloads(DISCOVERY_TOPIC)[0])
    assert config["unique_id"] == "zakupy_last_ok"
    assert config["default_entity_id"] == "sensor.zakupy_last_ok"
    assert config["name"] == "Ostatni udany import"
    assert config["device_class"] == "timestamp"
    assert config["state_topic"] == STATE_TOPIC
    assert config["json_attributes_topic"] == ATTR_TOPIC
    assert config["availability_topic"] == "zakupy/availability"
    assert config["device"]["identifiers"] == ["zakupy"]
    assert config["device"]["name"] == "Zakupy"
    assert config["device"]["manufacturer"] == "Zakupy"
    assert config["device"]["sw_version"]
    assert client.payloads(STATE_TOPIC) == ["None"]


def test_state_and_attributes_after_success(history: History) -> None:
    history.set_setting(LAST_OK_KEY, "2026-12-12T10:00:00+00:00")
    history.set_setting(LAST_ATTEMPT_KEY, "2026-12-12T11:00:00+00:00")
    history.set_setting(LAST_ERROR_KEY, "osoba-1: LidlPlusAuthError, osoba-2: LidlPlusCannotConnect")
    client = FakeClient()
    _publish(history, client)
    assert client.payloads(STATE_TOPIC) == ["2026-12-12T10:00:00+00:00"]
    assert json.loads(client.payloads(ATTR_TOPIC)[0]) == {
        "last_attempt": "2026-12-12T11:00:00+00:00",
        "last_error": "osoba-1: LidlPlusAuthError, osoba-2: LidlPlusCannotConnect",
    }


def test_empty_error_is_null_attribute(history: History) -> None:
    history.set_setting(LAST_OK_KEY, "2026-12-12T10:00:00+00:00")
    history.set_setting(LAST_ATTEMPT_KEY, "2026-12-12T10:00:00+00:00")
    history.set_setting(LAST_ERROR_KEY, "")
    client = FakeClient()
    _publish(history, client)
    assert json.loads(client.payloads(ATTR_TOPIC)[0])["last_error"] is None


def test_attributes_before_state_and_all_retained(history: History) -> None:
    client = FakeClient()
    _publish(history, client)
    topics = [t for t, _, _ in client.published]
    assert topics.index(ATTR_TOPIC) < topics.index(STATE_TOPIC)
    assert all(retain for _, _, retain in client.published)


def test_unchanged_values_are_not_republished(history: History) -> None:
    client = FakeClient()
    publisher = ha_mqtt.Publisher(history, service=lambda: None)
    asyncio.run(publisher.publish_all(client))  # type: ignore[arg-type]
    first = len(client.published)
    asyncio.run(publisher.publish_all(client))  # type: ignore[arg-type]
    assert len(client.published) == first


def test_run_survives_unexpected_error(
    history: History, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(ha_mqtt, "RECONNECT_DELAY_S", 0)
    calls: list[int] = []

    def service() -> dict[str, str]:
        calls.append(1)
        return {"host": "broker", "port": "nie-liczba"}

    async def scenario() -> None:
        task = asyncio.create_task(ha_mqtt.Publisher(history, service=service).run())
        while len(calls) < 2 and not task.done():
            await asyncio.sleep(0.01)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(asyncio.wait_for(scenario(), 5))
    assert len(calls) >= 2
    assert "ValueError" in caplog.text

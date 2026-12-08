"""Integration tests: config flow, action, sensor, AI fallback."""

from __future__ import annotations

import re
from unittest.mock import patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")

from homeassistant.config_entries import SOURCE_USER  # noqa: E402
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse  # noqa: E402
from homeassistant.data_entry_flow import FlowResultType  # noqa: E402
from homeassistant.exceptions import HomeAssistantError  # noqa: E402
from homeassistant.setup import async_setup_component  # noqa: E402
from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: E402

from custom_components.audit_maj.const import DOMAIN  # noqa: E402

AI_ENTITY = "ai_task.fake_ai"
OPTIONS = {
    "ai_task_entity": AI_ENTITY,
    "categories": ["system", "addons", "hacs", "firmware", "other"],
    "depth": "detailed",
    "persistent_notification": True,
}


def _seed_updates(hass: HomeAssistant) -> None:
    hass.states.async_set(
        "update.controller_firmware",
        "on",
        {"installed_version": "1.60", "latest_version": "1.70.0", "device_class": "firmware",
         "friendly_name": "Contrôleur Z-Wave"},
    )
    hass.states.async_set(
        "update.nas_drive",
        "on",
        {"installed_version": "3.2.1", "latest_version": "3.2.2", "title": "Synology Drive"},
    )
    hass.states.async_set(
        "update.up_to_date", "off", {"installed_version": "1.0", "latest_version": "1.0"}
    )
    hass.states.async_set(AI_ENTITY, "unknown")


def _register_ai(hass: HomeAssistant, calls: list, fail: bool = False) -> None:
    async def _generate(call: ServiceCall):
        calls.append(call.data)
        if fail:
            raise HomeAssistantError("503 overloaded")
        return {"conversation_id": "x", "data": "### 🔴 Prudence\n- **Contrôleur Z-Wave** : flash."}

    hass.services.async_register(
        "ai_task", "generate_data", _generate, supports_response=SupportsResponse.ONLY
    )


def _report_sensor(hass: HomeAssistant):
    return next(
        s for s in hass.states.async_all("sensor")
        if s.entity_id.startswith("sensor.audit_maj") and s.attributes.get("device_class") != "enum"
    )


def _status_sensor(hass: HomeAssistant):
    return next(
        s for s in hass.states.async_all("sensor")
        if s.entity_id.startswith("sensor.audit_maj") and s.attributes.get("device_class") == "enum"
    )


async def _setup(hass: HomeAssistant) -> MockConfigEntry:
    assert await async_setup_component(hass, "persistent_notification", {})
    entry = MockConfigEntry(domain=DOMAIN, title="Audit MAJ", data={}, options=OPTIONS)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_config_flow(hass: HomeAssistant) -> None:
    """The user step creates an entry with the options."""
    hass.states.async_set(AI_ENTITY, "unknown")
    with patch("custom_components.audit_maj.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        assert result["type"] is FlowResultType.FORM
        result = await hass.config_entries.flow.async_configure(result["flow_id"], OPTIONS)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"] == OPTIONS


async def test_action_with_ai(hass: HomeAssistant) -> None:
    """The action returns a report with the AI body and the local sections."""
    _seed_updates(hass)
    calls: list = []
    _register_ai(hass, calls)
    await _setup(hass)

    response = await hass.services.async_call(
        DOMAIN, "analyser", {}, blocking=True, return_response=True
    )
    assert response["total"] == 2
    assert response["significant"] == 1
    assert response["ai_used"] is True
    report = response["report"]
    assert "2 MAJ en attente" in report
    assert "### 🔴 Prudence" in report
    # The AI writes the 🟢 list itself: no local copy of it.
    assert "### 🟢 Sans risque notable\nSynology Drive" not in report
    assert "Appareils indisponibles pendant le flash : Contrôleur Z-Wave" in report

    # Every update is sent to the AI, the significant ones first.
    assert len(calls) == 1
    assert calls[0]["entity_id"] == AI_ENTITY
    instructions = calls[0]["instructions"]
    assert instructions.index("Contrôleur Z-Wave (1.60 → 1.70.0)") < instructions.index(
        "Synology Drive (3.2.1 → 3.2.2)"
    )

    sensor = _report_sensor(hass)
    assert sensor.state == "1"
    assert sensor.attributes["report"] == report
    status = _status_sensor(hass)
    assert status.state == "ok"
    assert status.attributes["reason"] is None
    assert status.attributes["last_success"] == status.attributes["last_run"] or status.attributes["last_success"]
    assert response["status"] == "ok"
    assert "audit_maj_report" in hass.data["persistent_notification"]
    # Date and time of the audit in the title.
    assert re.search(r"## Audit des MAJ – \d+ \w+ \d{4} à \d\d:\d\d", report)


async def test_ai_failure_falls_back(hass: HomeAssistant) -> None:
    """When the AI fails, a local report is still produced."""
    _seed_updates(hass)
    calls: list = []
    _register_ai(hass, calls, fail=True)
    await _setup(hass)

    with patch("custom_components.audit_maj.audit.asyncio.sleep"):
        response = await hass.services.async_call(
            DOMAIN, "analyser", {}, blocking=True, return_response=True
        )
    assert len(calls) == 3
    assert response["ai_used"] is False
    assert "503" in response["ai_error"]
    assert "Analyse IA indisponible" in response["report"]
    assert "**Contrôleur Z-Wave (1.60 → 1.70.0)**" in response["report"]
    assert "⚠️ IA non utilisée : 503 overloaded" in response["report"]
    assert response["status"] == "ai_failed"
    status = _status_sensor(hass)
    assert status.state == "ai_failed"
    assert "503" in status.attributes["reason"]
    assert status.attributes["last_success"] is None
    # The failure gets its own notification; no "good report" notification is made.
    notifications = hass.data["persistent_notification"]
    assert "audit_maj_failed" in notifications
    assert "audit_maj_report" not in notifications


async def test_status_error_when_audit_crashes(hass: HomeAssistant) -> None:
    """An unexpected error sets the status sensor to error, with the reason."""
    _seed_updates(hass)
    _register_ai(hass, [])
    await _setup(hass)
    with (
        patch(
            "custom_components.audit_maj.async_run_audit",
            side_effect=RuntimeError("boom"),
        ),
        pytest.raises(RuntimeError),
    ):
        await hass.services.async_call(
            DOMAIN, "analyser", {}, blocking=True, return_response=True
        )
    status = _status_sensor(hass)
    assert status.state == "error"
    assert status.attributes["reason"] == "boom"


async def test_category_filter(hass: HomeAssistant) -> None:
    """Categories limit the audit."""
    _seed_updates(hass)
    _register_ai(hass, [])
    await _setup(hass)
    response = await hass.services.async_call(
        DOMAIN, "analyser", {"categories": ["other"]}, blocking=True, return_response=True
    )
    assert response["total"] == 1
    assert response["significant"] == 0
    # The AI also describes updates without risk signals.
    assert response["ai_used"] is True


async def test_button_runs_audit(hass: HomeAssistant) -> None:
    """Pressing the button fills the sensor."""
    _seed_updates(hass)
    _register_ai(hass, [])
    await _setup(hass)
    button = next(s.entity_id for s in hass.states.async_all("button") if "audit_maj" in s.entity_id)
    await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    await hass.async_block_till_done()
    sensor = _report_sensor(hass)
    assert sensor.state == "1"

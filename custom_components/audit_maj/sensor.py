"""Sensor holding the last audit report."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AuditMajConfigEntry, AuditMajData
from .const import DOMAIN, STATUSES


def device_info(entry_id: str) -> DeviceInfo:
    """Return the service device shared by the entities."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry_id)},
        name="Audit MAJ",
        entry_type=DeviceEntryType.SERVICE,
    )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AuditMajConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensor."""
    async_add_entities(
        [LastReportSensor(entry.runtime_data), AuditStatusSensor(entry.runtime_data)]
    )


class LastReportSensor(SensorEntity):
    """Number of updates to look at, with the report in its attributes."""

    _attr_has_entity_name = True
    _attr_translation_key = "last_report"
    _attr_native_unit_of_measurement = "MAJ"
    # The report can be long: keep it out of the recorder.
    _unrecorded_attributes = frozenset({"report", "ai_error"})

    def __init__(self, data: AuditMajData) -> None:
        """Initialize."""
        self._data = data
        self._attr_unique_id = f"{data.entry.entry_id}_last_report"
        self._attr_device_info = device_info(data.entry.entry_id)

    async def async_added_to_hass(self) -> None:
        """Follow the audits."""
        self.async_on_remove(self._data.async_add_listener(self._handle_update))

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> int | None:
        """Return how many updates need a look."""
        result = self._data.last_result
        return result.significant_count if result else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the report and its context."""
        result = self._data.last_result
        if result is None:
            return None
        return {
            "generated_at": result.generated_at.isoformat(),
            "total": len(result.updates),
            "ai_used": result.ai_used,
            "ai_entity": result.ai_entity,
            "ai_error": result.ai_error,
            "report": result.report,
        }


class AuditStatusSensor(SensorEntity):
    """Outcome of the last audit: ok, ai_failed (local fallback) or error."""

    _attr_has_entity_name = True
    _attr_translation_key = "status"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATUSES

    def __init__(self, data: AuditMajData) -> None:
        """Initialize."""
        self._data = data
        self._attr_unique_id = f"{data.entry.entry_id}_status"
        self._attr_device_info = device_info(data.entry.entry_id)

    async def async_added_to_hass(self) -> None:
        """Follow the audits."""
        self.async_on_remove(self._data.async_add_listener(self._handle_update))

    @callback
    def _handle_update(self) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> str | None:
        """Return the outcome of the last audit."""
        return self._data.last_status

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return why it failed and when the audits ran."""
        data = self._data
        return {
            "reason": data.last_status_reason,
            "last_run": data.last_run.isoformat() if data.last_run else None,
            "last_success": data.last_success.isoformat() if data.last_success else None,
        }

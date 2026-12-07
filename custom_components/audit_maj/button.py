"""Button that starts an audit."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import AuditMajConfigEntry, AuditMajData
from .sensor import device_info


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AuditMajConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the button."""
    async_add_entities([RunAuditButton(entry.runtime_data)])


class RunAuditButton(ButtonEntity):
    """Start an audit in the background."""

    _attr_has_entity_name = True
    _attr_translation_key = "run_audit"

    def __init__(self, data: AuditMajData) -> None:
        """Initialize."""
        self._data = data
        self._attr_unique_id = f"{data.entry.entry_id}_run_audit"
        self._attr_device_info = device_info(data.entry.entry_id)

    async def async_press(self) -> None:
        """Run the audit without blocking the press."""
        self.hass.async_create_task(self._data.async_audit(self.hass), "audit_maj_button")

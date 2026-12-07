"""Diagnostics: what the last audit sent to the AI."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from . import AuditMajConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: AuditMajConfigEntry
) -> dict[str, Any]:
    """Return the options and the last audit, prompt included."""
    result = entry.runtime_data.last_result
    return {
        "options": dict(entry.options),
        "last_audit": None
        if result is None
        else {**result.as_response(), "prompt_sent_to_ai": result.prompt},
    }

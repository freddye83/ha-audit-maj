"""Audit MAJ: AI summary, in French, of the updates available in Home Assistant."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
import logging

import voluptuous as vol

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from .analysis import ALL_CATEGORIES
from .audit import AuditResult, async_run_audit
from .const import (
    ATTR_CATEGORIES,
    ATTR_DEPTH,
    ATTR_ENTITY_IDS,
    CONF_AI_TASK_ENTITY,
    CONF_CATEGORIES,
    CONF_DEPTH,
    CONF_NOTIFY,
    DEFAULT_AI_TASK_ENTITY,
    DEFAULT_DEPTH,
    DEFAULT_NOTIFY,
    DEPTH_DETAILED,
    DEPTH_QUICK,
    DOMAIN,
    NOTIFICATION_FAILED_ID,
    NOTIFICATION_ID,
    SERVICE_ANALYZE,
    STATUS_ERROR,
    STATUS_OK,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.BUTTON, Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

SERVICE_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CATEGORIES): vol.All(cv.ensure_list, [vol.In(ALL_CATEGORIES)]),
        vol.Optional(ATTR_ENTITY_IDS): cv.entity_ids,
        vol.Optional(ATTR_DEPTH): vol.In([DEPTH_QUICK, DEPTH_DETAILED]),
    }
)


@dataclass
class AuditMajData:
    """Runtime data of the config entry."""

    entry: ConfigEntry
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    last_result: AuditResult | None = None
    # Outcome of the last run, failed runs included.
    last_status: str | None = None
    last_status_reason: str | None = None
    last_run: datetime | None = None
    last_success: datetime | None = None
    _listeners: list[Callable[[], None]] = field(default_factory=list)

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call listener after each audit; return a remover."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    async def async_audit(
        self,
        hass: HomeAssistant,
        *,
        categories: list[str] | None = None,
        depth: str | None = None,
        entity_ids: list[str] | None = None,
    ) -> AuditResult:
        """Run an audit, or return the last one if an audit is running."""
        if self.lock.locked():
            if self.last_result is not None:
                return self.last_result
            raise HomeAssistantError("Un audit est déjà en cours")
        options = {**self.entry.data, **self.entry.options}
        async with self.lock:
            self.last_run = dt_util.now()
            try:
                result = await async_run_audit(
                    hass,
                    ai_entity=options.get(CONF_AI_TASK_ENTITY, DEFAULT_AI_TASK_ENTITY),
                    categories=categories or options.get(CONF_CATEGORIES, ALL_CATEGORIES),
                    depth=depth or options.get(CONF_DEPTH, DEFAULT_DEPTH),
                    entity_ids=entity_ids,
                )
            except Exception as err:
                _LOGGER.exception("Audit failed")
                self.last_status = STATUS_ERROR
                self.last_status_reason = str(err) or type(err).__name__
                if options.get(CONF_NOTIFY, DEFAULT_NOTIFY):
                    persistent_notification.async_create(
                        hass,
                        f"L'audit a échoué : {self.last_status_reason}\n\n"
                        "Le dernier rapport réussi est conservé dans sa propre notification.",
                        title=f"Audit des MAJ : échec ({self.last_run:%d/%m %H:%M})",
                        notification_id=NOTIFICATION_FAILED_ID,
                    )
                self._notify_listeners()
                raise
        self.last_result = result
        self.last_status = result.status
        self.last_status_reason = result.ai_error
        if result.status == STATUS_OK:
            self.last_success = result.generated_at
        if options.get(CONF_NOTIFY, DEFAULT_NOTIFY):
            if result.status == STATUS_OK:
                # A good report replaces the previous one and clears the failure notice.
                persistent_notification.async_create(
                    hass,
                    result.report,
                    title=f"Audit des MAJ ({len(result.updates)})",
                    notification_id=NOTIFICATION_ID,
                )
                persistent_notification.async_dismiss(hass, NOTIFICATION_FAILED_ID)
            else:
                # The AI failed: keep the last good report, show the local one apart.
                persistent_notification.async_create(
                    hass,
                    result.report,
                    title=(
                        f"Audit des MAJ : IA injoignable "
                        f"({result.generated_at:%d/%m %H:%M}, rapport local)"
                    ),
                    notification_id=NOTIFICATION_FAILED_ID,
                )
        self._notify_listeners()
        return result

    @callback
    def _notify_listeners(self) -> None:
        for listener in list(self._listeners):
            listener()


type AuditMajConfigEntry = ConfigEntry[AuditMajData]


def _get_data(hass: HomeAssistant) -> AuditMajData:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise HomeAssistantError("L'intégration Audit MAJ n'est pas chargée")
    return entries[0].runtime_data


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the action."""

    async def _handle_analyze(call: ServiceCall) -> ServiceResponse:
        # The audit reads the whole configuration: administrators only.
        if call.context.user_id:
            user = await hass.auth.async_get_user(call.context.user_id)
            if user is None or not user.is_admin:
                raise Unauthorized(context=call.context)
        result = await _get_data(hass).async_audit(
            hass,
            categories=call.data.get(ATTR_CATEGORIES),
            depth=call.data.get(ATTR_DEPTH),
            entity_ids=call.data.get(ATTR_ENTITY_IDS),
        )
        return result.as_response()

    hass.services.async_register(
        DOMAIN,
        SERVICE_ANALYZE,
        _handle_analyze,
        schema=SERVICE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: AuditMajConfigEntry) -> bool:
    """Set up Audit MAJ from a config entry."""
    entry.runtime_data = AuditMajData(entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def _async_reload(hass: HomeAssistant, entry: AuditMajConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: AuditMajConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

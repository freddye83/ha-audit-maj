"""Config and options flow for Audit MAJ."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers import selector

from .analysis import ALL_CATEGORIES
from .const import (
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
)


def _schema(hass, defaults: dict[str, Any]) -> vol.Schema:
    ai_default = defaults.get(CONF_AI_TASK_ENTITY)
    if ai_default is None:
        ai_default = (
            DEFAULT_AI_TASK_ENTITY
            if hass.states.get(DEFAULT_AI_TASK_ENTITY)
            else next((s.entity_id for s in hass.states.async_all("ai_task")), None)
        )
    ai_key = (
        vol.Required(CONF_AI_TASK_ENTITY, default=ai_default)
        if ai_default
        else vol.Required(CONF_AI_TASK_ENTITY)
    )
    return vol.Schema(
        {
            ai_key: selector.EntitySelector(selector.EntitySelectorConfig(domain="ai_task")),
            vol.Required(
                CONF_CATEGORIES, default=defaults.get(CONF_CATEGORIES, ALL_CATEGORIES)
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=ALL_CATEGORIES,
                    multiple=True,
                    translation_key="categories",
                    mode=selector.SelectSelectorMode.LIST,
                )
            ),
            vol.Required(
                CONF_DEPTH, default=defaults.get(CONF_DEPTH, DEFAULT_DEPTH)
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[DEPTH_QUICK, DEPTH_DETAILED],
                    translation_key="depth",
                    mode=selector.SelectSelectorMode.LIST,
                )
            ),
            vol.Required(
                CONF_NOTIFY, default=defaults.get(CONF_NOTIFY, DEFAULT_NOTIFY)
            ): selector.BooleanSelector(),
        }
    )


class AuditMajConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up Audit MAJ."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the AI Task entity and the options."""
        if user_input is not None:
            return self.async_create_entry(title="Audit MAJ", data={}, options=user_input)
        return self.async_show_form(step_id="user", data_schema=_schema(self.hass, {}))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return AuditMajOptionsFlow()


class AuditMajOptionsFlow(OptionsFlow):
    """Change the options."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the options form."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init", data_schema=_schema(self.hass, dict(self.config_entry.options))
        )

"""Run one audit: collect, pre-sort, ask the AI, assemble the report."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from .analysis import (
    KIND_CORE,
    UpdateInfo,
    assemble_report,
    check_requirements,
    core_changes_for,
    build_prompt,
    enforce_levels,
    extract_translations,
    fallback_body,
    notes_since,
    presort,
    report_footer,
    report_header,
)
from .collector import (
    async_collect_updates,
    async_fetch_intermediate_releases,
    async_fetch_release_notes,
    async_find_usages,
    async_system_versions,
    installed_domains,
)
from .const import AI_ATTEMPTS, AI_RETRY_DELAYS, DEPTH_DETAILED, STATUS_AI_FAILED, STATUS_OK

_LOGGER = logging.getLogger(__name__)

MONTHS_FR = (
    "janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre",
)


@dataclass
class AuditResult:
    """Outcome of one audit."""

    generated_at: datetime
    report: str
    updates: list[UpdateInfo]
    ai_used: bool
    ai_entity: str | None
    ai_error: str | None = None
    prompt: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def status(self) -> str:
        """Return 'ok', or 'ai_failed' when the report is the local fallback."""
        if self.ai_used or not self.updates:
            return STATUS_OK
        return STATUS_AI_FAILED

    @property
    def significant_count(self) -> int:
        """Return how many updates need a look."""
        return sum(1 for u in self.updates if u.significant)

    def as_response(self) -> dict[str, Any]:
        """Return the action response."""
        return {
            "generated_at": self.generated_at.isoformat(),
            "total": len(self.updates),
            "significant": self.significant_count,
            "status": self.status,
            "ai_used": self.ai_used,
            "ai_entity": self.ai_entity,
            "ai_error": self.ai_error,
            "report": self.report,
            "updates": [u.as_dict() for u in self.updates],
        }


def _date_fr(when: datetime) -> str:
    return f"{when.day} {MONTHS_FR[when.month - 1]} {when.year} à {when:%H:%M}"


async def _ask_ai(hass: HomeAssistant, entity_id: str, prompt: str) -> str:
    """Call ai_task.generate_data, retrying on temporary failures."""
    last_error: Exception | None = None
    for attempt in range(AI_ATTEMPTS):
        try:
            response = await hass.services.async_call(
                "ai_task",
                "generate_data",
                {
                    "task_name": "Audit des mises à jour",
                    "entity_id": entity_id,
                    "instructions": prompt,
                },
                blocking=True,
                return_response=True,
            )
        except Exception as err:  # noqa: BLE001 - quota, 503, timeout…
            last_error = err
            _LOGGER.warning("AI Task attempt %s failed: %s", attempt + 1, err)
            if attempt < len(AI_RETRY_DELAYS):
                await asyncio.sleep(AI_RETRY_DELAYS[attempt])
            continue
        data = (response or {}).get("data")
        if isinstance(data, str) and data.strip():
            return data.strip()
        last_error = HomeAssistantError("Réponse vide de l'IA")
    raise HomeAssistantError(str(last_error))


async def async_run_audit(
    hass: HomeAssistant,
    *,
    ai_entity: str | None,
    categories: list[str],
    depth: str,
    entity_ids: list[str] | None = None,
) -> AuditResult:
    """Run the whole audit and return its result."""
    now = dt_util.now()
    updates = [
        u for u in await async_collect_updates(hass, entity_ids) if u.category in categories
    ]

    if depth == DEPTH_DETAILED and updates:
        await async_fetch_release_notes(hass, updates)
        for update in updates:
            # Apps often return their whole changelog: keep the new versions only.
            update.release_notes = notes_since(update.release_notes, update.installed_version)
        # HA only gives the latest release's notes: read the skipped ones too.
        await async_fetch_intermediate_releases(hass, updates)
    for update in updates:
        presort(update)
    if depth == DEPTH_DETAILED:
        significant = [u for u in updates if u.significant]
        await async_find_usages(hass, significant, all_updates=updates)
        for update in significant:
            presort(update)

    # Checked after the pre-sort, which resets the local flags.
    system = async_system_versions(hass)
    domains = installed_domains(hass)
    for update in updates:
        check_requirements(update, system)
        if update.kind == KIND_CORE:
            update.relevant_changes, update.relevant_total = core_changes_for(
                update.release_notes, domains
            )
            if update.relevant_changes:
                touched = sorted({line.split(" : ", 1)[0] for line in update.relevant_changes})
                update.local_flags.append(
                    f"{len(update.relevant_changes)} changement(s) concernent tes intégrations : "
                    + ", ".join(touched)
                )

    header = report_header(updates, _date_fr(now))
    if not updates:
        return AuditResult(now, header, updates, False, ai_entity)

    prompt: str | None = None
    ai_error: str | None = None
    body: str
    if not ai_entity or hass.states.get(ai_entity) is None:
        ai_error = f"Entité AI Task introuvable : {ai_entity}"
        body = fallback_body(updates)
        ai_used = False
    else:
        prompt = build_prompt(updates, system=system)
        try:
            body = await _ask_ai(hass, ai_entity, prompt)
            ai_used = True
            # French versions of the quoted notes, then drop that section.
            body = extract_translations(body, updates)
            # Never trust the AI's 🟢 for updates with a local warning sign.
            body = enforce_levels(body, updates)
        except HomeAssistantError as err:
            ai_error = str(err)
            body = fallback_body(updates)
            ai_used = False

    if ai_error:
        header += f"\n\n⚠️ IA non utilisée : {ai_error}"
    # The AI writes the 🟢 list itself, with what each update brings.
    footer = report_footer(updates, include_minor=not ai_used)
    return AuditResult(
        generated_at=now,
        report=assemble_report(header, body, footer),
        updates=updates,
        ai_used=ai_used,
        ai_entity=ai_entity,
        ai_error=ai_error,
        prompt=prompt,
    )

"""Collect pending updates, release notes and configuration usages.

Everything here is read-only: it reads states, registries and stored
configuration, and asks update entities for their release notes, as the
Home Assistant frontend does.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from homeassistant.components.update import UpdateDeviceClass, UpdateEntityFeature
from homeassistant.const import STATE_ON, __version__ as HA_VERSION
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.loader import async_get_custom_components

from .analysis import (
    KIND_ADDON,
    KIND_CORE,
    KIND_FIRMWARE,
    KIND_HACS_INTEGRATION,
    KIND_HACS_OTHER,
    KIND_OS,
    KIND_OTHER,
    KIND_SUPERVISOR,
    UpdateInfo,
    find_entity_refs,
    merge_releases,
    parse_version,
)
from .const import RELEASE_NOTES_TIMEOUT

_LOGGER = logging.getLogger(__name__)

HACS_PLATFORMS = {"hacs", "marketplace"}
MAX_ENTITIES_PER_INTEGRATION = 150
MAX_USAGES_PER_UPDATE = 15
MAX_ENTITIES_IN_PROMPT = 30
GITHUB_RELEASES_URL = "https://api.github.com/repos/{repo}/releases?per_page=50"
# Where the HA system publishes its release notes, when the update entity has none.
SYSTEM_REPOS = {
    KIND_CORE: "home-assistant/core",
    KIND_OS: "home-assistant/operating-system",
    KIND_SUPERVISOR: "home-assistant/supervisor",
}
_GITHUB_REPO_RE = re.compile(r"github\.com/([^/\s]+)/([^/\s#?]+)", re.IGNORECASE)


def _repo_key(url: str | None) -> str | None:
    """Return 'owner/repo' in lower case from a GitHub URL."""
    if not url:
        return None
    match = _GITHUB_REPO_RE.search(url)
    if not match:
        return None
    repo = match.group(2).removesuffix(".git")
    return f"{match.group(1)}/{repo}".lower()


async def _custom_integration_repos(hass: HomeAssistant) -> dict[str, str]:
    """Map 'owner/repo' to the domain of each installed custom integration."""
    repos: dict[str, str] = {}
    try:
        custom = await async_get_custom_components(hass)
    except Exception:  # noqa: BLE001 - never fail the audit on this
        _LOGGER.debug("Could not list custom integrations", exc_info=True)
        return repos
    for domain, integration in custom.items():
        for url in (integration.documentation, integration.issue_tracker):
            if key := _repo_key(url):
                repos.setdefault(key, domain)
    return repos


def _update_component(hass: HomeAssistant) -> Any:
    """Return the update EntityComponent."""
    try:
        from homeassistant.components.update.const import DATA_COMPONENT  # noqa: PLC0415

        return hass.data.get(DATA_COMPONENT)
    except ImportError:
        return hass.data.get("update")


def _kind(
    state_entity_id: str,
    attributes: dict[str, Any],
    platform: str | None,
    integration_domain: str | None,
) -> str:
    """Return the kind of an update entity."""
    if attributes.get("device_class") == UpdateDeviceClass.FIRMWARE:
        return KIND_FIRMWARE
    if platform == "hassio":
        if "home_assistant_core" in state_entity_id:
            return KIND_CORE
        if "operating_system" in state_entity_id:
            return KIND_OS
        if "supervisor" in state_entity_id:
            return KIND_SUPERVISOR
        return KIND_ADDON
    if platform in HACS_PLATFORMS:
        return KIND_HACS_INTEGRATION if integration_domain else KIND_HACS_OTHER
    return KIND_OTHER


async def async_collect_updates(
    hass: HomeAssistant, entity_ids: list[str] | None = None
) -> list[UpdateInfo]:
    """Return the pending updates, without release notes."""
    registry = er.async_get(hass)
    repos = await _custom_integration_repos(hass)
    updates: list[UpdateInfo] = []

    for state in hass.states.async_all("update"):
        if state.state != STATE_ON:
            continue
        if entity_ids and state.entity_id not in entity_ids:
            continue
        attrs = dict(state.attributes)
        entry = registry.async_get(state.entity_id)
        platform = entry.platform if entry else None
        release_url = attrs.get("release_url")
        domain = repos.get(_repo_key(release_url) or "") if platform in HACS_PLATFORMS else None
        updates.append(
            UpdateInfo(
                entity_id=state.entity_id,
                title=attrs.get("title") or attrs.get("friendly_name") or state.entity_id,
                installed_version=attrs.get("installed_version"),
                latest_version=attrs.get("latest_version"),
                kind=_kind(state.entity_id, attrs, platform, domain),
                release_url=release_url,
                release_summary=attrs.get("release_summary"),
                integration_domain=domain,
            )
        )
    updates.sort(key=lambda u: (u.kind, u.name.lower()))
    return updates


async def async_fetch_release_notes(hass: HomeAssistant, updates: list[UpdateInfo]) -> None:
    """Fill release_notes, as the frontend's update dialog does."""
    component = _update_component(hass)
    if component is None:
        return

    async def _one(update: UpdateInfo) -> None:
        entity = component.get_entity(update.entity_id)
        if entity is None or UpdateEntityFeature.RELEASE_NOTES not in entity.supported_features:
            return
        try:
            update.release_notes = await asyncio.wait_for(
                entity.async_release_notes(), RELEASE_NOTES_TIMEOUT
            )
        except Exception:  # noqa: BLE001 - one source failing must not stop the audit
            _LOGGER.debug("No release notes for %s", update.entity_id, exc_info=True)

    # A few at a time: each call may reach GitHub or the Supervisor.
    semaphore = asyncio.Semaphore(4)

    async def _limited(update: UpdateInfo) -> None:
        async with semaphore:
            await _one(update)

    await asyncio.gather(*(_limited(u) for u in updates))


def async_system_versions(hass: HomeAssistant) -> dict[str, str]:
    """Return the installed versions of Core, Supervisor and OS."""
    versions = {"core": HA_VERSION}
    try:
        from homeassistant.components.hassio import (  # noqa: PLC0415
            get_os_info,
            get_supervisor_info,
        )

        versions["supervisor"] = (get_supervisor_info(hass) or {}).get("version") or ""
        versions["os"] = (get_os_info(hass) or {}).get("version") or ""
    except Exception:  # noqa: BLE001 - no Supervisor, or not loaded yet
        _LOGGER.debug("No Supervisor information", exc_info=True)
    return {key: value for key, value in versions.items() if value}


def installed_domains(hass: HomeAssistant) -> set[str]:
    """Return the integrations set up in Home Assistant (loaded or configured)."""
    domains = {part for component in hass.config.components for part in component.split(".")}
    domains.update(entry.domain for entry in hass.config_entries.async_entries())
    return domains


def _skips_versions(installed: str | None, latest: str | None) -> bool:
    """Return True when at least one release probably sits between the two."""
    old, new = parse_version(installed), parse_version(latest)
    if not old or not new or len(old) != len(new):
        return False
    if old[:-1] != new[:-1]:
        return True
    return new[-1] - old[-1] > 1


async def async_fetch_intermediate_releases(
    hass: HomeAssistant, updates: list[UpdateInfo]
) -> None:
    """Replace the notes with every GitHub release since the installed version.

    Home Assistant only gives the notes of the latest release. For GitHub
    projects that skip versions, read the releases list (public API, no
    token) and keep the ones newer than the installed version. Core, OS and
    Supervisor updates that come without notes are read from their GitHub
    repositories too.
    """
    session = async_get_clientsession(hass)
    semaphore = asyncio.Semaphore(4)

    async def _one(update: UpdateInfo) -> None:
        system_repo = SYSTEM_REPOS.get(update.kind) if not update.release_notes else None
        repo = system_repo or _repo_key(update.release_url)
        if not repo:
            return
        if not system_repo and not _skips_versions(
            update.installed_version, update.latest_version
        ):
            return
        try:
            async with semaphore, asyncio.timeout(RELEASE_NOTES_TIMEOUT):
                response = await session.get(
                    GITHUB_RELEASES_URL.format(repo=repo),
                    headers={"Accept": "application/vnd.github+json"},
                )
                if response.status != 200:
                    _LOGGER.debug("GitHub %s for %s", response.status, repo)
                    return
                releases = await response.json()
        except Exception:  # noqa: BLE001 - GitHub limits must not stop the audit
            _LOGGER.debug("No GitHub releases for %s", repo, exc_info=True)
            return
        if not isinstance(releases, list):
            return
        merged = merge_releases(
            releases,
            update.installed_version,
            update.latest_version,
            # Core, OS, Supervisor without notes: one release is already a gain.
            min_count=1 if system_repo else 2,
        )
        if merged:
            update.release_notes = merged

    await asyncio.gather(*(_one(u) for u in updates))


async def _dashboard_texts(hass: HomeAssistant) -> list[tuple[str, str]]:
    """Return (dashboard name, config as JSON text) for each dashboard."""
    lovelace = hass.data.get("lovelace")
    dashboards = getattr(lovelace, "dashboards", None) or {}
    texts: list[tuple[str, str]] = []
    for url_path, dashboard in dashboards.items():
        try:
            config = await dashboard.async_load(False)
        except Exception:  # noqa: BLE001 - empty or YAML dashboards
            continue
        title = (config or {}).get("title") or url_path or "Aperçu"
        texts.append((f"dashboard « {title} »", json.dumps(config, ensure_ascii=False)))
    return texts


def _where_used(hass: HomeAssistant, entity_id: str) -> list[str]:
    """Return automations and scripts that reference an entity."""
    found: list[str] = []
    try:
        from homeassistant.components.automation import automations_with_entity  # noqa: PLC0415

        found += automations_with_entity(hass, entity_id)
    except Exception:  # noqa: BLE001
        pass
    try:
        from homeassistant.components.script import scripts_with_entity  # noqa: PLC0415

        found += scripts_with_entity(hass, entity_id)
    except Exception:  # noqa: BLE001
        pass
    return found


def _card_names(update: UpdateInfo) -> set[str]:
    """Return the names a dashboard card or resource may use for a frontend repo."""
    names: set[str] = set()
    key = _repo_key(update.release_url)
    repo = key.split("/", 1)[1] if key else None
    for base in filter(None, (repo, update.title, update.integration_domain)):
        base = base.lower().strip()
        for prefix in ("lovelace-", "ha-", "hass-", "home-assistant-"):
            base = base.removeprefix(prefix)
        dashed = re.sub(r"[\s_]+", "-", base)
        names.update({dashed, dashed.replace("-", "_")})
    return {name for name in names if len(name) >= 4}


async def async_find_usages(
    hass: HomeAssistant, updates: list[UpdateInfo], *, all_updates: list[UpdateInfo] | None = None
) -> None:
    """Fill usages, and usage_status for Marketplace updates.

    `updates` get their usages from their integration's entities and from the
    entities named in their notes. `all_updates` (default: `updates`) get a
    usage_status when they come from the Marketplace: an integration with no
    entity is not configured, and one whose entities appear nowhere is
    unused; a card is unused when no dashboard names it.
    """
    registry = er.async_get(hass)
    dashboards = await _dashboard_texts(hass)
    lowered = [(name, text.lower()) for name, text in dashboards]
    known_domains = {state.domain for state in hass.states.async_all()}
    wanted = {u.entity_id for u in updates}

    for update in all_updates if all_updates is not None else updates:
        targets: set[str] = set()
        if update.integration_domain:
            entries = [
                e.entity_id
                for e in registry.entities.values()
                if e.platform == update.integration_domain
            ]
            if update.kind == KIND_HACS_INTEGRATION and not entries:
                update.usage_status = "not_configured"
            update.entity_count = len(entries)
            update.entities = sorted(entries)[:MAX_ENTITIES_IN_PROMPT]
            targets.update(entries[:MAX_ENTITIES_PER_INTEGRATION])
        if update.entity_id in wanted:
            for ref in find_entity_refs(update.release_notes, known_domains):
                if hass.states.get(ref) is not None or registry.async_get(ref) is not None:
                    targets.add(ref)

        usages: dict[str, list[str]] = {}
        names = _card_names(update)
        if update.kind == KIND_HACS_OTHER:
            for name, text in lowered:
                if any(card in text for card in names):
                    usages.setdefault(name, []).append("carte")
        elif update.kind == KIND_HACS_INTEGRATION:
            # Integrations that ship their own card ("custom:agenda-card").
            for name, text in lowered:
                if any(f"custom:{card}" in text for card in names):
                    usages.setdefault(name, []).append("carte")
        for target in sorted(targets):
            for item in _where_used(hass, target):
                usages.setdefault(item, []).append(target)
            for name, text in dashboards:
                if f'"{target}"' in text:
                    usages.setdefault(name, []).append(target)
            if len(usages) >= MAX_USAGES_PER_UPDATE:
                break
        update.usages = dict(list(usages.items())[:MAX_USAGES_PER_UPDATE])
        if update.kind in (KIND_HACS_INTEGRATION, KIND_HACS_OTHER) and update.usage_status is None:
            update.usage_status = "used" if update.usages else "unused"

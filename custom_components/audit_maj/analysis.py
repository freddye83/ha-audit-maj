"""Pure-Python analysis helpers for Audit MAJ.

Nothing in this module imports Home Assistant, so it can be unit tested on
its own. It turns the collected update data into:

* a local pre-sort (significant updates vs. minor ones),
* the prompt sent to the AI Task entity,
* the parts of the report that are computed without AI.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any

# Kinds of update, as shown in the report.
KIND_CORE = "core"
KIND_OS = "os"
KIND_SUPERVISOR = "supervisor"
KIND_ADDON = "addon"
KIND_HACS_INTEGRATION = "hacs_integration"
KIND_HACS_OTHER = "hacs_other"
KIND_FIRMWARE = "firmware"
KIND_OTHER = "other"

KIND_LABELS_FR = {
    KIND_CORE: "Core",
    KIND_OS: "OS",
    KIND_SUPERVISOR: "Supervisor",
    KIND_ADDON: "Add-on",
    KIND_HACS_INTEGRATION: "Intégration HACS",
    KIND_HACS_OTHER: "HACS (carte, thème…)",
    KIND_FIRMWARE: "Firmware",
    KIND_OTHER: "Autre",
}

# Categories the user can include or exclude in the options.
CATEGORY_SYSTEM = "system"
CATEGORY_ADDONS = "addons"
CATEGORY_HACS = "hacs"
CATEGORY_FIRMWARE = "firmware"
CATEGORY_OTHER = "other"
ALL_CATEGORIES = [
    CATEGORY_SYSTEM,
    CATEGORY_ADDONS,
    CATEGORY_HACS,
    CATEGORY_FIRMWARE,
    CATEGORY_OTHER,
]

KIND_CATEGORY = {
    KIND_CORE: CATEGORY_SYSTEM,
    KIND_OS: CATEGORY_SYSTEM,
    KIND_SUPERVISOR: CATEGORY_SYSTEM,
    KIND_ADDON: CATEGORY_ADDONS,
    KIND_HACS_INTEGRATION: CATEGORY_HACS,
    KIND_HACS_OTHER: CATEGORY_HACS,
    KIND_FIRMWARE: CATEGORY_FIRMWARE,
    KIND_OTHER: CATEGORY_OTHER,
}

# Add-ons that carry a home automation protocol: restarting them cuts devices.
PROTOCOL_KEYWORDS = ("z-wave", "zwave", "zigbee", "matter", "mqtt", "thread")

# Words in release notes that point to a change the user may have to act on.
RISK_KEYWORDS = (
    "breaking",
    "removed",
    "deprecat",
    "migration",
    "renamed",
    "incompatible",
    "supprim",
    "obsolète",
)

# Sentences that say the project itself is abandoned ("this project is archived",
# "the repository is no longer maintained"), not one of its features.
_ARCHIVED_RE = re.compile(
    r"\b(?:project|repository|repo|integration|card|add-on|app|projet|dépôt)\b[^.\n]{0,40}?"
    r"(?:\barchived\b|no longer maintained|\bunmaintained\b|end[ -]of[ -]life|archivé|plus maintenu)",
    re.IGNORECASE,
)

# GitHub alert blocks: "> [!WARNING]" and friends.
_ALERT_RE = re.compile(
    r"^>\s*\[!(WARNING|CAUTION|IMPORTANT)\]\s*\n((?:^>.*\n?)*)", re.IGNORECASE | re.MULTILINE
)
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$", re.MULTILINE)
_HEADING_VERSION_RE = re.compile(r"(?<![\d.])v?(\d+(?:\.\d+)+)")

# Words that point to a security fix.
SECURITY_KEYWORDS = ("security", "cve-", "vulnerab", "sécurité")
_CVE_RE = re.compile(r"\bCVE-\d{4}-\d{3,}\b", re.IGNORECASE)

# Words that say the settings must be checked before the update is used.
SETTINGS_KEYWORDS = (
    "settings changed",
    "settings have changed",
    "options changed",
    "configuration changed",
    "config changed",
    "no longer apply",
    "check them before",
    "check your settings",
    "reconfigure",
    "réglages modifiés",
    "paramètres modifiés",
)

# Words that say a host or a device must be rebooted.
REBOOT_KEYWORDS = (
    "reboot",
    "kernel",
    "restart required",
    "requires a restart",
    "full restart",
    "redémarrage nécessaire",
    "redémarrer l'hôte",
)

# Words that say a new behaviour is switched on without the user asking.
DEFAULT_KEYWORDS = (
    "enabled by default",
    "on by default",
    "default changed",
    "changed the default",
    "now the default",
    "now default",
    "activé par défaut",
    "activés par défaut",
    "activée par défaut",
    "activées par défaut",
)

# "désactivé par défaut", "disabled by default", "not enabled by default": negations.
_DEFAULT_NEGATION_RE = re.compile(
    r"d[ée]sactiv[ée]e?s? par d[ée]faut|\bnot (?:be )?(?:enabled|on) by default",
    re.IGNORECASE,
)


def default_enabled(notes: str) -> bool:
    """Return True when the notes say a new behaviour is switched on by default."""
    return _has_any(_DEFAULT_NEGATION_RE.sub(" ", notes), DEFAULT_KEYWORDS)


# Words that announce a migration, a merge or a replacement of the project.
MIGRATION_KEYWORDS = (
    "migration guide",
    "migrate to",
    "will be merged",
    "merged into",
    "merge into",
    "will be replaced",
    "deprecated in favor",
    "deprecated in favour",
    "future integration",
    "will become",
    "fusion",
    "guide de migration",
    "sera remplacé",
    "sera fusionné",
    "migration notice",
    "planned move",
    "will be withdrawn",
    "withdrawn from",
)

# "requires Supervisor 2026.07.1 or later", "Home Assistant 2026.10 minimum"…
_REQUIREMENT_RE = re.compile(
    r"(?P<what>home assistant os|haos|supervisor|home assistant core|home assistant|\bcore\b|\bos\b)"
    r"[^\n.]{0,40}?(?P<version>20\d\d\.\d{1,2}(?:\.\d+)?)",
    re.IGNORECASE,
)
REQUIREMENT_WORDS = (
    "require",
    "minimum",
    "at least",
    "or later",
    "or newer",
    "or higher",
    ">=",
    "≥",
    "nécessite",
    "au moins",
)
REQUIREMENT_TARGETS = {
    "home assistant os": "os",
    "haos": "os",
    "os": "os",
    "supervisor": "supervisor",
    "home assistant core": "core",
    "home assistant": "core",
    "core": "core",
}

# Home Assistant Core release lines tag the integrations they touch: "([zha docs])".
_DOCS_TAG_RE = re.compile(r"\[([a-z0-9_]+) docs\]")
_AUTHOR_PR_RE = re.compile(r"\(\[?@[^)]*\)")
# Markdown link definitions at the end of the notes: "[zha docs]: https://…".
_LINK_DEF_RE = re.compile(r"^\s*\[[^\]]+\]:\s*\S")
MAX_CORE_CHANGES = 60
# Integrations every Home Assistant loads: their Core changes concern nobody in particular.
CORE_BASE_DOMAINS = frozenset({
    "analytics", "api", "application_credentials", "auth", "blueprint", "config",
    "default_config", "diagnostics", "file_upload", "frontend", "hardware", "history",
    "homeassistant", "http", "image_upload", "logbook", "logger", "lovelace",
    "media_source", "network", "onboarding", "person", "recorder", "repairs", "search",
    "system_health", "system_log", "tag", "trace", "webhook", "websocket_api",
})

# Kinds where "reboot" and "settings changed" are about the user's system.
# On cards and integrations these words usually describe a feature.
HOST_SIDE_KINDS = ("addon", "firmware", "other")

# Reasons that forbid the 🟢 level: the AI may not put these updates there.
REASON_PROTOCOL = "add-on de protocole : appareils coupés au redémarrage"
REASON_FIRMWARE = "firmware : appareil indisponible pendant le flash"
REASON_MAJOR = "version majeure"
REASON_ARCHIVED = "projet archivé ou plus maintenu"
REASON_ALERT = "avertissement important dans les notes"
REASON_SETTINGS = "réglages modifiés : les vérifier avant de démarrer"
REASON_REBOOT = "redémarrage de l'hôte ou de l'appareil nécessaire"
REASON_SECURITY = "correctif de sécurité mentionné"
REASON_HOST = "hôte externe : redémarrage possible"
REASON_DEFAULT = "nouveauté activée par défaut"
REASON_MIGRATION = "migration, fusion ou remplacement annoncé"
REASON_UNREAD = "notes de version non lues"

# Section headings kept first when release notes are too long.
IMPORTANT_SECTION_RE = re.compile(
    r"breaking|changed|removed|deprecat|migrat|upgrad|security|warning|important",
    re.IGNORECASE,
)

MAX_NOTES_CHARS = 6000
MAX_PROMPT_CHARS = 150_000

_VERSION_PART_RE = re.compile(r"\d+")
_ENTITY_REF_RE = re.compile(r"(?<![\w./-])([a-z_]{2,32})\.([a-z0-9_]{2,64})(?![\w/-])")


@dataclass
class UpdateInfo:
    """One pending update, as collected from Home Assistant."""

    entity_id: str
    title: str
    installed_version: str | None
    latest_version: str | None
    kind: str = KIND_OTHER
    release_url: str | None = None
    release_summary: str | None = None
    release_notes: str | None = None
    integration_domain: str | None = None
    # Where entities or services named by this update are used:
    # {"automation.x": ["climate.y"], ...}
    usages: dict[str, list[str]] = field(default_factory=dict)
    # "used", "unused", "not_configured", or None when not checked.
    usage_status: str | None = None
    # Entities of the integration ("climate.salon_room_temperature", ...).
    entities: list[str] = field(default_factory=list)
    entity_count: int = 0
    # Filled by presort().
    significant: bool = False
    reasons: list[str] = field(default_factory=list)
    alerts: list[str] = field(default_factory=list)
    # Reasons that keep the update out of 🟢 (subset of reasons).
    floor_reasons: list[str] = field(default_factory=list)
    # Points always shown in the report: security, settings, reboot.
    local_flags: list[str] = field(default_factory=list)
    # Passages of the notes that announce a migration or a merge.
    migration_excerpt: str | None = None
    # Version requirements checked against the installed system.
    requirements: list[str] = field(default_factory=list)
    # Lines of the notes that state a requirement already met: hidden from the AI.
    met_requirement_lines: list[str] = field(default_factory=list)
    # Home Assistant Core: the changes that touch the user's integrations.
    relevant_changes: list[str] = field(default_factory=list)
    relevant_total: int = 0
    # French translations from the AI, shown in place of the notes' English.
    migration_excerpt_fr: str | None = None
    relevant_changes_fr: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        """Return the display name."""
        return self.title or self.entity_id

    @property
    def category(self) -> str:
        """Return the option category of this update."""
        return KIND_CATEGORY.get(self.kind, CATEGORY_OTHER)

    @property
    def version_change(self) -> str:
        """Return 'installed → latest'."""
        return f"{self.installed_version or '?'} → {self.latest_version or '?'}"

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON friendly view (without the full notes)."""
        return {
            "entity_id": self.entity_id,
            "name": self.name,
            "kind": self.kind,
            "installed_version": self.installed_version,
            "latest_version": self.latest_version,
            "release_url": self.release_url,
            "integration_domain": self.integration_domain,
            "has_release_notes": bool(self.release_notes),
            "significant": self.significant,
            "reasons": self.reasons,
            "alerts": self.alerts,
            "floor_reasons": self.floor_reasons,
            "local_flags": self.local_flags,
            "usage_status": self.usage_status,
            "usages": self.usages,
        }


def parse_version(version: str | None) -> tuple[int, ...]:
    """Return the numeric parts of a version string ('v6.2.2' → (6, 2, 2))."""
    if not version:
        return ()
    head = re.split(r"[-+ ]", version.strip().lstrip("vV"), maxsplit=1)[0]
    return tuple(int(part) for part in _VERSION_PART_RE.findall(head))


def version_bump(installed: str | None, latest: str | None) -> str:
    """Return 'major', 'minor', 'patch', or 'unknown'."""
    old, new = parse_version(installed), parse_version(latest)
    if not old or not new:
        return "unknown"
    # Calendar versions (2026.11.4 → 2026.12.1) move every month: a new month
    # is a normal release, not a major one.
    if old[0] >= 2000 and new[0] >= 2000:
        if old[:2] == new[:2]:
            return "patch"
        return "minor"
    if new[0] != old[0]:
        return "major"
    if len(new) > 1 and len(old) > 1 and new[1] != old[1]:
        return "minor"
    return "patch"


def minor_steps(installed: str | None, latest: str | None) -> int:
    """Return how many minor versions are skipped within the same major."""
    old, new = parse_version(installed), parse_version(latest)
    if len(old) < 2 or len(new) < 2 or old[0] != new[0] or old[0] >= 2000:
        return 0
    return max(new[1] - old[1], 0)


def notes_since(notes: str | None, installed: str | None) -> str | None:
    """Keep only the part of a changelog that is newer than the installed version.

    Many apps return their whole changelog. Version headings are read at the
    shallowest level that carries versions (sub-headings often name other
    products' versions); the notes are cut at the first heading whose version
    is not newer than the installed one. Notes without such headings are
    returned unchanged.
    """
    if not notes or not installed:
        return notes
    current = parse_version(installed)
    if not current:
        return notes
    headings = []
    for match in _HEADING_RE.finditer(notes):
        version = _HEADING_VERSION_RE.search(match.group(2))
        if version:
            headings.append((len(match.group(1)), match.start(), parse_version(version.group(1))))
    if not headings:
        return notes
    level = min(depth for depth, _, _ in headings)
    for depth, start, version in headings:
        if depth == level and version and version <= current:
            kept = notes[:start].rstrip()
            return kept or notes
    return notes


def extract_alerts(notes: str | None) -> list[str]:
    """Return the text of the GitHub alert blocks (WARNING, CAUTION, IMPORTANT)."""
    if not notes:
        return []
    alerts = []
    for match in _ALERT_RE.finditer(notes.replace("\r\n", "\n")):
        text = " ".join(
            line.lstrip(">").strip().lstrip("#").strip() for line in match.group(2).splitlines()
        ).strip()
        if text:
            alerts.append(text[:400])
    return alerts


def _has_any(text: str, words: tuple[str, ...]) -> bool:
    lowered = text.lower()
    return any(word in lowered for word in words)


def presort(update: UpdateInfo) -> UpdateInfo:
    """Mark the update significant or minor, with the reasons, in French.

    Also fills floor_reasons (the update may not be classed 🟢) and
    local_flags (points shown in the report even if the AI misses them).
    """
    reasons: list[str] = []
    floor: list[str] = []
    flags: list[str] = []
    notes = (update.release_notes or "") + "\n" + (update.release_summary or "")
    bump = version_bump(update.installed_version, update.latest_version)

    def add(reason: str, *, is_floor: bool = False) -> None:
        if reason not in reasons:
            reasons.append(reason)
        if is_floor and reason not in floor:
            floor.append(reason)

    if update.kind in (KIND_CORE, KIND_OS, KIND_SUPERVISOR):
        add("mise à jour du système Home Assistant")
    if update.kind == KIND_FIRMWARE:
        add(REASON_FIRMWARE, is_floor=True)
    if update.kind == KIND_ADDON and is_protocol(update):
        add(REASON_PROTOCOL, is_floor=True)
    if bump == "major":
        add(REASON_MAJOR, is_floor=True)
    if minor_steps(update.installed_version, update.latest_version) >= 3:
        add("plusieurs versions sautées")
    if _has_any(notes, RISK_KEYWORDS):
        add("les notes signalent des changements à vérifier")
    if _has_any(notes, SECURITY_KEYWORDS):
        cves = {cve.upper() for cve in _CVE_RE.findall(notes)}
        add(REASON_SECURITY, is_floor=True)
        flags.append(
            f"corrige {len(cves)} faille(s) de sécurité (CVE)" if cves else "correctif de sécurité"
        )
    host_side = update.kind in HOST_SIDE_KINDS
    if host_side and _has_any(notes, SETTINGS_KEYWORDS):
        add(REASON_SETTINGS, is_floor=True)
        flags.append("réglages modifiés : les vérifier avant de démarrer ou d'utiliser")
    if host_side and _has_any(notes, REBOOT_KEYWORDS):
        add(REASON_REBOOT, is_floor=True)
        flags.append("redémarrage de l'hôte ou de l'appareil à prévoir")
    if default_enabled(notes):
        add(REASON_DEFAULT, is_floor=True)
        flags.append("nouveauté activée par défaut : vérifier si elle te convient")
    update.migration_excerpt = None
    if _has_any(notes, MIGRATION_KEYWORDS):
        add(REASON_MIGRATION, is_floor=True)
        flags.append("migration, fusion ou remplacement annoncé : à lire en détail")
        update.migration_excerpt = migration_excerpt(notes)
    if update.kind in (KIND_CORE, KIND_OS, KIND_SUPERVISOR) and not update.release_notes:
        add(REASON_UNREAD, is_floor=True)
    if _ARCHIVED_RE.search(notes):
        add(REASON_ARCHIVED, is_floor=True)
    update.alerts = extract_alerts(update.release_notes)
    if update.alerts:
        add(REASON_ALERT, is_floor=True)
    if update.kind == KIND_OTHER and not update.release_notes:
        # Hosts outside HA (NAS, hypervisor) may reboot; keep them visible.
        if _has_any(notes, ("reboot", "redémarr", "kernel", "package")):
            add(REASON_HOST)
    # Being used is not a risk by itself: it only matters next to another signal.
    if reasons and update.usages:
        add("éléments utilisés dans ta configuration")

    update.reasons = reasons
    update.floor_reasons = floor
    update.local_flags = flags
    update.significant = bool(reasons)
    return update


def is_protocol(update: UpdateInfo) -> bool:
    """Return True for an add-on that carries a home automation protocol."""
    return _has_any(update.name, PROTOCOL_KEYWORDS)


def _note_items(notes: str) -> list[str]:
    """Split notes into bullets and paragraphs, wrapped lines joined."""
    items: list[str] = []
    current: list[str] = []
    for line in notes.replace("\r\n", "\n").split("\n"):
        stripped = line.strip()
        starts_item = re.match(r"^([-*]|\d+\.)\s+", stripped) or stripped.startswith("#")
        if not stripped or starts_item:
            if current:
                items.append(" ".join(current))
            current = []
            if not stripped:
                continue
            stripped = re.sub(r"^([-*]|\d+\.)\s+", "", stripped).lstrip("#").strip()
        current.append(stripped)
    if current:
        items.append(" ".join(current))
    return [re.sub(r"\s+", " ", item).strip() for item in items if item.strip()]


# Words that say what to do or when: these passages come first in an excerpt.
ACTION_WORDS = (
    "backup", "before updating", "before you", "follow the", "must", "you need",
    "deadline", "sauvegarde", "avant de", "il faut",
)


def migration_excerpt(notes: str, limit: int = 300) -> str | None:
    """Return the passages of the notes that announce a migration or a merge.

    Passages that say what to do or when come first; the excerpt is kept short.
    """
    headings = {
        match.group(1).strip().lower() for match in re.finditer(r"^#+\s*(.+)$", notes, re.MULTILINE)
    }
    kept = [
        item
        for item in _note_items(notes)
        if _has_any(item, MIGRATION_KEYWORDS)
        # Headings and short labels say that a notice exists, not what it says.
        and item.lower() not in headings
        and len(item) >= 80
    ]
    if not kept:
        return None
    kept.sort(key=lambda item: not _has_any(item, ACTION_WORDS))
    # Whole passages only, while they fit; a passage that is too long ends at a sentence.
    text = _cut_at_sentence(kept[0], limit)
    for item in kept[1:]:
        if len(text) + 3 + len(item) > limit:
            break
        text += " … " + item
    return text


def _cut_at_sentence(text: str, limit: int) -> str:
    """Shorten text to the last full sentence within limit."""
    if len(text) <= limit:
        return text
    head = text[:limit]
    end = max(head.rfind(". "), head.rfind("; "), head.rfind(": "))
    if end >= limit // 3:
        return head[: end + 1].rstrip(";:") + " …"
    return head[: limit - 1].rstrip() + "…"


def check_requirements(update: UpdateInfo, system: dict[str, str] | None) -> list[str]:
    """Compare the version requirements in the notes with the installed system.

    Fills update.requirements and adds a local flag, so the report never asks
    to update something that is already recent enough.
    """
    update.requirements = []
    update.met_requirement_lines = []
    if not update.release_notes or not system:
        return update.requirements
    notes = update.release_notes
    seen: set[tuple[str, str]] = set()
    for match in _REQUIREMENT_RE.finditer(notes):
        context = notes[max(0, match.start() - 60) : match.end() + 30].lower()
        if not any(word in context for word in REQUIREMENT_WORDS):
            continue
        target = REQUIREMENT_TARGETS.get(match.group("what").lower())
        installed = system.get(target or "")
        key = (target or "", match.group("version"))
        if not target or not installed or key in seen:
            continue
        seen.add(key)
        label = {"os": "Home Assistant OS", "supervisor": "Supervisor", "core": "Home Assistant Core"}[target]
        needed = match.group("version")
        if parse_version(installed) >= parse_version(needed):
            line = f"exigence {label} ≥ {needed} : déjà remplie (installé : {installed}), rien à faire"
            start = notes.rfind("\n", 0, match.start()) + 1
            end = notes.find("\n", match.end())
            source = notes[start : end if end != -1 else len(notes)].strip()
            if source and source not in update.met_requirement_lines:
                update.met_requirement_lines.append(source)
        else:
            line = f"exigence {label} ≥ {needed} : NON remplie (installé : {installed}), mettre à jour {label} d'abord"
        update.requirements.append(line)
        if line not in update.local_flags:
            update.local_flags.append(line)
    # A warning block that only states a requirement already met warns of nothing.
    if update.met_requirement_lines and update.alerts:
        update.alerts = [
            alert for alert in update.alerts if hide_met_requirements(alert, update) == alert
        ]
        if not update.alerts and REASON_ALERT in update.reasons:
            update.reasons.remove(REASON_ALERT)
            if REASON_ALERT in update.floor_reasons:
                update.floor_reasons.remove(REASON_ALERT)
            update.significant = bool(update.reasons)
    return update.requirements


def is_met_requirement(line: str) -> bool:
    """Return True for a requirement line that asks for nothing."""
    return line.startswith("exigence ") and "déjà remplie" in line


def hide_met_requirements(notes: str | None, update: UpdateInfo) -> str | None:
    """Replace the notes' lines about requirements already met, for the AI."""
    if not notes:
        return notes
    for source in update.met_requirement_lines:
        for text in (source, source.lstrip("> ").strip()):
            notes = notes.replace(text, "(exigence de version déjà remplie sur cette installation)")
    return notes


def core_changes_for(notes: str | None, domains: set[str]) -> tuple[list[str], int]:
    """Return the Core changelog lines that touch the user's integrations.

    Home Assistant Core release lines end with one "([domain docs])" tag per
    integration. Returns the matching lines, cleaned ("zha : Fix …"), and the
    number of tagged lines.
    """
    if not notes:
        return [], 0
    relevant: list[str] = []
    total = 0
    for line in notes.replace("\r\n", "\n").split("\n"):
        if _LINK_DEF_RE.match(line):
            continue
        tags = _DOCS_TAG_RE.findall(line)
        if not tags:
            continue
        total += 1
        touched = [tag for tag in tags if tag in domains and tag not in CORE_BASE_DOMAINS]
        if not touched:
            continue
        text = _AUTHOR_PR_RE.sub("", line)
        text = re.sub(r"\(\[[a-z0-9_]+ docs\]\)", "", text)
        text = text.replace("(dependency)", "(dépendance)")
        text = re.sub(r"\s+", " ", text.strip().lstrip("-*").strip())
        relevant.append(f"{', '.join(dict.fromkeys(touched))} : {text}")
    return relevant[:MAX_CORE_CHANGES], total


def trim_notes(notes: str | None, limit: int = MAX_NOTES_CHARS) -> str:
    """Shorten release notes, keeping the important sections first."""
    if not notes:
        return ""
    notes = notes.replace("\r\n", "\n").strip()
    if len(notes) <= limit:
        return notes

    # Split on markdown headings and keep the important ones first.
    sections = re.split(r"\n(?=#{1,6} )", notes)
    important = [s for s in sections if IMPORTANT_SECTION_RE.search(s.split("\n", 1)[0])]
    others = [s for s in sections if s not in important]
    kept: list[str] = []
    size = 0
    for section in important + others:
        if size + len(section) > limit:
            remaining = limit - size
            if remaining > 200:
                kept.append(section[:remaining].rstrip() + "\n[…]")
            break
        kept.append(section)
        size += len(section) + 1
    return "\n".join(kept) + "\n[notes tronquées]"


def find_entity_refs(text: str | None, known_domains: set[str]) -> set[str]:
    """Return 'domain.object_id' strings found in text for known domains."""
    if not text:
        return set()
    refs = set()
    for domain, object_id in _ENTITY_REF_RE.findall(text):
        if domain in known_domains:
            refs.add(f"{domain}.{object_id}")
    return refs


def restart_summary(updates: list[UpdateInfo]) -> dict[str, list[str]]:
    """Group updates by what they restart."""
    summary: dict[str, list[str]] = {
        "home_assistant": [],
        "addons": [],
        "devices": [],
        "hosts": [],
        "browser": [],
    }
    for upd in updates:
        if upd.usage_status in USAGE_LABELS_FR:
            # Unused items are to be removed, not updated.
            continue
        if upd.kind in (KIND_CORE, KIND_OS, KIND_SUPERVISOR, KIND_HACS_INTEGRATION):
            summary["home_assistant"].append(upd.name)
        elif upd.kind == KIND_ADDON:
            summary["addons"].append(upd.name)
        elif upd.kind == KIND_FIRMWARE:
            summary["devices"].append(upd.name)
        elif upd.kind == KIND_HACS_OTHER:
            summary["browser"].append(upd.name)
        else:
            summary["hosts"].append(upd.name)
    return summary


def _count_by_kind(updates: list[UpdateInfo]) -> str:
    counts: dict[str, int] = {}
    for upd in updates:
        label = KIND_LABELS_FR.get(upd.kind, upd.kind)
        counts[label] = counts.get(label, 0) + 1
    return ", ".join(f"{count} {label}" for label, count in counts.items())


def report_header(updates: list[UpdateInfo], date_text: str) -> str:
    """Return the first lines of the report."""
    if not updates:
        return f"## Audit des MAJ – {date_text}\n\nAucune mise à jour disponible : tout est à jour."
    return (
        f"## Audit des MAJ – {date_text}\n\n"
        f"{len(updates)} MAJ en attente ({_count_by_kind(updates)})."
    )


USAGE_LABELS_FR = {
    "unused": "installé mais utilisé nulle part (ni dashboard, ni automatisation, ni script)",
    "not_configured": "installé mais pas configuré (aucune entité)",
}


def attention_lines(updates: list[UpdateInfo]) -> list[str]:
    """Return the '⚠️ À savoir' lines computed locally: alerts and unused items."""
    lines: list[str] = []
    for upd in updates:
        if "projet archivé ou plus maintenu" in upd.reasons or upd.alerts:
            alert = upd.alerts[0] if upd.alerts else "le projet est archivé ou plus maintenu"
            lines.append(f"- **{upd.name} ({upd.version_change})** : {alert}")
    lines += [migration_line(upd) for upd in updates if upd.migration_excerpt]
    for upd in updates:
        if upd.usage_status in USAGE_LABELS_FR:
            lines.append(f"- **{upd.name}** : {USAGE_LABELS_FR[upd.usage_status]}.")
    return lines


def migration_line(update: UpdateInfo) -> str:
    """Return the '⚠️ À savoir' line of an announced migration or merge."""
    if update.migration_excerpt_fr:
        quote = f"Extrait des notes (traduit) : « {update.migration_excerpt_fr} »"
    else:
        quote = f"Extrait des notes : « {update.migration_excerpt} »"
    return (
        f"- **{update.name} ({update.version_change})** : migration, fusion ou remplacement "
        f"annoncé. {quote}"
    )


_TRANSLATIONS_RE = re.compile(r"^#{2,3}\s*Traductions\s*$", re.IGNORECASE | re.MULTILINE)
_TRANSLATION_LINE_RE = re.compile(r"^\s*[-*]?\s*\[([MC]\d+)\]\s*:?\s*(.+?)\s*$")


def translation_items(updates: list[UpdateInfo]) -> list[tuple[str, str]]:
    """Return the English passages shown in the report, with their keys, to translate."""
    items: list[tuple[str, str]] = []
    for i, upd in enumerate(updates):
        if upd.migration_excerpt:
            items.append((f"M{i}", upd.migration_excerpt))
        for j, line in enumerate(upd.relevant_changes):
            items.append((f"C{i * 1000 + j}", line.split(" : ", 1)[-1]))
    return items


def extract_translations(body: str, updates: list[UpdateInfo]) -> str:
    """Take the AI's "Traductions" section out of the body and apply it.

    Each line is "[key] texte". A missing or broken line leaves that passage
    in English.
    """
    match = _TRANSLATIONS_RE.search(body)
    if not match:
        return body
    section = body[match.end():]
    following = re.search(r"^#{1,3}\s", section, re.MULTILINE)
    rest = section[following.start():] if following else ""
    section = section[: following.start()] if following else section
    found: dict[str, str] = {}
    for line in section.splitlines():
        if item := _TRANSLATION_LINE_RE.match(line):
            found[item.group(1)] = item.group(2)
    for i, upd in enumerate(updates):
        if upd.migration_excerpt and f"M{i}" in found:
            upd.migration_excerpt_fr = found[f"M{i}"]
        if upd.relevant_changes:
            translated = []
            for j, line in enumerate(upd.relevant_changes):
                domain = line.split(" : ", 1)[0]
                text = found.get(f"C{i * 1000 + j}")
                translated.append(f"{domain} : {text}" if text else line)
            if any(f"C{i * 1000 + j}" in found for j in range(len(upd.relevant_changes))):
                upd.relevant_changes_fr = translated
    return (body[: match.start()].rstrip() + ("\n\n" + rest.lstrip() if rest else "")).strip()


def usage_text(update: UpdateInfo) -> str:
    """Return where an update is used, in French, for the prompt."""
    if update.usage_status in USAGE_LABELS_FR:
        return USAGE_LABELS_FR[update.usage_status]
    if update.usages:
        return "; ".join(
            f"{item} ({', '.join(refs[:3])})" for item, refs in list(update.usages.items())[:15]
        )
    return "non vérifié"


def flag_lines(updates: list[UpdateInfo]) -> list[str]:
    """Return one line per update with a security, settings or reboot point."""
    return [
        f"- **{upd.name} ({upd.version_change})** : {' ; '.join(upd.local_flags)}."
        for upd in updates
        if upd.local_flags
    ]


def report_footer(
    updates: list[UpdateInfo], include_minor: bool = True, include_flags: bool = True
) -> str:
    """Return the sections computed locally: minor list, flags, restarts, unread notes."""
    lines: list[str] = []
    minor = [u.name for u in updates if not u.significant]
    if include_minor and minor:
        lines += ["### 🟢 Sans risque notable", ", ".join(sorted(minor, key=str.lower)), ""]
    flags = flag_lines(updates) if include_flags else []
    if flags:
        lines += ["### 🔎 Relevé automatiquement dans les notes", *flags, ""]
    for upd in updates:
        if upd.kind == KIND_CORE and upd.relevant_changes:
            shown = upd.relevant_changes_fr or upd.relevant_changes
            source = "traduit des notes" if upd.relevant_changes_fr else "texte des notes"
            lines += [
                f"### 🧩 {upd.name} ({upd.version_change}) : changements qui te concernent "
                f"({len(upd.relevant_changes)} sur {upd.relevant_total}, {source})",
                *(f"- {line}" for line in shown),
                "",
            ]

    restarts = restart_summary(updates)
    lines.append("### Redémarrages à prévoir")
    ha = restarts["home_assistant"]
    lines.append(
        f"- Home Assistant : {'oui (' + str(len(ha)) + ' MAJ : ' + ', '.join(ha) + ')' if ha else 'non'}"
    )
    if restarts["addons"]:
        lines.append(f"- Add-ons redémarrés : {', '.join(restarts['addons'])}")
    if restarts["devices"]:
        lines.append(f"- Appareils indisponibles pendant le flash : {', '.join(restarts['devices'])}")
    if restarts["hosts"]:
        lines.append(f"- Hors Home Assistant (selon l'hôte) : {', '.join(restarts['hosts'])}")
    if restarts["browser"]:
        lines.append(f"- Rafraîchir le navigateur : {len(restarts['browser'])} carte(s) ou thème(s)")

    unread = [u.name for u in updates if not u.release_notes]
    lines += ["", f"Notes de version non lues : {', '.join(unread) if unread else 'aucune'}"]
    return "\n".join(lines)


def fallback_body(updates: list[UpdateInfo]) -> str:
    """Return the middle of the report when the AI is not available."""
    lines = ["_Analyse IA indisponible : classement local seulement, à vérifier._"]
    attention = attention_lines(updates)
    if attention:
        lines += ["", "### ⚠️ À savoir", *attention]
    significant = [u for u in updates if u.significant]
    if not significant:
        lines += ["", "Aucune MAJ ne présente de signal de risque."]
        return "\n".join(lines)
    lines += ["", "### 🟡 À vérifier"]
    for upd in significant:
        lines.append(f"- **{upd.name} ({upd.version_change})** : {'; '.join(upd.reasons)}.")
        for item, refs in list(upd.usages.items())[:5]:
            lines.append(f"  Utilisé dans {item} ({', '.join(refs[:3])}).")
    lines += ["", "### Ordre conseillé"]
    lines += [f"{i}. {step}" for i, step in enumerate(recommended_order(updates), 1)]
    return "\n".join(lines)


def _names(updates: list[UpdateInfo]) -> str:
    return ", ".join(u.name for u in updates)


def recommended_order(updates: list[UpdateInfo]) -> list[str]:
    """Return the update order computed locally, as French steps.

    Backup first (with the Z-Wave NVM and the Zigbee coordinator when they are
    touched), the HA system, protocol add-ons before the controller firmware
    they flash, the other add-ons, the Marketplace integrations followed by a
    single HA restart, the cards, and hosts outside HA last.
    """
    by_kind: dict[str, list[UpdateInfo]] = {}
    unused = [u for u in updates if u.usage_status in USAGE_LABELS_FR]
    for upd in updates:
        if upd not in unused:
            by_kind.setdefault(upd.kind, []).append(upd)
    protocol = [u for u in by_kind.get(KIND_ADDON, []) if is_protocol(u)]
    addons = [u for u in by_kind.get(KIND_ADDON, []) if not is_protocol(u)]
    touched = " ".join(u.name.lower() for u in protocol + by_kind.get(KIND_FIRMWARE, []))

    backup = "Sauvegarde complète de Home Assistant"
    extra = []
    if "z-wave" in touched or "zwave" in touched or "800 series" in touched:
        extra.append("sauvegarde NVM du contrôleur Z-Wave (Z-Wave JS UI)")
    if "zigbee" in touched:
        extra.append("sauvegarde du coordinateur Zigbee")
    steps = [backup + (" + " + " + ".join(extra) if extra else "")]
    system = [
        u
        for kind in (KIND_SUPERVISOR, KIND_CORE, KIND_OS)
        for u in by_kind.get(kind, [])
    ]
    if system:
        steps.append(f"Système Home Assistant, un par un : {_names(system)}")
    if protocol:
        steps.append(
            f"Add-ons de protocole, un par un, en vérifiant les appareils après chacun : {_names(protocol)}"
        )
    if by_kind.get(KIND_FIRMWARE):
        steps.append(
            "Firmwares, après l'add-on de protocole qui les flashe : "
            + _names(by_kind[KIND_FIRMWARE])
        )
    if addons:
        steps.append(f"Autres add-ons : {_names(addons)}")
    if by_kind.get(KIND_HACS_INTEGRATION):
        steps.append(
            "Intégrations HACS, puis un seul redémarrage de Home Assistant : "
            + _names(by_kind[KIND_HACS_INTEGRATION])
        )
    if by_kind.get(KIND_HACS_OTHER):
        steps.append(
            "Cartes et thèmes, puis rafraîchir le navigateur (Ctrl+Maj+R) : "
            + _names(by_kind[KIND_HACS_OTHER])
        )
    if by_kind.get(KIND_OTHER):
        steps.append(
            "En dernier, hors Home Assistant (NAS, hyperviseur…), avec le redémarrage de l'hôte "
            "si demandé : " + _names(by_kind[KIND_OTHER])
        )
    if unused:
        steps.append(
            "Non utilisés : à désinstaller plutôt qu'à mettre à jour : " + _names(unused)
        )
    return steps


def install_text(update: UpdateInfo) -> str | None:
    """Return how a Marketplace item is installed, for the prompt."""
    if update.kind == KIND_HACS_OTHER:
        return (
            "installé via HACS comme carte ou ressource frontend seulement : aucune "
            "intégration Python de ce projet n'est installée, donc les parties des notes "
            "qui concernent l'intégration ne s'appliquent pas"
        )
    if update.kind == KIND_HACS_INTEGRATION:
        return f"intégration installée via HACS (domaine {update.integration_domain})"
    return None


def merge_releases(
    releases: list[dict[str, Any]],
    installed: str | None,
    latest: str | None,
    min_count: int = 2,
) -> str | None:
    """Join the GitHub releases newer than installed, up to latest, newest first.

    `releases` are items of the GitHub API (tag_name, name, body, draft,
    prerelease). Returns None when fewer than `min_count` releases are in
    range: by default two, as Home Assistant already gives the notes of the
    latest one.
    """
    old, new = parse_version(installed), parse_version(latest)
    if not old or not new:
        return None
    kept: list[tuple[tuple[int, ...], str]] = []
    for release in releases:
        if release.get("draft") or release.get("prerelease"):
            continue
        tag = release.get("tag_name") or release.get("name") or ""
        version = parse_version(tag)
        if not version or not old < version <= new:
            continue
        body = (release.get("body") or "").strip()
        kept.append((version, f"## {tag}\n\n{body or '(pas de notes)'}"))
    if len(kept) < min_count:
        return None
    kept.sort(key=lambda item: item[0], reverse=True)
    return "\n\n".join(text for _, text in kept)


_SECTION_RE = re.compile(r"^###\s", re.MULTILINE)


def _level_of(heading: str) -> str | None:
    for mark, level in (("🔴", "red"), ("🟡", "yellow"), ("🟢", "green"), ("⚠️", "warn")):
        if mark in heading:
            return level
    if "ordre" in heading.lower():
        return "order"
    return None


def _split_items(lines: list[str]) -> list[list[str]]:
    """Group a section's lines into items: a bullet and its indented lines."""
    items: list[list[str]] = []
    for line in lines:
        if line.startswith(("- ", "* ")) or not items:
            items.append([line])
        else:
            items[-1].append(line)
    return items


def _mentioned(update: UpdateInfo, text: str) -> bool:
    lowered = text.lower()
    if update.name.lower() in lowered:
        return True
    versions = [v for v in (update.installed_version, update.latest_version) if v]
    return len(versions) == 2 and all(v.lower() in lowered for v in versions)


def _drop_unused(section: str, updates: list[UpdateInfo], unused: list[UpdateInfo]) -> str:
    """Remove from a 🔴, 🟡 or 🟢 section the lines about unused items only."""
    heading, _, rest = section.partition("\n")
    if _level_of(heading) not in ("red", "yellow", "green"):
        return section
    kept = []
    for item in _split_items(rest.split("\n")):
        named = [u for u in updates if _mentioned(u, "\n".join(item))]
        if named and all(u in unused for u in named):
            continue
        kept.append(item)
    return heading + "\n" + "\n".join(line for item in kept for line in item)


def enforce_levels(body: str, updates: list[UpdateInfo]) -> str:
    """Check the AI's classification and fix it locally.

    * An update with floor_reasons found in 🟢 is moved to 🟡, with the reason.
      If its 🟢 line names other updates too, the line stays and a 🟡 line is
      added for it.
    * Updates the AI did not mention at all are listed at the end.
    * Any text before the first section (an introduction) is dropped.
    * Announced migrations are added to "⚠️ À savoir" with the notes' own words,
      even when the AI mentions them: its summary may drop or invent details.
    * Unused items are taken out of 🔴, 🟡 and 🟢: they are to be removed.
    """
    parts = _SECTION_RE.split(body)
    intro, sections = parts[0], ["### " + part for part in parts[1:]]
    if sections:
        # The prompt forbids an introduction: drop any text before the first section.
        intro = ""
    floored = [u for u in updates if u.floor_reasons]
    unused = [u for u in updates if u.usage_status in USAGE_LABELS_FR]
    if unused:
        # Unused items are to be removed: they only belong to "⚠️ À savoir".
        sections = [_drop_unused(section, updates, unused) for section in sections]
    moved: list[str] = []
    new_sections: list[str] = []
    for section in sections:
        heading, _, rest = section.partition("\n")
        if _level_of(heading) != "green":
            new_sections.append(section)
            continue
        kept_items: list[list[str]] = []
        for item in _split_items(rest.split("\n")):
            text = "\n".join(item)
            named = [u for u in updates if _mentioned(u, text)]
            low = [u for u in named if u in floored]
            if not low:
                kept_items.append(item)
                continue
            if len(named) == 1:
                upd = low[0]
                first = item[0].rstrip()
                moved.append(
                    "\n".join(
                        [f"{first} _(reclassé 🟡 par le contrôle local : "
                         f"{'; '.join(upd.floor_reasons)})_", *item[1:]]
                    ).rstrip()
                )
            else:
                kept_items.append(item)
                moved += [
                    f"- **{u.name} ({u.version_change})** — _reclassé 🟡 par le contrôle local "
                    f"(voir aussi 🟢) : {'; '.join(u.floor_reasons)}_"
                    for u in low
                ]
        new_sections.append(
            heading + "\n" + "\n".join(line for item in kept_items for line in item)
        )

    if moved:
        index = next(
            (i for i, sec in enumerate(new_sections) if _level_of(sec.partition("\n")[0]) == "yellow"),
            None,
        )
        if index is None:
            index = next(
                (i for i, sec in enumerate(new_sections)
                 if _level_of(sec.partition("\n")[0]) in ("green", "order")),
                len(new_sections),
            )
            new_sections.insert(index, "### 🟡 À surveiller\n")
        new_sections[index] = new_sections[index].rstrip("\n") + "\n" + "\n".join(moved) + "\n"

    # Announced migrations always appear in "⚠️ À savoir", with the notes' own words.
    migrations = [u for u in updates if u.migration_excerpt]
    if migrations:
        warn = next(
            (i for i, sec in enumerate(new_sections) if _level_of(sec.partition("\n")[0]) == "warn"),
            None,
        )
        if warn is None:
            new_sections.insert(0, "### ⚠️ À savoir\n")
            warn = 0
        lines = [
            migration_line(u)
            for u in migrations
            if (u.migration_excerpt_fr or u.migration_excerpt) not in new_sections[warn]
        ]
        if lines:
            new_sections[warn] = new_sections[warn].rstrip("\n") + "\n" + "\n".join(lines) + "\n"

    result = intro + "\n".join(sec.rstrip("\n") + "\n" for sec in new_sections)
    missing = [u for u in updates if not _mentioned(u, result)]
    if missing:
        result = result.rstrip() + "\n\n### ❔ Non traités par l'IA\n" + "\n".join(
            f"- **{u.name} ({u.version_change})** : "
            f"{'; '.join(u.reasons) if u.reasons else 'aucun signal local'}."
            for u in missing
        )
    return result.strip()


PROMPT_INTRO = """Tu es un expert Home Assistant. Rédige, en français et en Markdown, l'audit \
des mises à jour ci-dessous pour l'installation de l'utilisateur.

Règles :
- Appuie-toi uniquement sur les notes de version fournies (déjà limitées aux versions \
plus récentes que celle installée) et sur les usages listés. N'invente rien : si une \
information manque, dis-le.
- Pour CHAQUE mise à jour, dis ce qu'elle apporte ou améliore concrètement, puis son \
impact sur l'installation.
- Traite en priorité les avertissements (« Avertissements » ci-dessous, blocs WARNING / \
CAUTION, projet archivé ou plus maintenu) : explique la conséquence et ce qu'il faut prévoir.
- Signale les intégrations et cartes installées mais utilisées nulle part (« Utilisation »), \
en proposant de les désinstaller.
- Cite les dashboards, automatisations et scripts réellement touchés quand ils sont listés.
- Compare toute exigence de version (Supervisor, Core, OS, DSM…) aux versions installées \
données dans « Installation ». Une exigence déjà remplie n'est PAS une action : \
n'en parle pas. Ne demande jamais de mettre à jour ce qui l'est déjà.
- Respecte le « Niveau minimum » indiqué pour une MAJ : ne la classe jamais en 🟢.
- Pour une intégration, regarde la liste de ses entités avant de juger un impact : \
un changement qui ne touche pas ces entités ne concerne pas l'utilisateur (dis-le).
- Quand les notes couvrent plusieurs versions, résume toutes les versions, pas seulement \
la dernière.
- Signale toujours : correctifs de sécurité (avec le nombre de CVE), réglages à vérifier \
avant de démarrer, redémarrage d'hôte ou d'appareil, coupure d'appareils pendant la MAJ, \
nouveautés activées par défaut (dis comment les désactiver si les notes l'indiquent).
- Une migration, une fusion ou un remplacement annoncé (« migration guide », « will be \
merged », « will be replaced »…) est IMPORTANT : mets-le dans « ⚠️ À savoir » et détaille ce qui \
va changer, quand, et ce que l'utilisateur devra faire.
- Les « Exigences vérifiées localement » font foi. Les exigences déjà remplies ont été \
retirées des notes : n'en parle pas.
- Pour Home Assistant Core, détaille un par un les changements de « Concerne tes \
intégrations » (intégration, ce qui change, impact), en sous-puces, même si la MAJ est en 🟢 ; \
résume le reste en une phrase.
- Une seule MAJ par ligne, avec son nom exact tel qu'écrit ci-dessous.
- N'écris jamais qu'une MAJ est « majeure », « transparente », « sans impact » ou \
« obligatoire » si les notes ne le disent pas ; le « Type de version » donné ci-dessous fait foi. \
Ces MAJ ne sont PAS encore installées : écris « corrige », « apporte », jamais « a été appliqué ».
- Les éléments installés mais non utilisés ne vont QUE dans « ⚠️ À savoir » (à désinstaller) : \
ne les classe pas en 🔴, 🟡 ou 🟢.
- Tout le rapport est en français : traduis ce que tu cites des notes, sauf les noms propres, \
les entités et les versions.
- Tutoie l'utilisateur (« tu », « ton installation »), jamais « vous ».
- N'écris « Action : … » que s'il y a vraiment quelque chose à faire ; sinon, omets-le. \
Une précaution générale ou un simple constat n'est pas une action.
- Phrases courtes et concrètes. Pas d'introduction ni de conclusion.

Produis exactement ces sections, dans cet ordre (omets une section vide) :
### ⚠️ À savoir
(projets archivés, migrations ou fusions annoncées, avertissements importants, éléments \
installés mais non utilisés)
### 🔴 Prudence
(MAJ qui peuvent casser quelque chose ou couper des appareils)
### 🟡 À surveiller
(redémarrage de service, comportement qui change, nouveautés à configurer)
### 🟢 Sans risque notable
(une ligne par MAJ : ce qu'elle apporte)
### Ordre conseillé
(reprends l'« Ordre de base » fourni : tu peux détailler chaque étape et citer les \
précautions, mais pas changer l'ordre)

Format d'un point 🔴 ou 🟡 :
- **Nom (version installée → nouvelle)** — Apporte : … Impact : … Action : … (seulement si nécessaire)
Format d'un point 🟢 :
- **Nom (version installée → nouvelle)** : ce qu'elle apporte.

Ne fais pas de section sur les redémarrages : elle est ajoutée automatiquement au rapport.
"""


BUMP_LABELS_FR = {
    "major": "majeure",
    "minor": "mineure",
    "patch": "correctif",
    "unknown": "inconnu",
}

SYSTEM_LABELS_FR = {
    "core": "Home Assistant Core",
    "supervisor": "Supervisor",
    "os": "Home Assistant OS",
}


def system_text(system: dict[str, str] | None) -> str:
    """Return the installed versions of the HA system, in French."""
    known = [f"{SYSTEM_LABELS_FR.get(key, key)} {value}" for key, value in (system or {}).items() if value]
    return ", ".join(known) if known else "versions non disponibles"


def build_prompt(
    updates: list[UpdateInfo],
    max_chars: int = MAX_PROMPT_CHARS,
    system: dict[str, str] | None = None,
) -> str:
    """Build the instructions sent to the AI Task entity, for every update."""
    order = "\n".join(f"{i}. {step}" for i, step in enumerate(recommended_order(updates), 1))
    parts = [
        PROMPT_INTRO,
        f"\nInstallation (versions installées) : {system_text(system)}.",
        f"\nOrdre de base :\n{order}",
        f"\nTu dois écrire une ligne pour CHACUNE de ces {len(updates)} MAJ, sans en sauter "
        f"aucune (hors Home Assistant compris) : {_names(updates)}.",
        f"\n{len(updates)} MAJ à analyser :\n",
    ]
    per_update = max(
        800, min(MAX_NOTES_CHARS, (max_chars - len(PROMPT_INTRO)) // max(len(updates), 1) - 400)
    )
    # Updates with signals first, so the budget cut never drops them.
    ordered = sorted(updates, key=lambda u: not u.significant)
    for upd in ordered:
        block = [
            f"\n---\n## {upd.name} ({upd.version_change})",
            f"Type : {KIND_LABELS_FR.get(upd.kind, upd.kind)}",
            f"Type de version : {BUMP_LABELS_FR[version_bump(upd.installed_version, upd.latest_version)]}",
            f"Signaux détectés : {'; '.join(upd.reasons) or 'aucun'}",
            f"Utilisation : {usage_text(upd)}",
        ]
        if upd.floor_reasons:
            block.append(f"Niveau minimum : 🟡 ({'; '.join(upd.floor_reasons)})")
        if text := install_text(upd):
            block.append(f"Installation : {text}")
        if upd.entity_count:
            more = f" (+{upd.entity_count - len(upd.entities)} autres)" if upd.entity_count > len(upd.entities) else ""
            block.append(f"Entités ({upd.entity_count}) : {', '.join(upd.entities)}{more}")
        unmet = [line for line in upd.requirements if not is_met_requirement(line)]
        if unmet:
            block.append("Exigences vérifiées localement : " + " ; ".join(unmet))
        if upd.relevant_changes:
            block.append(
                f"Concerne tes intégrations ({len(upd.relevant_changes)} changement(s) "
                f"sur {upd.relevant_total}) :\n"
                + "\n".join(f"- {line}" for line in upd.relevant_changes)
            )
        elif upd.kind == KIND_CORE and upd.relevant_total:
            block.append(
                f"Concerne tes intégrations : aucun des {upd.relevant_total} changements "
                "ne touche une intégration que tu utilises"
            )
        prompt_flags = [flag for flag in upd.local_flags if not is_met_requirement(flag)]
        if prompt_flags:
            block.append("Relevé localement : " + " ; ".join(prompt_flags))
        if upd.alerts:
            block.append("Avertissements : " + " | ".join(upd.alerts))
        if upd.release_url:
            block.append(f"Lien : {upd.release_url}")
        if upd.release_summary:
            block.append(f"Résumé : {hide_met_requirements(upd.release_summary, upd)}")
        notes = trim_notes(hide_met_requirements(upd.release_notes, upd), per_update)
        block.append("Notes de version :\n" + (notes or "(non disponibles)"))
        parts.append("\n".join(block))
    if items := translation_items(updates):
        parts.append(
            "\n---\nTextes à traduire : ajoute À LA FIN une section « ### Traductions » "
            "avec une ligne par texte, au format « [clé] traduction française », fidèle et "
            "complète (garde les noms propres, entités, versions et le Markdown) :\n"
            + "\n".join(f"[{key}] {text}" for key, text in items)
        )
    # The translations come last: cut the notes, never them.
    prompt = "\n".join(parts)
    if len(prompt) > max_chars and items:
        tail = parts[-1]
        return "\n".join(parts[:-1])[: max_chars - len(tail) - 1] + "\n" + tail
    return prompt[:max_chars]


def assemble_report(header: str, body: str, footer: str) -> str:
    """Join the three parts of the report."""
    return "\n\n".join(part.strip() for part in (header, body, footer) if part and part.strip())

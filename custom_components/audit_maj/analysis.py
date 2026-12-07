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
    # Filled by presort().
    significant: bool = False
    reasons: list[str] = field(default_factory=list)
    alerts: list[str] = field(default_factory=list)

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
    """Mark the update significant or minor, with the reasons, in French."""
    reasons: list[str] = []
    notes = (update.release_notes or "") + "\n" + (update.release_summary or "")
    bump = version_bump(update.installed_version, update.latest_version)

    if update.kind in (KIND_CORE, KIND_OS, KIND_SUPERVISOR):
        reasons.append("mise à jour du système Home Assistant")
    if update.kind == KIND_FIRMWARE:
        reasons.append("firmware : appareil indisponible pendant le flash")
    if update.kind == KIND_ADDON and _has_any(update.name, PROTOCOL_KEYWORDS):
        reasons.append("add-on de protocole : appareils coupés au redémarrage")
    if bump == "major":
        reasons.append("version majeure")
    if minor_steps(update.installed_version, update.latest_version) >= 3:
        reasons.append("plusieurs versions sautées")
    if _has_any(notes, RISK_KEYWORDS):
        reasons.append("les notes signalent des changements à vérifier")
    if _has_any(notes, SECURITY_KEYWORDS):
        reasons.append("correctif de sécurité mentionné")
    if _ARCHIVED_RE.search(notes):
        reasons.append("projet archivé ou plus maintenu")
    update.alerts = extract_alerts(update.release_notes)
    if update.alerts:
        reasons.append("avertissement important dans les notes")
    if update.kind == KIND_OTHER and not update.release_notes:
        # Hosts outside HA (NAS, hypervisor) may reboot; keep them visible.
        if _has_any(notes, ("reboot", "redémarr", "kernel", "package")):
            reasons.append("hôte externe : redémarrage possible")
    # Being used is not a risk by itself: it only matters next to another signal.
    if reasons and update.usages:
        reasons.append("éléments utilisés dans ta configuration")

    update.reasons = reasons
    update.significant = bool(reasons)
    return update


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
    for upd in updates:
        if upd.usage_status in USAGE_LABELS_FR:
            lines.append(f"- **{upd.name}** : {USAGE_LABELS_FR[upd.usage_status]}.")
    return lines


def usage_text(update: UpdateInfo) -> str:
    """Return where an update is used, in French, for the prompt."""
    if update.usage_status in USAGE_LABELS_FR:
        return USAGE_LABELS_FR[update.usage_status]
    if update.usages:
        return "; ".join(
            f"{item} ({', '.join(refs[:3])})" for item, refs in list(update.usages.items())[:15]
        )
    return "non vérifié"


def report_footer(updates: list[UpdateInfo], include_minor: bool = True) -> str:
    """Return the sections computed locally: minor list, restarts, unread notes."""
    lines: list[str] = []
    minor = [u.name for u in updates if not u.significant]
    if include_minor and minor:
        lines += ["### 🟢 Sans risque notable", ", ".join(sorted(minor, key=str.lower)), ""]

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
    return "\n".join(lines)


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
- Phrases courtes et concrètes. Pas d'introduction ni de conclusion.

Produis exactement ces sections, dans cet ordre (omets une section vide) :
### ⚠️ À savoir
(projets archivés, avertissements importants, éléments installés mais non utilisés)
### 🔴 Prudence
(MAJ qui peuvent casser quelque chose ou couper des appareils)
### 🟡 À surveiller
(redémarrage de service, comportement qui change, nouveautés à configurer)
### 🟢 Sans risque notable
(une ligne par MAJ : ce qu'elle apporte)
### Ordre conseillé
(liste numérotée qui commence par une sauvegarde complète)

Format d'un point 🔴 ou 🟡 :
- **Nom (version installée → nouvelle)** — Apporte : … Impact : … Action : …
Format d'un point 🟢 :
- **Nom (version installée → nouvelle)** : ce qu'elle apporte.

Ne fais pas de section sur les redémarrages : elle est ajoutée automatiquement au rapport.
"""


def build_prompt(updates: list[UpdateInfo], max_chars: int = MAX_PROMPT_CHARS) -> str:
    """Build the instructions sent to the AI Task entity, for every update."""
    parts = [PROMPT_INTRO, f"\n{len(updates)} MAJ à analyser :\n"]
    per_update = max(
        800, min(MAX_NOTES_CHARS, (max_chars - len(PROMPT_INTRO)) // max(len(updates), 1) - 400)
    )
    # Updates with signals first, so the budget cut never drops them.
    ordered = sorted(updates, key=lambda u: not u.significant)
    for upd in ordered:
        block = [
            f"\n---\n## {upd.name} ({upd.version_change})",
            f"Type : {KIND_LABELS_FR.get(upd.kind, upd.kind)}",
            f"Signaux détectés : {'; '.join(upd.reasons) or 'aucun'}",
            f"Utilisation : {usage_text(upd)}",
        ]
        if upd.alerts:
            block.append("Avertissements : " + " | ".join(upd.alerts))
        if upd.release_url:
            block.append(f"Lien : {upd.release_url}")
        if upd.release_summary:
            block.append(f"Résumé : {upd.release_summary}")
        notes = trim_notes(upd.release_notes, per_update)
        block.append("Notes de version :\n" + (notes or "(non disponibles)"))
        parts.append("\n".join(block))
    return "\n".join(parts)[:max_chars]


def assemble_report(header: str, body: str, footer: str) -> str:
    """Join the three parts of the report."""
    return "\n\n".join(part.strip() for part in (header, body, footer) if part and part.strip())

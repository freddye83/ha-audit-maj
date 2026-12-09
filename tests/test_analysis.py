"""Tests for the pure analysis helpers (no Home Assistant needed)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys

_PATH = Path(__file__).parents[1] / "custom_components" / "audit_maj" / "analysis.py"
_SPEC = importlib.util.spec_from_file_location("audit_maj_analysis", _PATH)
analysis = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = analysis
_SPEC.loader.exec_module(analysis)

UpdateInfo = analysis.UpdateInfo


def _upd(**kwargs) -> UpdateInfo:
    base = {"entity_id": "update.x", "title": "X", "installed_version": "1.0.0", "latest_version": "1.0.1"}
    base.update(kwargs)
    return UpdateInfo(**base)


def test_parse_version():
    assert analysis.parse_version("v6.2.2") == (6, 2, 2)
    assert analysis.parse_version("2.14.3-1") == (2, 14, 3)
    assert analysis.parse_version("9.2.0-11289") == (9, 2, 0)
    assert analysis.parse_version(None) == ()


def test_version_bump():
    assert analysis.version_bump("v4.2.1", "v5.4.3") == "major"
    assert analysis.version_bump("v6.0.0", "v6.2.2") == "minor"
    assert analysis.version_bump("2.14.3-1", "2.14.4-1") == "patch"
    # Calendar versions: a new month is not a major release.
    assert analysis.version_bump("2026.11.4", "2026.12.1") == "minor"
    assert analysis.version_bump("2026.12.0", "2026.12.1") == "patch"
    assert analysis.version_bump("x", "y") == "unknown"


def test_minor_steps():
    assert analysis.minor_steps("v3.18.1", "v3.24.0") == 6
    assert analysis.minor_steps("2026.11.4", "2026.12.1") == 0


def test_presort_minor_card_is_not_significant():
    upd = analysis.presort(
        _upd(kind=analysis.KIND_HACS_OTHER, installed_version="v2.2.3", latest_version="v2.2.4",
             release_notes="### Fixed\n- Tooltip alignment")
    )
    assert not upd.significant
    assert upd.reasons == []


def test_presort_daikin_breaking_change():
    notes = (
        "### Changed\n- The climate entities 6.0.0 and 6.0.1 created for the other targets "
        "are removed on upgrade. Update dashboards and automations that used them."
    )
    upd = analysis.presort(
        _upd(kind=analysis.KIND_HACS_INTEGRATION, installed_version="v6.0.0",
             latest_version="v6.2.2", release_notes=notes,
             usages={"automation.chauffage": ["climate.altherma"]})
    )
    assert upd.significant
    assert "les notes signalent des changements à vérifier" in upd.reasons
    assert "éléments utilisés dans ta configuration" in upd.reasons


def test_usage_alone_is_not_a_risk():
    upd = analysis.presort(_upd(kind=analysis.KIND_HACS_INTEGRATION, release_notes="### Fixed\n- typo",
                                usages={"automation.a": ["sensor.b"]}))
    assert not upd.significant


def test_presort_firmware_and_protocol_addon():
    assert analysis.presort(_upd(kind=analysis.KIND_FIRMWARE)).significant
    assert analysis.presort(_upd(kind=analysis.KIND_ADDON, title="Z-Wave JS")).significant
    assert not analysis.presort(_upd(kind=analysis.KIND_ADDON, title="Piper")).significant


def test_presort_external_host_packages():
    upd = analysis.presort(
        _upd(kind=analysis.KIND_OTHER, release_summary="11 package update(s) pending: 8 from Proxmox")
    )
    assert upd.significant


def test_trim_notes_keeps_breaking_first():
    notes = "## Fixed\n" + "x" * 5000 + "\n## Breaking changes\n- option foo removed\n## Added\n" + "y" * 5000
    trimmed = analysis.trim_notes(notes, 2000)
    assert trimmed.startswith("## Breaking changes")
    assert len(trimmed) < 2200
    assert trimmed.endswith("[notes tronquées]")


def test_find_entity_refs():
    text = "Rename sensor.device_health_offline; see https://github.com/a.b and daikin_onecta.set_schedule_data"
    refs = analysis.find_entity_refs(text, {"sensor", "daikin_onecta"})
    assert refs == {"sensor.device_health_offline", "daikin_onecta.set_schedule_data"}


def test_report_footer_and_fallback():
    updates = [
        analysis.presort(_upd(entity_id="update.card", title="Mushroom", kind=analysis.KIND_HACS_OTHER,
                              release_notes="fix")),
        analysis.presort(_upd(entity_id="update.zw", title="Z-Wave JS", kind=analysis.KIND_ADDON)),
        analysis.presort(_upd(entity_id="update.daikin", title="Daikin Onecta",
                              kind=analysis.KIND_HACS_INTEGRATION, installed_version="5.0",
                              latest_version="6.0", release_notes="breaking")),
    ]
    footer = analysis.report_footer(updates)
    assert "### 🟢 Sans risque notable\nMushroom" in footer
    assert "🟢" not in analysis.report_footer(updates, include_minor=False)
    assert "Home Assistant : oui (1 MAJ : Daikin Onecta)" in footer
    assert "Add-ons redémarrés : Z-Wave JS" in footer
    assert "Notes de version non lues : Z-Wave JS" in footer
    body = analysis.fallback_body(updates)
    assert "Analyse IA indisponible" in body
    assert "**Daikin Onecta (5.0 → 6.0)**" in body


def test_build_prompt_all_updates_significant_first_and_bounded():
    updates = [
        analysis.presort(_upd(title="Mushroom", kind=analysis.KIND_HACS_OTHER, release_notes="fix",
                              usage_status="used", usages={"dashboard « Home »": ["carte"]})),
        analysis.presort(_upd(title="Storage Monitor", kind=analysis.KIND_HACS_OTHER,
                              installed_version="v4.2.1", latest_version="v5.4.3",
                              release_notes="z" * 50_000)),
        analysis.presort(_upd(title="ARP-Scan", kind=analysis.KIND_HACS_INTEGRATION,
                              usage_status="not_configured")),
    ]
    prompt = analysis.build_prompt(updates, max_chars=20_000)
    assert prompt.index("Storage Monitor (v4.2.1 → v5.4.3)") < prompt.index("Mushroom (")
    assert "Utilisation : dashboard « Home » (carte)" in prompt
    assert "Utilisation : installé mais pas configuré" in prompt
    assert "Apporte" in prompt
    assert len(prompt) <= 20_000


def test_notes_since_cuts_old_versions():
    notes = (
        "# Changelog\n\n> [!WARNING]\n> Requires Supervisor 2026.07.1.\n\n"
        "## 2026.12.1 - 2026-12-04\n- new\n\n## 2026.11.4 - 2026-11-27\n- old\n\n"
        "## 2.0.4\n**Please read the breaking changes**\n"
    )
    kept = analysis.notes_since(notes, "2026.11.4")
    assert "2026.12.1" in kept and "Requires Supervisor" in kept
    assert "2026.11.4" not in kept and "breaking" not in kept


def test_notes_since_ignores_sub_headings_and_brackets():
    notes = (
        "## [1.13.0]\n### Z-Wave JS 15.34.0 / Server 3.13.0\n- a\n"
        "## [1.12.0]\n### Z-Wave JS 1.0.0\n- b\n## [1.11.0]\n- c\n"
    )
    kept = analysis.notes_since(notes, "1.11.0")
    assert "1.12.0" in kept and "- b" in kept and "- c" not in kept
    assert analysis.notes_since("no headings", "1.0") == "no headings"


def test_archived_project_and_alerts():
    notes = (
        "# v2.2.4\n\n> [!CAUTION]\n> ## This project is archived and no longer maintained\n"
        "> A paid licence is now required.\n\n### Bug Fixes\n* archived\n"
    )
    upd = analysis.presort(_upd(title="apexcharts-card", kind=analysis.KIND_HACS_OTHER,
                                release_notes=notes, usage_status="used"))
    assert upd.significant
    assert "projet archivé ou plus maintenu" in upd.reasons
    assert upd.alerts and "paid licence" in upd.alerts[0]
    unused = _upd(title="ARP-Scan", kind=analysis.KIND_HACS_INTEGRATION, usage_status="not_configured")
    lines = analysis.attention_lines([upd, unused])
    assert lines[0].startswith("- **apexcharts-card (1.0.0 → 1.0.1)** : This project is archived")
    assert "pas configuré" in lines[1]
    assert "### ⚠️ À savoir" in analysis.fallback_body([upd, unused])


def test_header_no_updates():
    assert "tout est à jour" in analysis.report_header([], "7 décembre 2026")


def test_feature_no_longer_maintained_is_not_an_archived_project():
    notes = "VS360HD support video streaming only in Live View. Other applications remain accessible but are no longer maintained."
    upd = analysis.presort(_upd(kind=analysis.KIND_OTHER, release_notes=notes))
    assert "projet archivé ou plus maintenu" not in upd.reasons


def test_floor_reasons_and_local_flags():
    proto = analysis.presort(_upd(title="Z-Wave JS", kind=analysis.KIND_ADDON))
    assert analysis.REASON_PROTOCOL in proto.floor_reasons
    contacts = analysis.presort(
        _upd(title="Synology Contacts", kind=analysis.KIND_OTHER,
             release_notes="Fixed security vulnerabilities (CVE-2026-87754, CVE-2026-114225).")
    )
    assert analysis.REASON_SECURITY in contacts.floor_reasons
    assert contacts.local_flags == ["corrige 2 faille(s) de sécurité (CVE)"]
    flasher = analysis.presort(
        _upd(title="ZigStar Flasher", kind=analysis.KIND_ADDON,
             release_notes="## 0.7.0\n**Settings changed: check them before you start the add-on.**")
    )
    assert analysis.REASON_SETTINGS in flasher.floor_reasons
    proxmox = analysis.presort(
        _upd(title="Proxmox", kind=analysis.KIND_OTHER, release_notes="New kernel 7.0.14-32")
    )
    assert analysis.REASON_REBOOT in proxmox.floor_reasons
    plain = analysis.presort(_upd(release_notes="### Fixed\n- typo"))
    assert plain.floor_reasons == [] and plain.local_flags == []


def test_recommended_order():
    ups = [
        _upd(title="Proxmox", kind=analysis.KIND_OTHER),
        _upd(title="800 Series Firmware", kind=analysis.KIND_FIRMWARE),
        _upd(title="Z-Wave JS", kind=analysis.KIND_ADDON),
        _upd(title="Daikin", kind=analysis.KIND_HACS_INTEGRATION, integration_domain="daikin"),
        _upd(title="apexcharts-card", kind=analysis.KIND_HACS_OTHER),
    ]
    steps = analysis.recommended_order(ups)
    assert "NVM" in steps[0]
    text = "\n".join(steps)
    assert text.index("Z-Wave JS") < text.index("800 Series") < text.index("Daikin")
    assert text.index("apexcharts") < text.index("Proxmox")
    assert "un seul redémarrage" in text


def test_merge_releases():
    releases = [
        {"tag_name": "v6.2.2", "body": "fix c"},
        {"tag_name": "v6.2.1", "body": "stricter set_schedule_data"},
        {"tag_name": "v6.2.0", "body": "energy statistics"},
        {"tag_name": "v6.3.0-beta", "body": "beta", "prerelease": True},
        {"tag_name": "v6.0.0", "body": "old"},
    ]
    merged = analysis.merge_releases(releases, "v6.1.0", "v6.2.2")
    assert merged.index("v6.2.2") < merged.index("v6.2.1") < merged.index("v6.2.0")
    assert "old" not in merged and "beta" not in merged
    assert analysis.merge_releases(releases[:1], "v6.2.1", "v6.2.2") is None


def test_build_prompt_system_floor_and_entities():
    daikin = analysis.presort(
        _upd(title="Daikin", kind=analysis.KIND_HACS_INTEGRATION, integration_domain="daikin",
             installed_version="v5.0.0", latest_version="v6.2.2",
             entities=["climate.salon_room_temperature"], entity_count=8)
    )
    card = analysis.presort(_upd(title="Device Health", kind=analysis.KIND_HACS_OTHER))
    prompt = analysis.build_prompt(
        [daikin, card], system={"core": "2026.12.0", "supervisor": "2026.12.0", "os": "17.0"}
    )
    assert "Supervisor 2026.12.0" in prompt
    assert "Niveau minimum : 🟡 (version majeure)" in prompt
    assert "climate.salon_room_temperature (+7 autres)" in prompt
    assert "carte ou ressource frontend seulement" in prompt
    assert "Ordre de base" in prompt


def test_enforce_levels_moves_and_lists_missing():
    zwave = analysis.presort(_upd(title="Z-Wave JS", kind=analysis.KIND_ADDON,
                                  installed_version="1.11.0", latest_version="1.12.0"))
    syno = analysis.presort(_upd(title="Synology Contacts", kind=analysis.KIND_OTHER,
                                 release_notes="CVE-2026-1234 fixed"))
    drive = analysis.presort(_upd(title="Synology Drive", kind=analysis.KIND_OTHER))
    card = analysis.presort(_upd(title="Mushroom", kind=analysis.KIND_HACS_OTHER))
    hidden = analysis.presort(_upd(title="Oublié", kind=analysis.KIND_HACS_OTHER,
                                   installed_version="3.3.3", latest_version="3.3.4"))
    body = (
        "### 🔴 Prudence\n- **Autre** — rien\n\n"
        "### 🟢 Sans risque notable\n"
        "- **Z-Wave JS (1.11.0 → 1.12.0)** : améliore le flash.\n"
        "- **Synology Drive et Synology Contacts** : correctifs.\n"
        "- **Mushroom** : corrections.\n\n"
        "### Ordre conseillé\n1. Sauvegarde"
    )
    out = analysis.enforce_levels(body, [zwave, syno, drive, card, hidden])
    yellow = out.index("### 🟡")
    green = out.index("### 🟢")
    assert analysis.REASON_PROTOCOL in out[yellow:green]
    assert "Z-Wave JS" not in out[green:out.index("### Ordre")]
    assert "Synology Drive et Synology Contacts" in out[green:]
    assert "**Synology Contacts" in out[yellow:green]
    assert "Mushroom" in out[green:]
    assert out.index("### 🔴") < yellow < green
    assert "### ❔ Non traités par l'IA\n- **Oublié" in out


def test_footer_flags():
    syno = analysis.presort(_upd(title="Synology Contacts", kind=analysis.KIND_OTHER,
                                 release_notes="CVE-2026-1 CVE-2026-2"))
    syno.release_notes = "x"
    footer = analysis.report_footer([syno], include_minor=False)
    assert "### 🔎 Relevé automatiquement" in footer
    assert "corrige 0" not in footer


def test_reboot_and_settings_ignored_on_cards():
    card = analysis.presort(
        _upd(title="Internet Box Card", kind=analysis.KIND_HACS_OTHER,
             release_notes="- Add a reboot button for the box\n- Settings changed for DOCSIS")
    )
    assert analysis.REASON_REBOOT not in card.reasons
    assert analysis.REASON_SETTINGS not in card.reasons
    assert card.floor_reasons == []


def test_default_and_migration_flags():
    pronote = analysis.presort(
        _upd(kind=analysis.KIND_HACS_INTEGRATION, integration_domain="pronote",
             release_notes="Discussions are now enabled by default.")
    )
    assert analysis.REASON_DEFAULT in pronote.floor_reasons
    renamer = analysis.presort(
        _upd(title="Entity Renamer", kind=analysis.KIND_HACS_OTHER,
             release_notes="Added a migration guide for the future integration merge.")
    )
    assert analysis.REASON_MIGRATION in renamer.floor_reasons
    assert any("migration" in flag for flag in renamer.local_flags)


def test_system_update_without_notes_is_not_green():
    core = analysis.presort(_upd(title="Home Assistant Core", kind=analysis.KIND_CORE,
                                 installed_version="2026.12.0", latest_version="2026.12.1"))
    assert analysis.REASON_UNREAD in core.floor_reasons
    core_read = analysis.presort(_upd(title="Home Assistant Core", kind=analysis.KIND_CORE,
                                      release_notes="- Fix zha"))
    assert analysis.REASON_UNREAD not in core_read.floor_reasons


def test_unused_items_left_out_of_order():
    jelly = _upd(title="JellyHA", kind=analysis.KIND_HACS_INTEGRATION, usage_status="unused")
    daikin = _upd(title="Daikin", kind=analysis.KIND_HACS_INTEGRATION, usage_status="used")
    steps = analysis.recommended_order([jelly, daikin])
    hacs = next(step for step in steps if step.startswith("Intégrations HACS"))
    assert "JellyHA" not in hacs and "Daikin" in hacs
    assert steps[-1] == "Non utilisés : à désinstaller plutôt qu'à mettre à jour : JellyHA"


def test_enforce_levels_drops_introduction():
    upd = analysis.presort(_upd(title="Mushroom", kind=analysis.KIND_HACS_OTHER))
    out = analysis.enforce_levels(
        "Voici l'audit de votre installation.\n\n### 🟢 Sans risque notable\n- **Mushroom** : ok",
        [upd],
    )
    assert out.startswith("### 🟢")


def test_merge_releases_single_for_system():
    releases = [{"tag_name": "2026.12.1", "body": "- Fix"}, {"tag_name": "2026.12.0", "body": "old"}]
    assert analysis.merge_releases(releases, "2026.12.0", "2026.12.1") is None
    assert analysis.merge_releases(releases, "2026.12.0", "2026.12.1", min_count=1) == "## 2026.12.1\n\n- Fix"


MATTERBRIDGE_NOTES = (
    "# Changelog\n\n> [!WARNING]\n> This release requires Supervisor **2026.07.1** or later. "
    "Update the Supervisor before updating the app.\n\n## 2026.12.1 - 2026-12-04\n\n- Updated matterbridge."
)
RENAMER_NOTES = (
    "# v4.6.2  - Entity Renamer 4.6.2\n\n\n"
    "- Add a dismissible, reopenable migration notice and guide for the planned\n"
    "  move to one Integration package. The existing card and registry workflow\n"
    "  continue unchanged; no migration action is required now.\n"
    "- State that the current Dashboard installation and card continue to work\n"
    "  during the transition. After that transition, the Dashboard listing will be\n"
    "  withdrawn from the HACS catalogue.\n"
    "- Direct administrators to make a full Home Assistant backup and follow the\n"
    "  migration guide when the next Entity Renamer HACS update appears.\n"
)


def test_requirement_already_met_and_not_met():
    upd = analysis.presort(_upd(title="Matterbridge", kind=analysis.KIND_ADDON,
                                release_notes=MATTERBRIDGE_NOTES))
    lines = analysis.check_requirements(upd, {"core": "2026.12.0", "supervisor": "2026.12.0"})
    assert lines == ["exigence Supervisor ≥ 2026.07.1 : déjà remplie (installé : 2026.12.0), rien à faire"]
    assert lines[0] in upd.local_flags
    assert upd.met_requirement_lines
    # Its warning block only stated that requirement: no more warning, no 🟡 floor for it.
    assert upd.alerts == []
    assert analysis.REASON_ALERT not in upd.floor_reasons
    prompt = analysis.build_prompt([upd], system={"supervisor": "2026.12.0"})
    # A requirement already met is hidden from the AI, notes included.
    assert "Exigences vérifiées localement :" not in prompt
    assert "2026.07.1" not in prompt
    assert "(exigence de version déjà remplie sur cette installation)" in prompt
    # It stays in the local part of the report.
    assert "déjà remplie" in analysis.report_footer([upd])
    old = analysis.presort(_upd(kind=analysis.KIND_ADDON, release_notes=MATTERBRIDGE_NOTES))
    assert "NON remplie" in analysis.check_requirements(old, {"supervisor": "2026.06.0"})[0]
    assert old.met_requirement_lines == []
    assert "Exigences vérifiées localement : exigence Supervisor ≥ 2026.07.1 : NON remplie" in (
        analysis.build_prompt([old], system={"supervisor": "2026.06.0"})
    )
    # A version without a requirement word is not a requirement.
    plain = analysis.presort(_upd(release_notes="Tested with Home Assistant 2026.12.0."))
    assert analysis.check_requirements(plain, {"core": "2026.11.0"}) == []


def test_migration_goes_to_attention_section_with_excerpt():
    renamer = analysis.presort(_upd(title="Entity Renamer", kind=analysis.KIND_HACS_OTHER,
                                    installed_version="v4.6.1", latest_version="v4.6.2",
                                    release_notes=RENAMER_NOTES))
    assert "follow the migration guide" in renamer.migration_excerpt
    assert "full Home Assistant backup" in renamer.migration_excerpt
    body = "### ⚠️ À savoir\n- **JellyHA** : inutilisé.\n\n### 🟡 À surveiller\n- **Entity Renamer (v4.6.1 → v4.6.2)** : fusion."
    out = analysis.enforce_levels(body, [renamer])
    warn = out[: out.index("### 🟡")]
    assert "**Entity Renamer (v4.6.1 → v4.6.2)** : migration, fusion ou remplacement annoncé" in warn
    # The excerpt is added even when the AI already named the project in ⚠️.
    body3 = "### ⚠️ À savoir\n- **Entity Renamer** : fusion fluide, sans perte.\n"
    out3 = analysis.enforce_levels(body3, [renamer])
    assert "Extrait des notes" in out3 and "full Home Assistant backup" in out3
    assert analysis.enforce_levels(out3, [renamer]).count("Extrait des notes") == 1
    # No attention section from the AI: one is created first.
    out2 = analysis.enforce_levels("### 🟢 Sans risque notable\n- **Entity Renamer** : ok", [renamer])
    assert out2.startswith("### ⚠️ À savoir\n- **Entity Renamer")


def test_unused_left_out_of_restarts():
    jelly = _upd(title="JellyHA", kind=analysis.KIND_HACS_INTEGRATION, usage_status="unused")
    daikin = _upd(title="Daikin", kind=analysis.KIND_HACS_INTEGRATION, usage_status="used")
    summary = analysis.restart_summary([jelly, daikin])
    assert summary["home_assistant"] == ["Daikin"]


def test_core_changes_for_installed_integrations():
    notes = (
        "- Fix ZHA group refresh ([@a] - [#100]) ([zha docs])\n"
        "- Bump pymodbus ([@b] - [#101]) ([modbus docs])\n"
        "- Fix Z-Wave and MQTT discovery ([@c] - [#102]) ([zwave_js docs]) ([mqtt docs])\n"
        "- Untagged line\n"
    )
    lines, total = analysis.core_changes_for(notes, {"zha", "mqtt", "sensor"})
    assert total == 3
    assert lines == ["zha : Fix ZHA group refresh", "mqtt : Fix Z-Wave and MQTT discovery"]
    core = analysis.presort(_upd(title="Home Assistant Core", kind=analysis.KIND_CORE,
                                 installed_version="2026.12.0", latest_version="2026.12.1",
                                 release_notes=notes))
    core.relevant_changes, core.relevant_total = lines, total
    prompt = analysis.build_prompt([core])
    assert "Concerne tes intégrations (2 changement(s) sur 3) :\n- zha : Fix ZHA group refresh" in prompt


def test_core_base_domains_ignored_and_listed_locally():
    notes = (
        "- Bump frontend to 20261205.0 ([@a] - [#1]) ([frontend docs])\n"
        "- Fix light brightness step ([@b] - [#2]) ([light docs])\n"
        "- Update homeassistant core helper ([@c] - [#3]) ([homeassistant docs])\n"
    )
    lines, total = analysis.core_changes_for(notes, {"frontend", "light", "homeassistant"})
    assert total == 3
    assert lines == ["light : Fix light brightness step"]
    core = _upd(title="Home Assistant Core", kind=analysis.KIND_CORE,
                installed_version="2026.12.0", latest_version="2026.12.1", release_notes=notes)
    core.relevant_changes, core.relevant_total = lines, total
    footer = analysis.report_footer([core])
    assert "### 🧩 Home Assistant Core (2026.12.0 → 2026.12.1) : changements qui te concernent (1 sur 3" in footer
    assert "- light : Fix light brightness step" in footer


def test_prompt_asks_for_tu_and_real_actions():
    assert "Tutoie l'utilisateur" in analysis.PROMPT_INTRO
    assert "N'écris « Action : … » que s'il y a vraiment quelque chose à faire" in analysis.PROMPT_INTRO


def test_core_link_definitions_and_bot_authors_ignored():
    notes = (
        "- Update go2rtc to v1.10.0 (@renovatebot - [#195428]) ([go2rtc docs]) (dependency)\n"
        "- Fix light step ([@b] - [#2]) ([light docs])\n"
        "[go2rtc docs]: https://www.home-assistant.io/integrations/go2rtc/\n"
        "[light docs]: https://www.home-assistant.io/integrations/light/\n"
    )
    lines, total = analysis.core_changes_for(notes, {"go2rtc", "light"})
    assert total == 2
    assert lines == ["go2rtc : Update go2rtc to v1.10.0 (dépendance)", "light : Fix light step"]


def test_migration_excerpt_short_and_actions_first():
    excerpt = analysis.migration_excerpt(RENAMER_NOTES)
    assert len(excerpt) <= 300
    assert excerpt.startswith("Direct administrators to make a full Home Assistant backup")


def test_prompt_lists_every_update_and_version_type():
    a = _upd(title="Synology Drive Server", kind=analysis.KIND_OTHER)
    b = _upd(title="Daikin", installed_version="v6.0.0", latest_version="v6.2.2")
    prompt = analysis.build_prompt([a, b])
    assert "CHACUNE de ces 2 MAJ" in prompt and "Synology Drive Server, Daikin" in prompt
    assert "Type de version : mineure" in prompt
    assert "jamais « a été appliqué »" in analysis.PROMPT_INTRO


def test_default_negations_are_not_default_on():
    assert not analysis.default_enabled("Mode absence automatique. Désactivé par défaut.")
    assert not analysis.default_enabled("It is off by default. Not enabled by default either.")
    assert analysis.default_enabled("La rotation est activée par défaut.")
    assert analysis.default_enabled("Firmware tracking is now enabled by default.")
    agenda = analysis.presort(_upd(title="Agenda", release_notes="- **Absence** : désactivé par défaut."))
    assert analysis.REASON_DEFAULT not in agenda.reasons


def test_migration_excerpt_skips_headings_and_cuts_at_sentence():
    notes = (
        "### The migration notices in the card (card-only and double-load)\n\n"
        "- The migration notice for administrators: with the integration installed, it names that copy "
        "and points to the repair in Settings → Repairs. Without the integration, a separate notice says "
        "that HACS installed only the card, that the card keeps working, and links to the README migration "
        "steps. Each notice is in English or Polish, has a × in its corner and is closed separately.\n"
    )
    excerpt = analysis.migration_excerpt(notes)
    assert not excerpt.startswith("The migration notices in the card")
    assert len(excerpt) <= 300
    assert excerpt.endswith(". …")


def test_unused_items_dropped_from_levels():
    arp = _upd(title="ARP-Scan Device Tracker", usage_status="unused",
               installed_version="2.3.0", latest_version="2.3.1")
    piper = _upd(title="Piper", installed_version="2.5.4", latest_version="2.5.5")
    body = (
        "### ⚠️ À savoir\n- **ARP-Scan Device Tracker** : inutilisé, à désinstaller.\n"
        "### 🟢 Sans risque notable\n- **ARP-Scan Device Tracker (2.3.0 → 2.3.1)** : optimisation.\n"
        "- **Piper (2.5.4 → 2.5.5)** : voix.\n"
    )
    out = analysis.enforce_levels(body, [arp, piper])
    green = out[out.index("### 🟢"):]
    assert "ARP-Scan" not in green and "Piper" in green
    assert "ARP-Scan" in out[: out.index("### 🟢")]
    assert "ne les classe pas en 🔴, 🟡 ou 🟢" in analysis.PROMPT_INTRO


def test_translations_requested_and_applied():
    renamer = analysis.presort(_upd(title="Entity Renamer", kind=analysis.KIND_HACS_OTHER,
                                    installed_version="v4.6.1", latest_version="v4.6.2",
                                    release_notes=RENAMER_NOTES))
    core = _upd(title="Home Assistant Core", kind=analysis.KIND_CORE,
                installed_version="2026.12.0", latest_version="2026.12.1")
    core.relevant_changes = ["light : Fix light step", "mqtt : Fix MQTT subscriptions"]
    core.relevant_total = 5
    updates = [renamer, core]
    prompt = analysis.build_prompt(updates)
    assert "### Traductions" in prompt
    assert "[M0] Direct administrators" in prompt and "[C1000] Fix light step" in prompt
    body = (
        "### ⚠️ À savoir\n- **Entity Renamer** : fusion annoncée.\n"
        "### Ordre conseillé\n1. Sauvegarde\n"
        "### Traductions\n[M0] Les administrateurs doivent faire une sauvegarde complète.\n"
        "[C1000] Corrige le pas des lumières\n"
    )
    body = analysis.extract_translations(body, updates)
    assert "Traductions" not in body and "[M0]" not in body
    out = analysis.enforce_levels(body, updates)
    assert "Extrait des notes (traduit) : « Les administrateurs doivent faire une sauvegarde complète. »" in out
    footer = analysis.report_footer(updates)
    assert "- light : Corrige le pas des lumières" in footer
    # A line the AI did not translate stays in English.
    assert "- mqtt : Fix MQTT subscriptions" in footer
    assert "traduit des notes" in footer


def test_translations_kept_within_prompt_budget():
    core = _upd(title="Home Assistant Core", kind=analysis.KIND_CORE,
                release_notes="x" * 50_000)
    core.relevant_changes = ["light : Fix light step"]
    prompt = analysis.build_prompt([core], max_chars=8000)
    assert len(prompt) <= 8000
    assert prompt.endswith("[C0] Fix light step")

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
    assert "Home Assistant : oui (1 MAJ : Daikin Onecta)" in footer
    assert "Add-ons redémarrés : Z-Wave JS" in footer
    assert "Notes de version non lues : Z-Wave JS" in footer
    body = analysis.fallback_body(updates)
    assert "Analyse IA indisponible" in body
    assert "**Daikin Onecta (5.0 → 6.0)**" in body


def test_build_prompt_only_significant_and_bounded():
    updates = [
        analysis.presort(_upd(title="Mushroom", kind=analysis.KIND_HACS_OTHER, release_notes="fix")),
        analysis.presort(_upd(title="Storage Monitor", kind=analysis.KIND_HACS_OTHER,
                              installed_version="v4.2.1", latest_version="v5.4.3",
                              release_notes="z" * 50_000)),
    ]
    prompt = analysis.build_prompt(updates, max_chars=20_000)
    assert "Storage Monitor (v4.2.1 → v5.4.3)" in prompt
    assert "Mushroom" not in prompt
    assert len(prompt) <= 20_000


def test_header_no_updates():
    assert "tout est à jour" in analysis.report_header([], "7 décembre 2026")

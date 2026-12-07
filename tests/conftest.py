"""Fixtures for Audit MAJ tests."""

from __future__ import annotations

import pytest

try:
    import pytest_homeassistant_custom_component  # noqa: F401
except ImportError:  # pure analysis tests can still run
    pass
else:

    @pytest.fixture(autouse=True)
    def auto_enable_custom_integrations(enable_custom_integrations):
        """Load custom_components/ in every test."""
        return

"""Shared fixtures for the data layer tests: one read-only connection per session."""

from __future__ import annotations

import pytest

from backend.data.duck import open_duck


@pytest.fixture(scope="session")
def con():
    c = open_duck()
    yield c
    c.close()

"""Shared fixtures for the model tests: one read-only connection and one 2022 bundle per session."""

from __future__ import annotations

from datetime import date

import pytest

from backend.data.duck import open_duck

TEST_AS_OF = date(2022, 7, 1)


@pytest.fixture(scope="session")
def con():
    c = open_duck()
    yield c
    c.close()


@pytest.fixture(scope="session")
def bundle_2022(con):
    from backend.models.score import train_models

    return train_models(con, TEST_AS_OF)

"""Citation attached to every number the agent shows."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel

DATASET_URL = "https://github.com/dcaribou/transfermarkt-datasets"


class Citation(BaseModel):
    table: str
    key: str
    as_of: date
    data_version: str
    url: str = DATASET_URL

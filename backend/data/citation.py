"""Citation attached to every number the agent shows."""

from __future__ import annotations

from datetime import date
from typing import NamedTuple

from pydantic import BaseModel, model_serializer, model_validator

DATASET_URL = "https://github.com/dcaribou/transfermarkt-datasets"


class Source(NamedTuple):
    url: str
    origin: str
    licence: str


# External tables (pinned in data/manifest.json under `external`). A Citation of one of these tables
# takes its `url` and `licence` from here unless they are given; snapshot tables keep DATASET_URL.
EXTERNAL_SOURCES: dict[str, Source] = {
    "ea_players": Source(
        url="https://huggingface.co/datasets/jsulz/FIFA23",
        origin="EA FC (FIFA 15 to 23) legacy player file, jsulz/FIFA23 on Hugging Face, scraped from sofifa.com",
        licence="MIT declared on the compilation only; the ratings are EA's and were scraped from sofifa.com",
    ),
    "injuries": Source(
        url="https://github.com/salimt/football-datasets",
        origin="Transfermarkt via salimt/football-datasets (player_injuries, 29 Sep 2026 file)",
        licence="no licence stated (the GitHub API reports none); Transfermarkt scrape",
    ),
    "wikidata_citizenship": Source(
        url="https://www.wikidata.org/wiki/Property:P2446",
        origin="Wikidata SPARQL export: Transfermarkt player id (P2446) and country of citizenship (P27)",
        licence="CC0",
    ),
    "odds": Source(
        url="https://www.football-data.co.uk/data.php",
        origin="football-data.co.uk results, shots and closing odds",
        licence="site terms: for private individuals only; a product would need a licensed odds feed",
    ),
}


def source_url(table: str) -> str:
    """URL to cite for `table`: its external source, else the Transfermarkt dataset."""
    src = EXTERNAL_SOURCES.get(table)
    return src.url if src else DATASET_URL


class Citation(BaseModel):
    table: str
    key: str
    as_of: date
    data_version: str
    url: str = DATASET_URL
    licence: str | None = None  # licence note of an external source; None for the Transfermarkt snapshot

    @model_validator(mode="after")
    def _follow_source(self) -> Citation:
        """An external table's Citation points at its own source unless the caller set `url`, so
        `Citation(table="odds", ...)` never cites Transfermarkt for football-data numbers. The licence note
        follows the url, not the table, so an explicit url never pairs with another source's licence."""
        src = EXTERNAL_SOURCES.get(self.table)
        if src and "url" not in self.model_fields_set:
            self.url = src.url
        if "licence" not in self.model_fields_set:
            by_url = _SOURCE_BY_URL.get(self.url)
            self.licence = by_url.licence if by_url else None
        return self

    @model_serializer(mode="wrap")
    def _omit_empty_licence(self, handler):
        """No `licence` key when there is none, so snapshot citations serialise exactly as before the field."""
        data = handler(self)
        if isinstance(data, dict) and data.get("licence") is None:
            data.pop("licence", None)
        return data


_SOURCE_BY_URL: dict[str, Source] = {s.url: s for s in EXTERNAL_SOURCES.values()}

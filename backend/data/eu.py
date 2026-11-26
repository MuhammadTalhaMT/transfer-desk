"""EU/EEA/Swiss registration status of a player's citizenships at a decision date.

Some leagues cap the number of non-EU players a squad may register (LaLiga: three per first-team
squad). For that rule a player counts as "EU" when one of his citizenships is that of a European Union
member state, an EEA state (Norway, Iceland, Liechtenstein) or Switzerland, all of which enjoy free
movement of workers. The rule is called "EU/EEA/Swiss" throughout the code.

Membership is evaluated at the decision date: `is_eu(citizenship, as_of)` is True when
`joined <= as_of < left`. `is_eu_any(citizenships, as_of)` is True when any of a player's citizenships is
(`backend/data/citizenship.py` collects them: Transfermarkt's one value plus Wikidata P27). `cap_status` adds
LaLiga's ACP treatment (below) and names the citizenship that decides the status; the candidate pool's
`is_eu` and `citizenship` columns come from it.

Sources (dates of entry into force):
- EU accessions: Treaty of Rome (1958-01-01) for the six founders; accession treaties of 1973-01-01
  (Denmark, Ireland, United Kingdom), 1981-01-01 (Greece), 1986-01-01 (Portugal, Spain),
  1995-01-01 (Austria, Finland, Sweden), 2004-05-01 (ten states), 2007-01-01 (Bulgaria, Romania),
  2013-07-01 (Croatia).
- EEA Agreement in force 1994-01-01 (Norway, Iceland); Liechtenstein joined 1995-05-01.
- EU-Swiss Agreement on the Free Movement of Persons in force 2002-06-01.
- United Kingdom: left the EU on 2020-01-31; the transition period, during which free movement still
  applied, ended on 2020-12-31. Leagues began registering UK players as non-EU from 2021-01-01, so the
  UK's nations (England, Scotland, Wales, Northern Ireland, and Gibraltar, which was in the EU through
  the UK) count as EU up to and including 2020-12-31. "United Kingdom" itself is not a Transfermarkt
  spelling (it splits the UK into home nations); Wikidata records it, so it is a key with the same dates.

The data starts in 2013-07-01 (`settings.data_start`), so inside the supported range only two
changes matter: Croatia (EU from 2013-07-01) and the UK (non-EU from 2021-01-01). The older dates
are kept so the table reads correctly on its own.

Territories, decided explicitly because Transfermarkt lists them as separate citizenships:
- French overseas departments and collectivities (Guadeloupe, Martinique, French Guiana, Reunion,
  Saint-Martin, New Caledonia, Tahiti): their people are French nationals, hence EU citizens. EU.
- Dutch Caribbean (Aruba, Curacao, Bonaire, Sint Maarten): Dutch nationality is the Kingdom's single
  nationality, so these players are EU citizens. EU.
- Gibraltar: British, in the EU through the UK. Same dates as the UK.
- Faroe Islands: Faroese are Danish nationals, but Denmark's accession terms exclude Faroe residents
  from EU citizenship. Not EU (uncertain; see below). Wikidata records most Faroese as citizens of the
  Kingdom of Denmark; `citizenship.combine` drops that realm entry when Transfermarkt says Faroe Islands,
  so this rule holds.
- Bermuda, Montserrat (British Overseas Territories) and Andorra, Monaco, San Marino (outside the
  EU and EEA): not EU.

ACP (Cotonou) nationals in LaLiga: the Spanish federation (RFEF) changed its rules so that players from the
African, Caribbean and Pacific states party to the EU-ACP Cotonou Agreement (signed in 2000, in force from
2003, https://en.wikipedia.org/wiki/Cotonou_Agreement) are not treated as non-EU (UEFA.com, "Spain grants African players EU status", 2007-10-06,
https://www.uefa.com/news-media/news/01c6-0f84b8e918c3-6a5d19c241e7-1000--spain-grants-african-players-eu-status).
`ACP_STATES` counts as EU for the cap from `ACP_START` (that report's date; the article gives no season) when
the target league is in `ACP_LEAGUES` (LaLiga only: other leagues have no such rule on file). Assumptions:
- The list is the Cotonou parties: the members of the Organisation of African, Caribbean and Pacific States
  (https://en.wikipedia.org/wiki/Organisation_of_African,_Caribbean_and_Pacific_States, which says every member
  except Cuba signed Cotonou) less Cuba. South Sudan (independent in 2011, after Cotonou was signed) is not
  confirmed as a Cotonou party by the sources above, so it is left out. Marshall Islands, Niue and Palau are parties that no player record in
  either source names, so they have no key.
- No end date. Cotonou was extended past its 2020-02-29 expiry until the Samoa Agreement (signed 2023-11-15,
  provisionally applied from 2024-01-01) replaced it; the treatment is taken to continue under the successor
  (Chambers Sports Law 2026, Spain chapter, says it does). This matters only for as_of in 2024 or later.
- Equatorial Guinea is not a party to the Samoa Agreement (UNCTAD treaty record,
  https://investmentpolicy.unctad.org/international-investment-agreements/treaties/tips/5105/acp---eu-samoa-agreement-2023-);
  it is kept for the whole range, so from 2024 it may read as EU wrongly.

Limits (state them wherever the cap is shown):
- Citizenships are what Transfermarkt and Wikidata record. A second passport neither records still reads as
  non-EU; a passport recorded in error reads as EU.
- A player with no recorded citizenship returns None; the solver counts him against the cap (it cannot
  prove the player is EU).
- Citizenship is the scrape-date value (Transfermarkt) or the export-date value (Wikidata), assumed stable
  over a career. A player naturalised after the decision date carries his later citizenship back in time
  (Vinicius Junior's Spanish passport reads as held in 2018).
- Other league-specific exemptions are not modelled: bilateral agreements, homegrown-player rules.
- The Faroe Islands and the British Overseas Territories are judgement calls listed above.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from datetime import date

UK_TRANSITION_END = date(2021, 1, 1)  # first day UK players registered as non-EU

_FOUNDING = date(1958, 1, 1)
_1973 = date(1973, 1, 1)
_2004 = date(2004, 5, 1)

# citizenship (Transfermarkt spelling) -> (joined, left or None)
EU_EEA_SWISS: dict[str, tuple[date, date | None]] = {
    # EU founders
    "Belgium": (_FOUNDING, None),
    "France": (_FOUNDING, None),
    "Germany": (_FOUNDING, None),
    "Italy": (_FOUNDING, None),
    "Luxembourg": (_FOUNDING, None),
    "Netherlands": (_FOUNDING, None),
    # 1973
    "Denmark": (_1973, None),
    "Ireland": (_1973, None),
    "England": (_1973, UK_TRANSITION_END),
    "Scotland": (_1973, UK_TRANSITION_END),
    "Wales": (_1973, UK_TRANSITION_END),
    "Northern Ireland": (_1973, UK_TRANSITION_END),
    "Gibraltar": (_1973, UK_TRANSITION_END),
    "United Kingdom": (_1973, UK_TRANSITION_END),  # Wikidata's name; Transfermarkt splits it into home nations
    # 1981, 1986, 1995
    "Greece": (date(1981, 1, 1), None),
    "Portugal": (date(1986, 1, 1), None),
    "Spain": (date(1986, 1, 1), None),
    "Austria": (date(1995, 1, 1), None),
    "Finland": (date(1995, 1, 1), None),
    "Sweden": (date(1995, 1, 1), None),
    # 2004
    "Cyprus": (_2004, None),
    "Czech Republic": (_2004, None),
    "Estonia": (_2004, None),
    "Hungary": (_2004, None),
    "Latvia": (_2004, None),
    "Lithuania": (_2004, None),
    "Malta": (_2004, None),
    "Poland": (_2004, None),
    "Slovakia": (_2004, None),
    "Slovenia": (_2004, None),
    # 2007, 2013
    "Bulgaria": (date(2007, 1, 1), None),
    "Romania": (date(2007, 1, 1), None),
    "Croatia": (date(2013, 7, 1), None),
    # EEA and Switzerland
    "Norway": (date(1994, 1, 1), None),
    "Iceland": (date(1994, 1, 1), None),
    "Liechtenstein": (date(1995, 5, 1), None),
    "Switzerland": (date(2002, 6, 1), None),
    # French overseas: French nationals
    "Guadeloupe": (_FOUNDING, None),
    "Martinique": (_FOUNDING, None),
    "French Guiana": (_FOUNDING, None),
    "Réunion": (_FOUNDING, None),
    "Saint-Martin": (_FOUNDING, None),
    "New Caledonia": (_FOUNDING, None),
    "Neukaledonien": (_FOUNDING, None),  # Transfermarkt's German spelling of New Caledonia
    "Tahiti": (_FOUNDING, None),
    # Dutch Caribbean: Dutch nationals
    "Aruba": (_FOUNDING, None),
    "Curacao": (_FOUNDING, None),
    "Bonaire": (_FOUNDING, None),
    "Sint Maarten": (_FOUNDING, None),
}


def is_eu(citizenship: str | None, as_of: date) -> bool | None:
    """True when `citizenship` is EU/EEA/Swiss on `as_of`; False when it is not; None when it is unknown."""
    if citizenship is None or not isinstance(citizenship, str) or not citizenship.strip():
        return None
    span = EU_EEA_SWISS.get(citizenship.strip())
    if span is None:
        return False
    joined, left = span
    return joined <= as_of and (left is None or as_of < left)


# RFEF rule change reported on this date (see the module docstring); Cotonou itself was in force from 2003.
ACP_START = date(2007, 10, 6)
ACP_LEAGUES = frozenset({"ES1"})

# Cotonou parties, in Transfermarkt spelling, or Wikidata's English label where Transfermarkt has none
# (backend/data/wikidata_p27.csv). Not EU/EEA/Swiss: they count as EU for the cap only in ACP_LEAGUES.
ACP_STATES: frozenset[str] = frozenset({
    # Africa
    "Angola", "Benin", "Botswana", "Burkina Faso", "Burundi", "Cameroon", "Cape Verde", "Central African Republic",
    "Chad", "Comoros", "Congo", "DR Congo", "Cote d'Ivoire", "Djibouti", "Equatorial Guinea", "Eritrea", "Eswatini",
    "Ethiopia", "Gabon", "The Gambia", "Ghana", "Guinea", "Guinea-Bissau", "Kenya", "Lesotho", "Liberia",
    "Madagascar", "Malawi", "Mali", "Mauritania", "Mauritius", "Mozambique", "Namibia", "Niger", "Nigeria",
    "Rwanda", "Sao Tome and Principe", "Senegal", "Seychelles", "Sierra Leone", "Somalia", "South Africa", "Sudan",
    "Tanzania", "Togo", "Uganda", "Zambia", "Zimbabwe",
    # Caribbean (Cuba is an ACP member but never signed Cotonou)
    "Antigua and Barbuda", "The Bahamas", "Barbados", "Belize", "Dominica", "Dominican Republic", "Grenada",
    "Guyana", "Haiti", "Jamaica", "St. Kitts & Nevis", "St. Lucia", "St. Vincent & Grenadinen", "Suriname",
    "Trinidad and Tobago",
    # Pacific (Marshall Islands, Niue and Palau are parties no record names)
    "Cook Islands", "Fiji", "Kiribati", "Federated States of Micronesia", "Nauru", "Papua New Guinea", "Samoa",
    "Solomon Islands", "Timor-Leste", "Tonga", "Tuvalu", "Vanuatu",
})  # fmt: skip


def _known(citizenships: Iterable | None) -> list[str]:
    """The non-blank names, stripped, in order (None, NaN and whitespace dropped)."""
    if citizenships is None or (isinstance(citizenships, float) and math.isnan(citizenships)):
        return []
    return [c.strip() for c in citizenships if isinstance(c, str) and c.strip()]


def is_eu_any(citizenships: Iterable[str | None] | None, as_of: date) -> bool | None:
    """True when any of `citizenships` is EU/EEA/Swiss on `as_of`; False when none is; None when none is recorded.
    ACP nationals are not EU here: `cap_status` applies LaLiga's treatment of them."""
    known = _known(citizenships)
    if not known:
        return None
    return any(is_eu(c, as_of) for c in known)


def is_acp(citizenship: str | None, as_of: date) -> bool:
    """True when `citizenship` is a Cotonou (ACP) state and as_of is on or after `ACP_START`."""
    return isinstance(citizenship, str) and citizenship.strip() in ACP_STATES and as_of >= ACP_START


def cap_status(citizenships: Iterable[str | None] | None, as_of: date, league: str | None) -> tuple[bool | None, str | None]:
    """(counts as EU for the non-EU cap, the citizenship that decides it) on `as_of` for a squad in `league`.

    EU when any citizenship is EU/EEA/Swiss (that one is named), else, in `ACP_LEAGUES`, when any is an ACP state
    (that one is named). Otherwise (False, the first citizenship: Transfermarkt's when it has one). (None, None)
    when no citizenship is recorded."""
    known = _known(citizenships)
    if not known:
        return None, None
    for c in known:
        if is_eu(c, as_of):
            return True, c
    if league in ACP_LEAGUES:
        for c in known:
            if is_acp(c, as_of):
                return True, c
    return False, known[0]

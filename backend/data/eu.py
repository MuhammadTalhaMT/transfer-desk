"""EU/EEA/Swiss registration status of a citizenship at a decision date.

Some leagues cap the number of non-EU players a squad may register (LaLiga: three per first-team
squad). For that rule a player counts as "EU" when his citizenship is that of a European Union
member state, an EEA state (Norway, Iceland, Liechtenstein) or Switzerland, all of which enjoy free
movement of workers. The rule is called "EU/EEA/Swiss" throughout the code.

Membership is evaluated at the decision date: `is_eu(citizenship, as_of)` is True when
`joined <= as_of < left`.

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
  the UK) count as EU up to and including 2020-12-31.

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
  from EU citizenship. Not EU (uncertain; see below).
- Bermuda, Montserrat (British Overseas Territories) and Andorra, Monaco, San Marino (outside the
  EU and EEA): not EU.

Limits (state them wherever the cap is shown):
- Transfermarkt stores one citizenship per player. A dual national (an Argentine with an Italian
  passport) is counted on the first one only, so he can read as non-EU when he registers as EU.
- A missing citizenship returns None; the solver counts it against the cap (it cannot prove the
  player is EU).
- `country_of_citizenship` is the scrape-date value, assumed stable over a career. A player
  naturalised after the decision date carries his later citizenship back in time.
- League-specific exemptions are not modelled: LaLiga's treatment of Cotonou-agreement (ACP)
  nationals, bilateral agreements, and homegrown-player rules.
- The Faroe Islands and the British Overseas Territories are judgement calls listed above.
"""

from __future__ import annotations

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

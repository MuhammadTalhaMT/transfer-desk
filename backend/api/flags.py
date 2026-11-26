"""Country flags for the face: the citizenship badge on the pick card and league names (the pick's tagline, the
league move in "Will he settle in?", the Club rules source-league chips, the league quick answers).

Flags are SVGs vendored from the MIT-licensed npm package flag-icons 7.2.3 (4x3 set) into
frontend/static/vendor/flags/, only for the codes below, with the package's LICENSE beside them. SVG, not emoji:
emoji flags render as two letters on Windows.

Names are Transfermarkt's, as the snapshot spells them (player citizenship, competitions.country_name), plus the
Wikidata citizenships Transfermarkt never spells (backend/data/wikidata_p27.csv, note "not a Transfermarkt
spelling") that have a flag of their own: United Kingdom (gb, the state, not a home nation) and Dominica. Codes are
ISO 3166-1 alpha-2, plus gb-eng, gb-sct, gb-wls and gb-nir for the UK nations, which play as separate countries.
A name with no flag of its own returns None, never a near miss:
- NO_FLAG lists the names in the snapshot that deliberately get none. flag-icons draws Bonaire as the Dutch
  tricolour and French Guiana, Guadeloupe, Reunion and Saint-Martin as the French one, which beside the name reads
  as the wrong country; Chinese Taipei plays under its own sporting flag, which flag-icons does not ship.
- Any other unknown name (a historical state, a respelling not seen yet) also returns None.
tests/api/test_flags.py checks every name in the snapshot against this table and the vendored files.

The flag is decorative: the country or league name is always printed beside it, so the image has empty alt text.
"""

from __future__ import annotations

import logging
import threading
import unicodedata

log = logging.getLogger(__name__)

FLAG_CODES: dict[str, str] = {
    "Afghanistan": "af", "Albania": "al", "Algeria": "dz", "Andorra": "ad", "Angola": "ao",
    "Antigua and Barbuda": "ag", "Argentina": "ar", "Armenia": "am", "Aruba": "aw", "Australia": "au",
    "Austria": "at", "Azerbaijan": "az", "Bahrain": "bh", "Bangladesh": "bd", "Barbados": "bb", "Belarus": "by",
    "Belgium": "be", "Belize": "bz", "Benin": "bj", "Bermuda": "bm", "Bhutan": "bt", "Bolivia": "bo",
    "Bosnia-Herzegovina": "ba", "Botswana": "bw", "Brazil": "br", "Brunei Darussalam": "bn", "Bulgaria": "bg",
    "Burkina Faso": "bf", "Burundi": "bi", "Cambodia": "kh", "Cameroon": "cm", "Canada": "ca", "Cape Verde": "cv",
    "Central African Republic": "cf", "Chad": "td", "Chile": "cl", "China": "cn", "Colombia": "co",
    "Comoros": "km", "Congo": "cg", "Costa Rica": "cr", "Cote d'Ivoire": "ci", "Croatia": "hr", "Cuba": "cu",
    "Curacao": "cw", "Cyprus": "cy", "Czech Republic": "cz", "DR Congo": "cd", "Denmark": "dk",
    "Dominica": "dm", "Dominican Republic": "do", "Ecuador": "ec", "Egypt": "eg", "El Salvador": "sv",
    "England": "gb-eng",
    "Equatorial Guinea": "gq", "Eritrea": "er", "Estonia": "ee", "Ethiopia": "et", "Faroe Islands": "fo",
    "Fiji": "fj", "Finland": "fi", "France": "fr", "Gabon": "ga", "Georgia": "ge", "Germany": "de", "Ghana": "gh",
    "Gibraltar": "gi", "Greece": "gr", "Grenada": "gd", "Guatemala": "gt", "Guinea": "gn", "Guinea-Bissau": "gw",
    "Guyana": "gy", "Haiti": "ht", "Honduras": "hn", "Hongkong": "hk", "Hungary": "hu", "Iceland": "is",
    "India": "in", "Indonesia": "id", "Iran": "ir", "Iraq": "iq", "Ireland": "ie", "Israel": "il", "Italy": "it",
    "Jamaica": "jm", "Japan": "jp", "Jordan": "jo", "Kazakhstan": "kz", "Kenya": "ke", "Korea, North": "kp",
    "Korea, South": "kr", "Kosovo": "xk", "Kyrgyzstan": "kg", "Laos": "la", "Latvia": "lv", "Lebanon": "lb",
    "Liberia": "lr", "Libya": "ly", "Liechtenstein": "li", "Lithuania": "lt", "Luxembourg": "lu", "Macao": "mo",
    "Madagascar": "mg", "Malawi": "mw", "Malaysia": "my", "Maldives": "mv", "Mali": "ml", "Malta": "mt",
    "Martinique": "mq", "Mauritania": "mr", "Mauritius": "mu", "Mexico": "mx", "Moldova": "md", "Monaco": "mc",
    "Mongolia": "mn", "Montenegro": "me", "Montserrat": "ms", "Morocco": "ma", "Mozambique": "mz", "Myanmar": "mm",
    "Netherlands": "nl", "Neukaledonien": "nc", "New Caledonia": "nc", "New Zealand": "nz", "Nicaragua": "ni",
    "Niger": "ne", "Nigeria": "ng", "North Macedonia": "mk", "Northern Ireland": "gb-nir", "Norway": "no",
    "Oman": "om", "Pakistan": "pk", "Palestine": "ps", "Panama": "pa", "Papua New Guinea": "pg", "Paraguay": "py",
    "Peru": "pe", "Philippines": "ph", "Poland": "pl", "Portugal": "pt", "Puerto Rico": "pr", "Qatar": "qa",
    "Romania": "ro", "Russia": "ru", "Rwanda": "rw", "San Marino": "sm", "Sao Tome and Principe": "st",
    "Saudi Arabia": "sa", "Scotland": "gb-sct", "Senegal": "sn", "Serbia": "rs", "Seychelles": "sc",
    "Sierra Leone": "sl", "Singapore": "sg", "Sint Maarten": "sx", "Slovakia": "sk", "Slovenia": "si",
    "Somalia": "so", "South Africa": "za", "Southern Sudan": "ss", "Spain": "es", "Sri Lanka": "lk",
    "St. Kitts & Nevis": "kn", "St. Lucia": "lc", "St. Vincent & Grenadinen": "vc", "Sudan": "sd", "Suriname": "sr",
    "Sweden": "se", "Switzerland": "ch", "Syria": "sy", "Tahiti": "pf", "Tajikistan": "tj", "Tanzania": "tz",
    "Thailand": "th", "The Gambia": "gm", "Timor-Leste": "tl", "Togo": "tg", "Trinidad and Tobago": "tt",
    "Tunisia": "tn", "Turkey": "tr", "Turkmenistan": "tm", "Türkiye": "tr", "Uganda": "ug", "Ukraine": "ua",
    "United Arab Emirates": "ae", "United Kingdom": "gb", "United States": "us", "Uruguay": "uy", "Uzbekistan": "uz", "Vanuatu": "vu",
    "Venezuela": "ve", "Vietnam": "vn", "Wales": "gb-wls", "Yemen": "ye", "Zambia": "zm", "Zimbabwe": "zw",
}  # fmt: skip

# Names in the snapshot that get no flag on purpose (see the module docstring).
NO_FLAG: frozenset[str] = frozenset(
    {"Bonaire", "French Guiana", "Guadeloupe", "Réunion", "Saint-Martin", "Chinese Taipei"}
)

_BY_KEY = {unicodedata.normalize("NFC", k).casefold(): v for k, v in FLAG_CODES.items()}


def country_flag(name: object) -> str | None:
    """The flag code for a Transfermarkt country name ("Scotland" gives "gb-sct"), else None."""
    if not isinstance(name, str) or not name.strip():
        return None
    return _BY_KEY.get(unicodedata.normalize("NFC", name.strip()).casefold())


_lock = threading.Lock()
_countries: dict[str, dict[str, str]] = {}  # data version -> {league id: country}


def _league_countries() -> dict[str, str]:
    """{competition_id: country_name} for the domestic leagues of the active snapshot, read once per data version
    through the shared read-only connection."""
    from backend.data.duck import data_version_of
    from backend.tools import registry

    cur = registry.duck()
    try:
        version = data_version_of(cur)
        with _lock:
            hit = _countries.get(version)
        if hit is not None:
            return hit
        rows = cur.execute(
            "select competition_id, country_name from competitions "
            "where type = 'domestic_league' and country_name is not null"
        ).fetchall()
    finally:
        cur.close()
    out = {str(cid): str(country) for cid, country in rows}
    with _lock:
        _countries[version] = out
    return out


def league_country(league_id: object) -> str | None:
    """The country a domestic league is played in ("GB1" gives "England"), else None. Never raises: a missing or
    unreadable snapshot means no flag, not an error on the page."""
    if not isinstance(league_id, str) or not league_id:
        return None
    try:
        return _league_countries().get(league_id)
    except Exception:
        log.warning("league countries unavailable", exc_info=True)
        return None


def league_flag(league_id: object) -> str | None:
    """The flag of the league's country ("GB1", the Premier League, gives England's "gb-eng"), else None."""
    return country_flag(league_country(league_id))

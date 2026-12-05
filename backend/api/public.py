"""Public mode: the panel as a shared portfolio demo (env `TDA_PUBLIC`).

With `TDA_PUBLIC` set to 1, true or yes (any case), the clock is fixed (POST /clock answers 403 and changes
nothing), the clock controls are not rendered, the player page has no injuries section, and every full page
carries the shared-demo note. The club memory is fixed too, since every visitor shares it: POST /preferences,
/preferences/remove and /preferences/{id}/remove answer 403 with `CLUB_FIXED` and change nothing, the club card,
the club drawer, /club and the "Remembered" list under an answer render no Edit, Switch club, Set your club or
Forget controls (templates read `is_public()`, a template global), and rejecting a proposal still rejects it but adds
no exclusion to memory. Approve, Send and Reject stay open: they are the demo. Read at call time, never at import, so
a restart is not needed to tell.
"""

from __future__ import annotations

import os
from typing import Mapping

PUBLIC_ENV = "TDA_PUBLIC"
CLOCK_FIXED = "The clock is fixed on this public demo. Run it locally to replay other dates."
SHARED_NOTE = "Shared demo: everyone sees the same answers. It resets every night at 00:00 UTC."
CLUB_FIXED = "The club profile is fixed on this public demo. Run it locally to change it."


def is_public(env: Mapping[str, str] | None = None) -> bool:
    """True when TDA_PUBLIC is 1, true or yes, case-insensitive (the process environment unless `env` is given)."""
    src = os.environ if env is None else env
    return (src.get(PUBLIC_ENV) or "").strip().lower() in ("1", "true", "yes")

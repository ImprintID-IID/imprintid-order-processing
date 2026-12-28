"""Splits a US delivery address into the parts Business Central needs.

Returns None when any part is unclear, so a person completes it. Nothing is guessed.
"""

import re

_STATE = (
    "A[AEKLPRZ]|C[AOT]|D[CE]|FL|G[AU]|HI|I[ADLN]|K[SY]|LA|M[ADEINOST]|N[CDEHJMVY]|O[HKR]|P[AR]|RI|S[CD]|T[NX]|UT|V[AIT]"
    "|W[AIVY]"
)
_END = re.compile(
    rf"(?i)^(?P<before>.+),\s*(?P<city>[^,\d]+?),?\s+(?P<state>{_STATE})\.?,?\s+(?P<zip>\d{{5}}(?:-\d{{4}})?)"
    r"(?:,?\s*(?:USA?|U\.S\.A?\.?|United States(?: of America)?))?$"
)
_STREET = re.compile(r"(?i)\d|p\.?\s*o\.?\s*box")
_LIMITS = {"name": 100, "contact": 100, "street": 100, "street_2": 50, "city": 30}


def split_address(text: str) -> dict[str, str] | None:
    """ "Name, Contact, Street, Suite, City, ST 12345". Name, contact and suite are optional."""
    found = _END.match(" ".join(re.sub(r"\s*\n\s*", ", ", text.strip()).split()).rstrip(". "))
    if not found:
        return None
    before = [p.strip() for p in found["before"].split(",") if p.strip()]
    at = next((n for n, part in enumerate(before) if _STREET.match(part)), None)
    if at is None or at > 2 or len(before) - at > 2:
        return None
    parts = {
        "name": before[0] if at else "",
        "contact": before[1] if at == 2 else "",
        "street": before[at],
        "street_2": before[at + 1] if len(before) > at + 1 else "",
        "city": found["city"].strip(),
        "state": found["state"].upper(),
        "zip": found["zip"],
    }
    return None if any(len(parts[k]) > limit for k, limit in _LIMITS.items()) else parts

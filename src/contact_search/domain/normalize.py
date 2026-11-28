"""Pure normalisation of emails, phones, names, places and queries. Stdlib only."""

import re
import unicodedata
from typing import Final

_EMAIL_RE: Final = re.compile(r"^[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)+$")
_DISPLAY_ADDR_RE: Final = re.compile(r"<([^<>]*)>")
_PHONE_ALLOWED_RE: Final = re.compile(r"^\+?[0-9()\-. ]+$")
_WS_RE: Final = re.compile(r"\s+")
_NON_PLACE_RE: Final = re.compile(r"[^a-z0-9 ]")

_MAX_INPUT: Final = 320


def normalize_email(raw: str) -> str | None:
    """Lower-cased address, taken out of ``"Display Name" <addr>``; ``None`` if invalid."""
    text = raw[:_MAX_INPUT]
    match = _DISPLAY_ADDR_RE.search(text)
    if match is not None:
        text = match.group(1)
    candidate = text.strip().lower()
    if not _EMAIL_RE.match(candidate):
        return None
    return candidate


def normalize_phone(raw: str) -> str | None:
    """E.164 form of a phone number, or ``None``.

    Allowed characters are digits, ``( ) - .`` and spaces, with ``+`` only in front.
    """
    text = raw.strip()
    if not text or len(text) > 40 or not _PHONE_ALLOWED_RE.match(text):
        return None
    digits = "".join(ch for ch in text if ch.isdigit())
    if text.startswith("+"):
        if 8 <= len(digits) <= 15:
            return "+" + digits
        return None
    if len(digits) == 10:
        return "+1" + digits
    if len(digits) == 11 and digits.startswith("1"):
        return "+" + digits
    return None


def _fold_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def normalize_name(text: str) -> str:
    """Accent-folded, casefolded, whitespace-collapsed full name."""
    return _WS_RE.sub(" ", _fold_accents(text).casefold()).strip()


def normalize_place(text: str) -> str:
    """Accent-folded, casefolded, punctuation turned to spaces, whitespace collapsed."""
    folded = _fold_accents(text).casefold()
    return _WS_RE.sub(" ", _NON_PLACE_RE.sub(" ", folded)).strip()


def normalize_query(text: str) -> str:
    """NFKC, ``Cc``/``Cf`` characters removed, whitespace runs collapsed, trimmed."""
    nfkc = unicodedata.normalize("NFKC", text)
    kept = "".join(
        " " if ch in "\t\n\r\x0b\x0c" else ch
        for ch in nfkc
        if ch in "\t\n\r\x0b\x0c" or unicodedata.category(ch) not in ("Cc", "Cf")
    )
    return _WS_RE.sub(" ", kept).strip()

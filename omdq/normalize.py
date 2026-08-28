"""Turning raw names and descriptions into comparable keys.

Two knobs drive every comparison in omdq:

``name_match``  how strictly two column names count as "the same name"
``desc_match``  how strictly two descriptions count as "the same text"

Both are set in config and applied here, so the rest of the codebase never
touches raw strings when deciding whether things match.
"""

from __future__ import annotations

import html
import re
import unicodedata
from functools import lru_cache
from typing import Iterable

NAME_MATCH_MODES = ("exact", "case_insensitive", "canonical")
DESC_MATCH_MODES = ("exact", "trimmed", "loose")

_NON_ALNUM = re.compile(r"[^0-9a-z]+")
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_WHITESPACE = re.compile(r"\s+")
_HTML_TAG = re.compile(r"<[^>]+>")
_MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_MD_MARKS = re.compile(r"[*_`~#>]+")
_TRAILING_PUNCT = re.compile(r"[\s.,;:!?\-–—]+$")
_LEADING_PUNCT = re.compile(r"^[\s.,;:!?\-–—]+")

# Straight-quote everything so "user's id" and "user’s id" collapse together.
_UNICODE_FOLD = {
    "‘": "'", "’": "'", "‚": "'", "‛": "'",
    "“": '"', "”": '"', "„": '"', "‟": '"',
    "–": "-", "—": "-", "−": "-", "…": "...",
    " ": " ", "​": "", "﻿": "",
}
_FOLD_TABLE = {ord(k): v for k, v in _UNICODE_FOLD.items()}


def leaf_name(name: str) -> str:
    """Last segment of a possibly fully-qualified name.

    OpenMetadata quotes segments that contain dots, so respect the quoting
    instead of splitting blindly.
    """
    if not name:
        return ""
    if '"' not in name:
        return name.rsplit(".", 1)[-1]
    segments = split_fqn(name)
    return segments[-1] if segments else name


def split_fqn(fqn: str) -> list:
    """Split an OpenMetadata FQN, honouring ``"quoted.segments"``."""
    out, buf, quoted = [], [], False
    for ch in fqn or "":
        if ch == '"':
            quoted = not quoted
            continue
        if ch == "." and not quoted:
            out.append("".join(buf))
            buf = []
            continue
        buf.append(ch)
    out.append("".join(buf))
    return [s for s in out if s != ""] or ([""] if not fqn else [])


def split_words(name: str) -> Iterable[str]:
    """Break ``customerId`` / ``customer_id`` / ``CUSTOMER ID`` into words."""
    spaced = _CAMEL_BOUNDARY.sub(" ", name or "")
    return [w for w in _NON_ALNUM.split(spaced.lower()) if w]


# A catalogue repeats the same few thousand names and descriptions across
# millions of rows, so memoising turns most calls into a dict lookup.
@lru_cache(maxsize=100_000)
def normalize_name(name: str, mode: str = "case_insensitive") -> str:
    """Key used to decide whether two column names are the same name."""
    name = leaf_name((name or "").strip())
    if mode == "exact":
        return name
    if mode == "case_insensitive":
        return name.casefold()
    if mode == "canonical":
        return "".join(split_words(name))
    raise ValueError(f"unknown name_match mode: {mode!r}")


def strip_markup(text: str) -> str:
    """Drop the HTML/markdown chrome OpenMetadata descriptions collect."""
    text = _MD_LINK.sub(r"\1", text)
    text = _HTML_TAG.sub(" ", text)
    text = html.unescape(text)
    text = _MD_MARKS.sub(" ", text)
    return text


@lru_cache(maxsize=200_000)
def normalize_description(text: str, mode: str = "loose") -> str:
    """Key used to decide whether two descriptions say the same thing.

    Returns ``""`` for anything that carries no information, which is how a
    missing description is represented everywhere downstream.
    """
    if text is None:
        return ""
    if mode == "exact":
        return text if text.strip() else ""

    text = unicodedata.normalize("NFKC", text).translate(_FOLD_TABLE)
    if mode == "trimmed":
        return _WHITESPACE.sub(" ", text).strip()
    if mode != "loose":
        raise ValueError(f"unknown desc_match mode: {mode!r}")

    text = strip_markup(text)
    text = _WHITESPACE.sub(" ", text).strip().casefold()
    text = _LEADING_PUNCT.sub("", text)
    text = _TRAILING_PUNCT.sub("", text)
    return text


def display_description(text: str) -> str:
    """Single-line form of a description, for tables and CSV cells."""
    if not text:
        return ""
    return _WHITESPACE.sub(" ", text).strip()


def placeholder_keys(placeholders: Iterable[str]) -> frozenset:
    """Normalise a placeholder list once, for reuse across every row."""
    return frozenset(normalize_description(p, "loose") for p in placeholders) - {""}


def is_placeholder(text: str, placeholders: Iterable[str]) -> bool:
    """True for filler like ``TBD`` or ``n/a`` that should count as missing.

    Pass a frozenset from :func:`placeholder_keys` on hot paths; rebuilding the
    set per row means re-normalising every placeholder six million times.
    """
    key = normalize_description(text, "loose")
    if not key:
        return True
    if isinstance(placeholders, frozenset):
        return key in placeholders
    return key in placeholder_keys(placeholders)

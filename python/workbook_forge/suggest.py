"""What an error says when a caller names something that does not exist.

The message for an unknown input, output, worksheet or other name keeps its
first words and adds the closest valid name and the valid names, so a caller
can correct the request without another discovery call. The addition is
bounded: a workbook may declare many names, and agent responses have a byte
budget.
"""
from __future__ import annotations

from collections.abc import Iterable
from difflib import get_close_matches

MAX_LISTED_NAMES = 20
MAX_LISTED_CHARACTERS = 1000
# Longer names are listed but never compared; comparison cost grows with length.
MAX_COMPARED_LENGTH = 256


def closest_name(name: str, candidates: Iterable[str]) -> str | None:
    """The candidate a mistyped ``name`` most likely meant, or None.

    A candidate that differs only in letter case wins. Otherwise the most
    similar candidate by difflib's ratio, if that ratio is at least 0.6;
    ties go to the first candidate in sorted order.
    """
    if not isinstance(name, str) or len(name) > MAX_COMPARED_LENGTH:
        return None
    folded: dict[str, str] = {}
    for candidate in sorted(candidates):
        if len(candidate) <= MAX_COMPARED_LENGTH:
            folded.setdefault(candidate.casefold(), candidate)
    key = name.casefold()
    if key in folded:
        return folded[key]
    match = get_close_matches(key, folded, n=1)
    return folded[match[0]] if match else None


def suggestion_hint(name: str, candidates: Iterable[str]) -> str:
    """`` (did you mean <closest>?)``, or empty text when nothing is close.

    For messages repeated per cell, where a listing of every name would
    multiply across diagnostics.
    """
    suggestion = closest_name(name, candidates)
    return "" if suggestion is None else f" (did you mean {suggestion}?)"


def unknown_name_hint(name: str, candidates: Iterable[str], noun: str) -> str:
    """Text to follow ``unknown <thing> <name>``; ``noun`` is plural, as ``inputs``."""
    names = sorted(set(candidates))
    if not names:
        return f"; no {noun} are declared"
    hint = suggestion_hint(name, names)
    listed: list[str] = []
    length = 0
    for candidate in names:
        length += len(candidate) + 2 * bool(listed)
        if len(listed) == MAX_LISTED_NAMES or length > MAX_LISTED_CHARACTERS:
            break
        listed.append(candidate)
    if not listed:
        return f"{hint}; valid {noun} are too long to list ({len(names)} declared)"
    shown = ", ".join(listed)
    if len(listed) < len(names):
        return f"{hint}; valid {noun} (first {len(listed)} of {len(names)}): {shown}"
    return f"{hint}; valid {noun}: {shown}"

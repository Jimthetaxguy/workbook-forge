"""Exact-match indexes for lookup and equality criteria scans.

Built once per calculation pass for a referenced range (keyed by sheet and
corners). Later exact VLOOKUP / XLOOKUP / MATCH / equality SUMIF·COUNTIF·IFS
calls reuse the same map. Approximate, wildcard and relational criteria keep
the linear path. Results must match an unindexed scan.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from threading import Lock
from typing import Any

# Below this length an index costs more than one linear scan.
MIN_INDEX_LEN = 64


def index_key(value: object) -> tuple[Any, ...] | None:
    """Stable equality key aligned with exact lookup / equality criteria.

    Blank (``None``) and empty text (``""``) stay distinct, matching
    ``_is_lookup_match`` / ``candidate == lookup_value``. Text uses
    ``casefold`` like linear exact match. ``-0.0`` and ``0.0`` share a key
    because Python float equality (and IEEE compare) treats them as equal.
    """
    if value is None:
        return ("blank",)
    if isinstance(value, bool):
        return ("b", value)
    if isinstance(value, str):
        return ("s", value.casefold())
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        if number != number:  # NaN
            return None
        # Canonicalize -0.0 so the key matches IEEE / linear equality.
        if number == 0.0:
            number = 0.0
        return ("n", number)
    # ErrorValue and unsupported types are not indexed as match keys.
    return None


@dataclass(slots=True)
class ExactMatchIndex:
    """First/last position per key, plus error-cell positions for scan order."""

    first: dict[tuple[Any, ...], int]
    last: dict[tuple[Any, ...], int]
    # Positions that hold an object with a ``code`` attribute (ErrorValue).
    error_positions: list[int]
    error_values: list[object]
    length: int

    @classmethod
    def build(cls, values: tuple[object, ...] | list[object]) -> ExactMatchIndex:
        first: dict[tuple[Any, ...], int] = {}
        last: dict[tuple[Any, ...], int] = {}
        error_positions: list[int] = []
        error_values: list[object] = []
        for index, value in enumerate(values):
            code = getattr(value, "code", None)
            if isinstance(code, str) and code.startswith("#"):
                error_positions.append(index)
                error_values.append(value)
                continue
            key = index_key(value)
            if key is None:
                continue
            if key not in first:
                first[key] = index
            last[key] = index
        return cls(first, last, error_positions, error_values, len(values))

    def first_error_before(self, match_index: int | None) -> object | None:
        """Error a forward exact scan would return before a match (or at end)."""
        for position, error in zip(self.error_positions, self.error_values):
            if match_index is None or position < match_index:
                return error
            break
        return None

    def first_error_after(self, match_index: int | None) -> object | None:
        """Error a reverse exact scan would return before a match (or at start)."""
        for position, error in zip(
            reversed(self.error_positions), reversed(self.error_values)
        ):
            if match_index is None or position > match_index:
                return error
            break
        return None


@dataclass
class LookupCaches:
    """Pass-level range materialization and exact-match indexes."""

    enabled: bool = True
    # sheet/start/end -> materialized rectangular values (and shape).
    _ranges: dict[tuple[str, str, str], tuple[tuple[Any, ...], int, int]] = field(
        default_factory=dict
    )
    _exact: dict[tuple[str, str, str, str], ExactMatchIndex] = field(default_factory=dict)
    # origin -> positions list for equality criteria (all hits, not just first).
    _equality_hits: dict[tuple[str, str, str, str], dict[tuple[Any, ...], list[int]]] = field(
        default_factory=dict
    )
    _lock: Lock = field(default_factory=Lock)

    def get_range(
        self, origin: tuple[str, str, str]
    ) -> tuple[tuple[Any, ...], int, int] | None:
        if not self.enabled:
            return None
        with self._lock:
            return self._ranges.get(origin)

    def put_range(
        self,
        origin: tuple[str, str, str],
        values: tuple[Any, ...],
        rows: int,
        columns: int,
    ) -> None:
        if not self.enabled or rows * columns < MIN_INDEX_LEN:
            return
        with self._lock:
            self._ranges.setdefault(origin, (values, rows, columns))

    def exact_for(
        self,
        origin: tuple[str, str, str] | None,
        values: tuple[object, ...] | list[object],
        *,
        column: str = "",
    ) -> ExactMatchIndex | None:
        if not self.enabled or len(values) < MIN_INDEX_LEN:
            return None
        if origin is None:
            return ExactMatchIndex.build(values)
        key = (origin[0], origin[1], origin[2], column)
        with self._lock:
            index = self._exact.get(key)
            if index is None or index.length != len(values):
                index = ExactMatchIndex.build(values)
                self._exact[key] = index
            return index

    def equality_hits_for(
        self,
        origin: tuple[str, str, str] | None,
        values: tuple[object, ...] | list[object],
    ) -> dict[tuple[Any, ...], list[int]] | None:
        if not self.enabled or len(values) < MIN_INDEX_LEN:
            return None
        cache_key = (
            ("", "", "", "eq")
            if origin is None
            else (origin[0], origin[1], origin[2], "eq")
        )
        with self._lock:
            if origin is not None:
                hits = self._equality_hits.get(cache_key)
                if hits is not None:
                    return hits
            hits = {}
            for index, value in enumerate(values):
                key = index_key(value)
                if key is None:
                    continue
                hits.setdefault(key, []).append(index)
            if origin is not None:
                self._equality_hits[cache_key] = hits
            return hits

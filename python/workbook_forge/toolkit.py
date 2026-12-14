"""Workbook authoring with an independent Python engine by default.

The optional Rust bridge selects the separately implemented Rust engine.
Both engines use the same interchange contract and own their editing sessions.
"""

from __future__ import annotations

from copy import deepcopy
import hashlib
import importlib
import json
from collections.abc import Iterable, Mapping
from typing import Any

from .profiling import CALC, phase


class NativeUnavailableError(ImportError):
    """The native workbook engine was not included in this installation."""


def _native():
    try:
        return importlib.import_module("workbook_forge._native")
    except ImportError as exc:
        raise NativeUnavailableError(
            "The explicit Rust backend requires workbook_forge._native. "
            "Install a native Workbook Forge wheel or build with "
            "WORKBOOK_FORGE_BUILD_NATIVE=1 and --no-build-isolation. "
            "The default Python backend works independently without Rust."
        ) from exc


def _engine(backend: str):
    if backend == "python":
        return importlib.import_module("workbook_forge.python_engine")
    if backend == "rust":
        return _native()
    raise ValueError("backend must be 'python' or 'rust'")


def _digest(document: Any) -> str:
    return hashlib.sha256(json.dumps(document, sort_keys=True, allow_nan=False, ensure_ascii=False).encode()).hexdigest()


def _encode(value: Any) -> str:
    return json.dumps(value, allow_nan=False, ensure_ascii=False, separators=(",", ":"))


class WorkbookModel:
    """Author, inspect, and calculate one independent workbook session.

    ``document`` accepts the versioned workbook JSON contract. Otherwise
    ``sheets`` is a sequence of names (default: ``Sheet1``). Input and output
    names are application bindings, not Excel defined names. Bindings are
    fixed when a session is created; create another model from ``to_dict()``
    to define another tool over the same cells.
    """

    def __init__(
        self,
        sheets: Iterable[str] | None = None,
        *,
        document: Mapping[str, Any] | None = None,
        inputs: Mapping[str, Any] | None = None,
        outputs: Mapping[str, Any] | None = None,
        backend: str = "python",
        _names: str | None = None,
        _revision: int | None = None,
    ):
        if document is not None and sheets is not None:
            raise ValueError("specify sheets or document, not both")
        if isinstance(sheets, str):
            raise TypeError("sheets must be a sequence of worksheet names")
        if document is None:
            data = {
                "schema_version": 1,
                "sheets": [
                    {"id": f"sheet-{index}", "name": name, "cells": {}, "column_widths": {}}
                    for index, name in enumerate(sheets if sheets is not None else ["Sheet1"], 1)
                ],
                "inputs": {},
                "outputs": {},
            }
        else:
            data = json.loads(_encode(document))
        if inputs is not None:
            data["inputs"] = dict(inputs)
        if outputs is not None:
            data["outputs"] = dict(outputs)
        self._engine = _engine(backend)
        self._backend = backend
        # The imported workbook's defined names, as the engines' JSON table
        # (read-only; docs/defined-names.md). None: no table, names refused.
        self._names = _names
        # The revision is session state. A legacy ``revision`` key in
        # ``document`` seeds the counter; ``_revision`` (a detached copy made
        # at a known revision) wins over it.
        self._session = self._new_session(_encode(data), _revision)
        self._digest_at: tuple[int, str] | None = None
        self._source_baseline = None
        self._import_metadata = None
        # Imported drop-down, pivot and chart rules (xlsx_features.FeatureGuard).
        self._feature_guard = None
        # (casefolded sheet, address) of imported Text-formatted (@) cells.
        self._text_cells: frozenset[tuple[str, str]] = frozenset()
        # Imported sheets whose row/column styles make an inserted cell Text
        # (xlsx.TextLayout), and the cells the import held there.
        self._text_layouts: dict[str, Any] = {}
        self._imported_addresses: frozenset[tuple[str, str]] = frozenset()
        # The imported package's envelope.PreservationEnvelope; None when authored.
        self._envelope = None

    def _new_session(self, model_json: str, revision: int | None = None):
        seed = {} if revision is None else {"revision": revision}
        if self._names is None:
            return self._engine.Session(model_json, **seed)
        return self._engine.Session(model_json, self._names, **seed)

    @property
    def backend(self) -> str:
        return self._backend

    @property
    def revision(self) -> int:
        return self._session.revision

    @property
    def envelope(self) -> Any:
        """The imported package's PreservationEnvelope; None for an authored model."""
        return self._envelope

    def to_dict(self) -> dict[str, Any]:
        """Return a detached snapshot; modifying it does not edit this session."""
        return json.loads(self._session.snapshot())

    def snapshot_with_revision(self) -> tuple[dict[str, Any], int]:
        """A detached snapshot and the revision it was read at, as one read."""
        document, revision = self._session.snapshot_with_revision()
        return json.loads(document), revision

    def apply(self, edits: Iterable[Mapping[str, Any]], *, expected_revision: int | None = None) -> int:
        """Commit a bounded edit batch atomically or leave the session unchanged."""
        batch = list(edits)
        if (
            self._source_baseline is not None
            and self._source_baseline.uses_1904_date_system
            and any(edit.get("formula") is not None for edit in batch)
        ):
            from .workbook import UnsupportedWorkbook

            raise UnsupportedWorkbook(
                "formula edits in imported 1904 date-system workbooks are unsupported"
            )
        if (
            self._source_baseline is not None
            and self._source_baseline.compatibility_version >= 3
            and any(edit.get("formula") is not None for edit in batch)
        ):
            from .workbook import COMPAT_V3_EDIT, UnsupportedWorkbook

            raise UnsupportedWorkbook(COMPAT_V3_EDIT, code="compat_version_3")
        if self._text_cells or self._text_layouts:
            batch = [self._as_text(edit) for edit in batch]
        if self._feature_guard is not None:
            self._check_features(batch)
        return self._session.apply(_encode(batch), expected_revision)

    def _as_text(self, edit: Mapping[str, Any]) -> Mapping[str, Any]:
        """A number written into a Text-formatted (@) cell is stored as text.

        Workbook Forge follows this rule; not checked against Excel
        (docs/text-cells.md).
        """
        value = edit.get("value")
        if "formula" in edit or isinstance(value, bool) or not isinstance(value, (int, float)):
            return edit
        key = (str(edit.get("sheet", "")).casefold(), str(edit.get("address", "")).replace("$", "").upper())
        if key not in self._text_cells and not self._inherits_text(key):
            return edit
        from .xlsx_features import general_text

        return {**edit, "value": general_text(value)}

    def _validated_input_edits(self, values: dict[str, Any]) -> list[dict[str, Any]]:
        """Cell edits for ``values`` after the engine's input binding checks.

        Matches Rust ``validate_inputs`` then ``apply``: binding kinds and
        bounds are checked on the supplied values before preservation guards
        run.
        """
        if self._backend == "python":
            return self._engine._input_edits(self.to_dict(), values)
        # Rust session: validate on a fork, then map the same values to edits.
        fork = self._new_session(_encode(self.to_dict()), self.revision)
        fork.set_inputs(_encode(values), self.revision)
        snapshot = self.to_dict()
        return [
            {
                "sheet": snapshot["inputs"][name]["sheet"],
                "address": snapshot["inputs"][name]["address"],
                "value": value,
            }
            for name, value in values.items()
        ]

    def copy_preservation_onto(self, other: "WorkbookModel") -> None:
        """Attach this model's import companions onto ``other`` (detached copy)."""
        other._source_baseline = self._source_baseline
        other._import_metadata = deepcopy(self._import_metadata)
        other._feature_guard = deepcopy(self._feature_guard)
        other._text_cells = self._text_cells
        other._text_layouts = dict(self._text_layouts)
        other._imported_addresses = self._imported_addresses
        other._envelope = self._envelope

    def _inherits_text(self, key: tuple[str, str]) -> bool:
        """A cell the import did not hold, in a row or column styled Text (@)."""
        layout = self._text_layouts.get(key[0])
        if layout is None or key in self._imported_addresses:
            return False
        from .workbook import _cell_position

        try:
            column, row = _cell_position(key[1])
        except (ValueError, KeyError):
            return False
        return layout.is_text(column, row)

    def _check_features(self, batch: list[Mapping[str, Any]]) -> None:
        """Refuse writes into pivot output and out-of-rule drop-down values.

        A batch is checked against the snapshot before it, so a list whose
        source cells the same batch edits is read as it stood before the batch.
        """
        from .workbook import UnsupportedWorkbook

        writes = [edit for edit in batch if "value" in edit or "formula" in edit]
        if not writes:
            return
        cells: dict[str, dict[str, Any]] | None = None

        def read(sheet: str, address: str) -> Any:
            nonlocal cells
            if cells is None:
                cells = {item["name"].casefold(): item["cells"] for item in self.to_dict()["sheets"]}
            cell = cells.get(sheet.casefold(), {}).get(address)
            if cell is None:
                return None
            if cell.get("formula") is not None:
                return cell.get("cached_value", cell.get("value"))
            return cell.get("value")

        for edit in writes:
            refusal = self._feature_guard.check(
                str(edit.get("sheet", "")), str(edit.get("address", "")).upper(),
                edit.get("value"), edit.get("formula"), read,
            )
            if refusal is not None:
                raise UnsupportedWorkbook(refusal[1], code=refusal[0])
        # Formula entries under an enforced rule are checked by their result,
        # calculated on a detached copy with the whole batch applied.
        entries = [
            (str(edit.get("sheet", "")), str(edit.get("address", "")).replace("$", "").upper(), str(edit["formula"]))
            for edit in writes if edit.get("formula") is not None
        ]
        if entries and any(self._feature_guard.formula_rule(s, a) for s, a, _ in entries):
            scratch = self._new_session(_encode(self.to_dict()))
            scratch.apply(_encode(batch), None)  # an invalid batch fails the same way below
            refusal = self._feature_guard.check_formula_results(
                self._engine, json.loads(scratch.snapshot()), entries, read, self._names
            )
            if refusal is not None:
                raise UnsupportedWorkbook(refusal[1], code=refusal[0])

    def set_value(self, sheet: str, address: str, value: Any) -> int:
        return self.apply([{"sheet": sheet, "address": address, "value": value}])

    def set_formula(self, sheet: str, address: str, formula: str) -> int:
        return self.apply([{"sheet": sheet, "address": address, "formula": formula}])

    def set_style(self, sheet: str, address: str, **style: Any) -> int:
        """Replace a cell's supported style; empty arguments reset that style."""
        return self.apply([{"sheet": sheet, "address": address, "style": style}])

    def set_inputs(self, values: Mapping[str, Any], *, expected_revision: int | None = None) -> int:
        """Validate application inputs and apply them in a single atomic commit.

        When an import left a feature guard, run the same validation, pivot and
        chart checks as :meth:`apply` before committing (spec 10). Authored
        models and imports without a guard keep the direct engine path. Text
        (``@``) coercion on ``set_inputs`` stays with :meth:`apply` /
        :meth:`set_value`: a number-kind binding cannot store text without
        failing the binding check on the next edit.
        """
        payload = dict(values)
        if self._feature_guard is None:
            return self._session.set_inputs(_encode(payload), expected_revision)
        edits = self._validated_input_edits(payload)
        if self._text_cells or self._text_layouts:
            edits = [self._as_text(edit) for edit in edits]
        self._check_features(edits)
        return self._session.set_inputs(_encode(payload), expected_revision)

    def _engine_report(self, workers: int = 1, *, context: Any | None = None) -> dict[str, Any]:
        """The agent protocol uses only engine fields and never the model digest.

        ``context`` pins the clock and seed for volatile formulas. Without one
        the engine captures a fresh context for this pass.
        """
        if context is None:
            return json.loads(self._session.calculate(workers))
        if self._backend == "python":
            return json.loads(self._session.calculate(workers, context))
        return json.loads(self._session.calculate(workers, _encode(context.to_dict())))

    def calculate(self, *, workers: int = 1, context: Any | None = None) -> dict[str, Any]:
        """Calculate outputs and their dependencies from a coherent snapshot.

        ``context`` pins the clock and seed for volatile formulas. Without one
        the engine captures a fresh context for this pass. Digest caching is
        unchanged: the snapshot hash is keyed by revision only.
        """
        with phase(CALC):
            cached = self._digest_at
            if cached is not None and cached[0] == self.revision:
                revision, digest = cached
            else:
                snapshot, revision = self.snapshot_with_revision()
                digest = _digest(snapshot)
                # Store the pair together. A concurrent reader can replace it,
                # but a digest can only be attached to its own revision.
                self._digest_at = revision, digest
            # Pass context only when pinned so monkeypatched _engine_report helpers
            # that take just workers (digest-race tests) keep working.
            report = (
                self._engine_report(workers)
                if context is None
                else self._engine_report(workers, context=context)
            )
            report["backend"] = self.backend
            if report["revision"] == revision:
                report["model_digest"] = digest
            return report

    def _inspect_snapshot(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        """Inspect already detached cells using the same names as this session."""
        names = () if self._names is None else (self._names,)
        return json.loads(self._engine.inspect(_encode(snapshot), *names))

    def inspect(self) -> dict[str, Any]:
        snapshot, revision = self.snapshot_with_revision()
        report = self._inspect_snapshot(snapshot)
        # The engine's inspection is stateless; the revision is this session's.
        report["revision"] = revision
        report["backend"] = self.backend
        if self._import_metadata is not None:
            report["xlsx"] = json.loads(_encode(self._import_metadata))
        return report

    def copy_formula(
        self, sheet: str, source: str, target: str, *, target_sheet: str | None = None
    ) -> int:
        """Copy a formula with mixed references adjusted by its cell displacement."""
        from .workbook import _cell_position, _normal_address

        snapshot, revision = self.snapshot_with_revision()
        source = _normal_address(source)
        source_sheet = next((item for item in snapshot["sheets"] if item["name"] == sheet), None)
        if source_sheet is None:
            raise KeyError(sheet)
        formula = source_sheet["cells"].get(source, {}).get("formula")
        if formula is None:
            raise ValueError(f"source is not a formula cell: {sheet}!{source}")
        source_column, source_row = _cell_position(source)
        target_column, target_row = _cell_position(target)
        copied = self._engine.copy_formula(formula, target_row - source_row, target_column - source_column)
        return self.apply(
            [{"sheet": target_sheet or sheet, "address": target, "formula": copied}],
            expected_revision=revision,
        )


def operating_scenario(*, backend: str = "python") -> WorkbookModel:
    """Return the synthetic two-sheet operating-scenario tool."""
    return WorkbookModel(document=json.loads(_engine(backend).scenario()), backend=backend)

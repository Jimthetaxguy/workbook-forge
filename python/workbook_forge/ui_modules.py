"""Formula Lab UI module companion (proposed spec 15).

Not the workbook contract: ``schema_version`` and ``model_version`` do not
appear and must not move. Not a public host API. A generated bound-form
manifest names only declared v1 workbook bindings; the renderer never
calculates.
"""

from __future__ import annotations

from collections.abc import Mapping
import re
from typing import Any

from .model import Bindings, Workbook

MANIFEST_VERSION = 1
BOUND_FORM_KIND = "bound-form"
FORMULA_ISSUES_KIND = "formula-issues"
ARRAY_PREVIEW_KIND = "array-preview"
VIEW_COMPOSITION_KIND = "view-composition"
COMPOSITION_PANELS = frozenset({"functions", "bindings", "issues", "array"})
PANEL_MODULE_KIND = {
    "functions": "function-reference",
    "bindings": "bound-form",
    "issues": "formula-issues",
    "array": "array-preview",
}
_ID_PATTERN = re.compile(r"^[a-z][a-z0-9-]*$")
_BINDING_NAME_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
_NON_SLUG = re.compile(r"[^a-z0-9]+")


class ViewModuleError(ValueError):
    """A UI module manifest is not a supported companion document."""

    def __init__(self, code: str, path: str, message: str):
        self.code = code
        self.path = path
        self.message = message
        super().__init__(f"{code}: {message}")


def view_module_error_text(error: ViewModuleError) -> str:
    """Panel/notice wording: typed code then message. No leading ``Error:``.

    Twin of Formula Lab ``viewModuleErrorText`` (used when a mount fails).
    """
    return f"{error.code}: {error.message}"


def _refuse(code: str, path: str, message: str) -> None:
    raise ViewModuleError(code, path, message)


def _slug(value: str) -> str:
    slug = _NON_SLUG.sub("-", value.strip().lower()).strip("-")
    if _ID_PATTERN.fullmatch(slug):
        return slug
    return ""


def _binding_maps(source: Workbook | Mapping[str, Any]) -> tuple[Mapping[str, Any], Mapping[str, Any], str | None]:
    if isinstance(source, Workbook):
        bindings = source.bindings
        inputs = {} if bindings is None else bindings.inputs
        outputs = {} if bindings is None else bindings.outputs
        name = source.metadata.get("name") if isinstance(source.metadata, dict) else None
        return inputs, outputs, name if isinstance(name, str) else None
    if not isinstance(source, Mapping):
        _refuse("invalid_manifest", "", "workbook must be an object")
    metadata = source.get("metadata")
    name = metadata.get("name") if isinstance(metadata, Mapping) else None
    raw = source.get("bindings")
    if raw is None:
        return {}, {}, name if isinstance(name, str) else None
    if not isinstance(raw, Mapping):
        _refuse("invalid_manifest", "bindings", "bindings must be an object")
    inputs = raw.get("inputs", {})
    outputs = raw.get("outputs", {})
    if not isinstance(inputs, Mapping) or not isinstance(outputs, Mapping):
        _refuse("invalid_manifest", "bindings", "inputs and outputs must be objects")
    return inputs, outputs, name if isinstance(name, str) else None


def generate_bound_form(source: Workbook | Mapping[str, Any]) -> dict[str, Any]:
    """Build a bound-form manifest from a workbook's declared v1 bindings.

    Slot and source names are the declared input and output binding names, in
    sorted order. Sheets, cells, and labels that are not bindings are ignored.
    """
    inputs, outputs, name = _binding_maps(source)
    input_names = sorted(inputs)
    output_names = sorted(outputs)
    seen: set[str] = set()
    for slot_name in input_names:
        _check_binding_name(slot_name, "bindings.inputs")
        seen.add(slot_name)
    for slot_name in output_names:
        _check_binding_name(slot_name, "bindings.outputs")
        if slot_name in seen:
            _refuse(
                "duplicate_slot",
                f"bindings.outputs.{slot_name}",
                f"binding {slot_name} is declared as both input and output",
            )
    slug = _slug(name) if name else ""
    module_id = f"{slug}-bound-form" if slug else "bound-form"
    title = name.strip() if isinstance(name, str) and name.strip() else "Bound form"
    slots_inputs = {slot_name: {"value_type": "workbook_binding"} for slot_name in input_names}
    slots_outputs = {slot_name: {"value_type": "workbook_binding"} for slot_name in output_names}
    bindings: dict[str, Any] = {}
    for slot_name in input_names:
        bindings[slot_name] = {"source": {"kind": "workbook.bindings.input", "name": slot_name}}
    for slot_name in output_names:
        bindings[slot_name] = {"source": {"kind": "workbook.bindings.output", "name": slot_name}}
    return {
        "manifest_version": MANIFEST_VERSION,
        "id": module_id,
        "kind": BOUND_FORM_KIND,
        "title": title,
        "slots": {"inputs": slots_inputs, "outputs": slots_outputs},
        "bindings": bindings,
    }


def _check_binding_name(name: object, path: str) -> str:
    if not isinstance(name, str) or not _BINDING_NAME_PATTERN.fullmatch(name):
        _refuse("invalid_manifest", path, "binding name must be an identifier")
    return name


def declared_binding_names(source: Workbook | Mapping[str, Any]) -> tuple[frozenset[str], frozenset[str]]:
    """Declared v1 input and output binding names. Not cells, not labels."""
    inputs, outputs, _name = _binding_maps(source)
    return frozenset(inputs), frozenset(outputs)


def check_bound_form(manifest: Mapping[str, Any]) -> None:
    """Kind-specific correspondence for bound-form (in addition to the schema)."""
    if manifest.get("kind") != BOUND_FORM_KIND:
        return
    slots = manifest.get("slots")
    bindings = manifest.get("bindings")
    if not isinstance(slots, Mapping) or not isinstance(bindings, Mapping):
        _refuse("invalid_manifest", "", "manifest must have slots and bindings")
    inputs = slots.get("inputs", {})
    outputs = slots.get("outputs", {})
    if not isinstance(inputs, Mapping) or not isinstance(outputs, Mapping):
        _refuse("invalid_manifest", "slots", "inputs and outputs must be objects")
    overlap = set(inputs) & set(outputs)
    if overlap:
        name = sorted(overlap)[0]
        _refuse(
            "duplicate_slot",
            f"slots.outputs.{name}",
            f"binding {name} is declared as both input and output",
        )
    for name in inputs:
        source = _binding_source(bindings, name)
        if source.get("kind") != "workbook.bindings.input" or source.get("name") != name:
            _refuse(
                "incompatible_binding",
                f"bindings.{name}",
                "bound-form input slots must bind to workbook.bindings.input with the same name",
            )
    for name in outputs:
        source = _binding_source(bindings, name)
        if source.get("kind") != "workbook.bindings.output" or source.get("name") != name:
            _refuse(
                "incompatible_binding",
                f"bindings.{name}",
                "bound-form output slots must bind to workbook.bindings.output with the same name",
            )


def _binding_source(bindings: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    binding = bindings.get(name)
    if not isinstance(binding, Mapping):
        return {}
    source = binding.get("source")
    return source if isinstance(source, Mapping) else {}


def check_formula_issues(manifest: Mapping[str, Any]) -> None:
    """Kind-specific correspondence for formula-issues (in addition to the schema)."""
    if manifest.get("kind") != FORMULA_ISSUES_KIND:
        return
    slots = manifest.get("slots")
    bindings = manifest.get("bindings")
    if not isinstance(slots, Mapping) or not isinstance(bindings, Mapping):
        _refuse("invalid_manifest", "", "manifest must have slots and bindings")
    inputs = slots.get("inputs", {})
    outputs = slots.get("outputs", {})
    if not isinstance(inputs, Mapping) or not isinstance(outputs, Mapping):
        _refuse("invalid_manifest", "slots", "inputs and outputs must be objects")
    if set(inputs) != {"diagnostics"} or outputs:
        _refuse("invalid_manifest", "slots", "formula-issues requires only input slot diagnostics")
    slot = inputs.get("diagnostics")
    if not isinstance(slot, Mapping) or slot.get("value_type") != "diagnostics" or slot.get("required") is False:
        _refuse(
            "invalid_manifest",
            "slots.inputs.diagnostics",
            "diagnostics must be a required diagnostics slot",
        )
    source = _binding_source(bindings, "diagnostics")
    if source.get("kind") != "session.diagnostics":
        _refuse(
            "incompatible_binding",
            "bindings.diagnostics",
            "formula-issues must bind diagnostics to session.diagnostics",
        )


def check_array_preview(manifest: Mapping[str, Any]) -> None:
    """Kind-specific correspondence for array-preview (in addition to the schema)."""
    if manifest.get("kind") != ARRAY_PREVIEW_KIND:
        return
    slots = manifest.get("slots")
    bindings = manifest.get("bindings")
    if not isinstance(slots, Mapping) or not isinstance(bindings, Mapping):
        _refuse("invalid_manifest", "", "manifest must have slots and bindings")
    inputs = slots.get("inputs", {})
    outputs = slots.get("outputs", {})
    if not isinstance(inputs, Mapping) or not isinstance(outputs, Mapping):
        _refuse("invalid_manifest", "slots", "inputs and outputs must be objects")
    if set(inputs) != {"preview"} or outputs:
        _refuse("invalid_manifest", "slots", "array-preview requires only input slot preview")
    slot = inputs.get("preview")
    if not isinstance(slot, Mapping) or slot.get("value_type") != "array_preview" or slot.get("required") is False:
        _refuse(
            "invalid_manifest",
            "slots.inputs.preview",
            "preview must be a required array_preview slot",
        )
    source = _binding_source(bindings, "preview")
    if source.get("kind") != "session.array_result":
        _refuse(
            "incompatible_binding",
            "bindings.preview",
            "array-preview must bind preview to session.array_result",
        )


def check_view_composition(manifest: Mapping[str, Any]) -> None:
    """Kind-specific correspondence for view-composition (in addition to the schema)."""
    if manifest.get("kind") != VIEW_COMPOSITION_KIND:
        return
    slots = manifest.get("slots")
    bindings = manifest.get("bindings")
    layout = manifest.get("layout")
    if not isinstance(slots, Mapping) or not isinstance(bindings, Mapping):
        _refuse("invalid_manifest", "", "manifest must have slots and bindings")
    inputs = slots.get("inputs", {})
    outputs = slots.get("outputs", {})
    if not isinstance(inputs, Mapping) or not isinstance(outputs, Mapping):
        _refuse("invalid_manifest", "slots", "inputs and outputs must be objects")
    if inputs or outputs:
        _refuse("invalid_manifest", "slots", "view-composition must have empty slots")
    if bindings:
        _refuse("invalid_manifest", "bindings", "view-composition must have empty bindings")
    if not isinstance(layout, list) or not layout:
        _refuse("invalid_manifest", "layout", "view-composition requires a non-empty layout")
    panels: set[str] = set()
    modules: set[str] = set()
    for index, entry in enumerate(layout):
        path = f"layout.{index}"
        if not isinstance(entry, Mapping):
            _refuse("invalid_manifest", path, "layout entry must be an object")
        module_id = entry.get("module_id")
        panel = entry.get("panel")
        if not isinstance(module_id, str) or not _ID_PATTERN.fullmatch(module_id):
            _refuse("invalid_manifest", f"{path}.module_id", "module_id must be a kebab-case identifier")
        if panel not in COMPOSITION_PANELS:
            _refuse("invalid_manifest", f"{path}.panel", f"unknown panel {panel!r}")
        if panel in panels:
            _refuse("duplicate_panel", path, f"panel {panel} appears more than once")
        if module_id in modules:
            _refuse("duplicate_module", path, f"module {module_id} appears more than once")
        panels.add(panel)
        modules.add(module_id)
        if panel not in PANEL_MODULE_KIND:
            _refuse("invalid_manifest", f"{path}.panel", f"unknown panel {panel}")


def check_manifest_bindings_declared(
    manifest: Mapping[str, Any],
    source: Workbook | Mapping[str, Any] | Bindings,
) -> None:
    """Refuse a manifest that names a binding the workbook does not declare."""
    if isinstance(source, Bindings):
        declared_inputs, declared_outputs = frozenset(source.inputs), frozenset(source.outputs)
    else:
        declared_inputs, declared_outputs = declared_binding_names(source)
    slots = manifest.get("slots")
    bindings = manifest.get("bindings")
    if not isinstance(slots, Mapping) or not isinstance(bindings, Mapping):
        _refuse("invalid_manifest", "", "manifest must have slots and bindings")
    inputs = slots.get("inputs", {})
    outputs = slots.get("outputs", {})
    if not isinstance(inputs, Mapping) or not isinstance(outputs, Mapping):
        _refuse("invalid_manifest", "slots", "inputs and outputs must be objects")
    for name in inputs:
        if name not in declared_inputs:
            _refuse("unknown_binding", f"bindings.{name}", f"workbook has no input binding {name}")
        binding = bindings.get(name)
        source_obj = binding.get("source") if isinstance(binding, Mapping) else None
        named = source_obj.get("name") if isinstance(source_obj, Mapping) else None
        if named != name:
            _refuse("unknown_binding", f"bindings.{name}", "generated manifests may only name declared bindings")
    for name in outputs:
        if name not in declared_outputs:
            _refuse("unknown_binding", f"bindings.{name}", f"workbook has no output binding {name}")
        binding = bindings.get(name)
        source_obj = binding.get("source") if isinstance(binding, Mapping) else None
        named = source_obj.get("name") if isinstance(source_obj, Mapping) else None
        if named != name:
            _refuse("unknown_binding", f"bindings.{name}", "generated manifests may only name declared bindings")
    for name, binding in bindings.items():
        if not isinstance(binding, Mapping):
            continue
        source_obj = binding.get("source")
        if not isinstance(source_obj, Mapping):
            continue
        kind = source_obj.get("kind")
        named = source_obj.get("name")
        if kind == "workbook.bindings.input" and named not in declared_inputs:
            _refuse("unknown_binding", f"bindings.{name}", f"workbook has no input binding {named}")
        if kind == "workbook.bindings.output" and named not in declared_outputs:
            _refuse("unknown_binding", f"bindings.{name}", f"workbook has no output binding {named}")

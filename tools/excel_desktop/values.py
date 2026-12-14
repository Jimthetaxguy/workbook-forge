"""Typed cell value helpers shared by observe and compare."""

from __future__ import annotations

import math
import re
from typing import Any

ERROR_TOKEN = re.compile(
    r"^#(NULL!|DIV/0!|VALUE!|REF!|NAME\?|NUM!|N/A|GETTING_DATA|SPILL!|CALC!|FIELD!|UNKNOWN!)$"
)
REF_TOKEN = re.compile(r"^([^!]+)!([A-Z]{1,3}[1-9][0-9]{0,6})$")


def split_ref(ref: str) -> tuple[str, str]:
    match = REF_TOKEN.fullmatch(ref)
    if match is None:
        raise ValueError(f"invalid observe ref: {ref!r}")
    return match.group(1), match.group(2)


def classify_raw(value: Any) -> dict[str, Any]:
    """Map a raw Excel/automation/engine value to a receipt cell payload."""
    if value is None:
        return {"type": "blank", "value": None, "error": None}
    if isinstance(value, bool):
        return {"type": "boolean", "value": value, "error": None}
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        if not math.isfinite(number):
            return {"type": "error", "value": None, "error": "#NUM!"}
        if number.is_integer() and abs(number) < 2**53:
            return {"type": "number", "value": int(number), "error": None}
        return {"type": "number", "value": number, "error": None}
    if isinstance(value, str):
        text = value.strip()
        if text == "" or text.casefold() in {"none", "null"}:
            return {"type": "blank", "value": None, "error": None}
        if ERROR_TOKEN.fullmatch(text):
            return {"type": "error", "value": None, "error": text}
        # Excel sometimes returns localized error variants; keep as text if unknown.
        if text.startswith("#") and text.endswith("!"):
            return {"type": "error", "value": None, "error": "#UNKNOWN!"}
        return {"type": "text", "value": value, "error": None}
    if isinstance(value, dict):
        if "error" in value:
            err = str(value["error"])
            if not ERROR_TOKEN.fullmatch(err):
                err = "#UNKNOWN!"
            return {"type": "error", "value": None, "error": err}
        if "value" in value:
            return classify_raw(value["value"])
    return {"type": "text", "value": str(value), "error": None}


def nearly_equal(left: float, right: float, *, tol: float = 1e-9) -> bool:
    if math.isnan(left) and math.isnan(right):
        return True
    return abs(left - right) <= tol * max(1.0, abs(left), abs(right))


def values_match(expected: Any, observed: dict[str, Any], *, tol: float = 1e-9) -> bool:
    """Compare an independent expected value to an observed receipt cell."""
    obs_type = observed.get("type")
    if isinstance(expected, dict) and "error" in expected:
        return obs_type == "error" and observed.get("error") == expected["error"]
    if expected is None:
        return obs_type == "blank"
    if isinstance(expected, bool):
        return obs_type == "boolean" and observed.get("value") is expected
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        if obs_type != "number":
            return False
        return nearly_equal(float(expected), float(observed["value"]), tol=tol)
    if isinstance(expected, str):
        if ERROR_TOKEN.fullmatch(expected):
            return obs_type == "error" and observed.get("error") == expected
        return obs_type == "text" and observed.get("value") == expected
    return False

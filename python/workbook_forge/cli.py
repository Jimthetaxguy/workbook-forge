"""Command-line access to independent Python and optional Rust engines.

``main`` dispatches to one command helper per subcommand (intake, calculate,
extract, agent, run/scenario) so argument handling stays next to the work it
runs.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .catalog import workbook_capabilities
from .suggest import suggestion_hint
from .workbook import WorkbookError, os_error_message


EXAMPLES = """\
examples:
  workbook-forge scenario --xlsx scenario.xlsx    write the synthetic example workbook
  workbook-forge intake scenario.xlsx --summary   versions, counts and what was not carried
  workbook-forge intake scenario.xlsx --insights  compact agent overview (samples, not every cell)
  workbook-forge intake scenario.xlsx --map --limit 40   paged cell map for agent context
  workbook-forge intake scenario.xlsx --markdown  a readable scan with cell coordinates
  workbook-forge calculate scenario.xlsx          calculate and print the shared report
  workbook-forge extract scenario.xlsx --pattern formula --limit 20
  workbook-forge agent --scenario --output-dir exports

Run "workbook-forge COMMAND --help" for a command's options. Results go to
stdout as JSON. A failure exits 1 and writes one JSON object to stderr with
"error" and, when the failure has a stable name, "code"."""

TOOLKIT_BINDINGS_HELP = (
    'JSON file of explicit input and output cells: {"inputs": {"NAME": {"sheet": "S", '
    '"address": "B1", "kind": "number"}}, "outputs": {"NAME": {"sheet": "S", "address": "C1"}}}'
)


def _version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("workbook_forge")
    except PackageNotFoundError:
        return "(not installed; running from a source tree)"


def _pattern_ids() -> list[str]:
    from .extraction import pattern_catalog

    try:
        return [spec["id"] for spec in pattern_catalog()["patterns"]]
    except (OSError, ValueError, KeyError, TypeError):
        return []


class _Output:
    """Name the argument whose output could not be written, never its path."""

    def __init__(self, role: str):
        self.role = role

    def __enter__(self):
        return self

    def __exit__(self, kind, error, traceback):
        if isinstance(error, OSError):
            raise OSError(f"cannot write {self.role}: {os_error_message(error)}") from error
        return False


def _json_object(pairs: list[tuple[object, object]]) -> dict:
    value: dict = {}
    for key, item in pairs:
        if not isinstance(key, str):
            raise ValueError("JSON object keys must be strings")
        if key in value:
            raise ValueError(f"duplicate JSON key: {key}")
        value[key] = item
    return value


def _object(source: str, role: str = "input") -> dict:
    from .model import reject_json_nesting

    reject_json_nesting(source)
    try:
        value = json.loads(source, object_pairs_hook=_json_object)
    except RecursionError as exc:
        raise ValueError("JSON nesting exceeds the reader limit") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"{role} is not valid JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{role} must be a JSON object")
    return value


def _bytes(path: Path, role: str, *, bounded: bool = True) -> bytes:
    """Read one named argument's file; the message names the argument, never the path."""
    try:
        if bounded and path.stat().st_size > 128 * 1024 * 1024:
            raise ValueError(f"{role} exceeds 128 MiB")
        return path.read_bytes()
    except OSError as error:
        raise OSError(f"cannot read {role}: {os_error_message(error)}") from error


def _read(path: Path, role: str) -> dict:
    raw = _bytes(path, role)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError(f"{role} is not UTF-8 text") from error
    return _object(text, role)


def _bindings(selected: dict) -> dict:
    unknown = sorted(set(selected) - {"inputs", "outputs"})
    if unknown:
        raise ValueError(
            f"bindings accept only inputs and outputs; unknown key {unknown[0]}"
            + suggestion_hint(unknown[0], ("inputs", "outputs"))
        )
    return selected


def _model(path: Path, bindings: Path | None, backend: str):
    from .toolkit import WorkbookModel
    from .xlsx import import_xlsx

    selected = _bindings(_read(bindings, "--bindings file")) if bindings else {}
    if path.suffix.lower() == ".xlsx":
        return import_xlsx(path, backend=backend, **selected)
    document = _read(path, "source")
    document.update(selected)
    return WorkbookModel(document=document, backend=backend)


def _agent_loop(adapter, source, destination) -> int:
    """Serve bounded JSON lines; a bad request never becomes multiple requests."""
    from .model import ModelError, reject_json_nesting

    maximum = 1024 * 1024

    def reject(code: str, message: str) -> dict:
        return {
            "schema_version": 1, "id": None, "operation": None, "ok": False,
            "revision": adapter.revision, "error": {"code": code, "message": message},
        }

    def reject_constant(value: str):
        raise ValueError(f"nonfinite JSON constant: {value}")

    while raw := source.readline(maximum + 2):
        payload = raw.removesuffix(b"\n")
        if len(payload) > maximum:
            # Discard only the rest of this oversized line, using bounded reads.
            while not raw.endswith(b"\n"):
                raw = source.readline(maximum + 2)
                if not raw:
                    break
            response = reject("resource_limit", "request exceeds 1 MiB UTF-8")
        else:
            try:
                text = payload.decode("utf-8")
                reject_json_nesting(text)
                request = json.loads(
                    text,
                    parse_constant=reject_constant,
                    object_pairs_hook=_json_object,
                )
            except ModelError as error:
                response = reject(error.code, error.message)
            except (ValueError, UnicodeError, RecursionError):
                response = reject("invalid_request", "request must be one valid UTF-8 JSON object")
            else:
                response = adapter.handle(request)
        destination.write(json.dumps(response, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n")
        destination.flush()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="workbook-forge",
        description="Inspect, execute, and export typed workbook models",
        epilog=EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {_version()}")
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")
    commands.add_parser("capabilities", help="show primitive and backend support")
    inspect = commands.add_parser("inspect", help="inspect an XLSX or a model interchange document")
    inspect.add_argument("source", type=Path, help="an .xlsx workbook or a model interchange .json document")
    inspect.add_argument("--bindings", type=Path, help=TOOLKIT_BINDINGS_HELP)
    intake = commands.add_parser("intake", help="read an XLSX into the canonical workbook model")
    intake.add_argument("source", type=Path, help="the .xlsx workbook to read; it is never modified")
    intake_view = intake.add_mutually_exclusive_group()
    intake_view.add_argument("--summary", action="store_true", help="print versions and counts instead of the model")
    intake_view.add_argument(
        "--insights",
        action="store_true",
        help="print a compact agent overview (counts and address samples, not every cell)",
    )
    intake_view.add_argument("--markdown", action="store_true", help="print a readable scan with cell coordinates")
    intake_view.add_argument("--map", action="store_true", help="print the coordinate-preserving cell map")
    intake_view.add_argument("--paired", action="store_true", help="print the scan, the cell map, and their cross-check")
    intake.add_argument(
        "--offset",
        type=int,
        default=0,
        help="cell page offset for --markdown/--map/--paired (requires --limit)",
    )
    intake.add_argument(
        "--limit",
        type=int,
        default=None,
        help="max cells for --markdown/--map/--paired (1..100); omit for the full dump",
    )
    intake.add_argument(
        "--sample-limit",
        type=int,
        default=None,
        help="sample size for --insights (1..100; default 20)",
    )
    calculate_command = commands.add_parser(
        "calculate", help="calculate a canonical workbook and print the shared report"
    )
    calculate_command.add_argument(
        "source", type=Path, help="an .xlsx workbook or a canonical workbook-model .json document"
    )
    calculate_command.add_argument(
        "--bindings", type=Path,
        help='canonical inputs and outputs applied before calculation, as JSON: '
             '{"inputs": {"NAME": {"sheet": "S", "address": "B1"}}, "outputs": {...}}',
    )
    calculate_command.add_argument("--model", type=Path, help="write the calculated canonical model to a new JSON file")
    calculate_command.add_argument("--xlsx", type=Path, help="write a new xlsx workbook")
    extract = commands.add_parser("extract", help="extract namespace-aware XLSX patterns and formula mappings")
    extract.add_argument("source", type=Path, help="the .xlsx workbook to read; it is never modified")
    extract.add_argument(
        "--pattern", dest="patterns", action="append", metavar="ID",
        help="pattern ID; repeat to select multiple patterns (default: all). IDs: " + ", ".join(_pattern_ids()),
    )
    extract.add_argument("--sheet", help="limit extraction to one worksheet")
    extract.add_argument("--offset", type=int, default=0, help="first record to return (default: 0)")
    extract.add_argument("--limit", type=int, default=100, help="records per page, 1 through 100 (default: 100)")
    scenario = commands.add_parser("scenario", help="run the operating-scenario example")
    scenario.add_argument("--model", type=Path, help="write a new model interchange document")
    run = commands.add_parser("run", help="calculate a model or supported XLSX output closure")
    run.add_argument("source", type=Path, help="an .xlsx workbook or a model interchange .json document")
    run.add_argument("--bindings", type=Path, help=TOOLKIT_BINDINGS_HELP)
    agent = commands.add_parser(
        "agent", help="serve bounded SDK operations over JSON lines",
        description="Read one JSON request per line from stdin and write one JSON reply per line to stdout. "
                    "EOF ends the session.",
        epilog='example request: {"id":"1","operation":"discover","arguments":{}}',
    )
    agent.add_argument("source", type=Path, nargs="?", help="an .xlsx workbook or a model interchange .json document")
    agent.add_argument("--scenario", action="store_true", help="start with the synthetic operating planner")
    agent.add_argument("--bindings", type=Path, help=TOOLKIT_BINDINGS_HELP)
    agent.add_argument("--output-dir", type=Path, required=True, help="host-selected directory for new XLSX exports")
    for command in (inspect, scenario, run, agent):
        command.add_argument(
            "--backend", choices=("python", "rust"), default="python",
            help="calculating engine: python (default) or rust, the optional native bridge",
        )
    for command in (scenario, run):
        command.add_argument(
            "--inputs", default="{}", help='JSON object of named input values, for example {"unit_price": 25}'
        )
        command.add_argument("--workers", type=int, default=1, help="calculation worker threads (default: 1)")
        command.add_argument("--xlsx", type=Path, help="write a new Excel workbook")
    return parser


def _cmd_intake(args: argparse.Namespace) -> int:
    from .intake import intake_workbook_model, summarize
    from .model import content_fingerprint
    from .views import cell_map, insights, markdown_scan, paired_views

    # The package reader applies its own size limits.
    raw = _bytes(args.source, "source", bounded=False)
    fingerprint = content_fingerprint(raw)
    model = intake_workbook_model(args.source)
    page_kwargs: dict = {}
    if args.limit is not None or args.offset:
        page_kwargs["offset"] = args.offset
        page_kwargs["limit"] = args.limit
    if args.summary:
        print(json.dumps(summarize(model, source_fingerprint=fingerprint), ensure_ascii=False, allow_nan=False))
    elif args.insights:
        insight_kwargs: dict = {"source_fingerprint": fingerprint}
        if args.sample_limit is not None:
            insight_kwargs["sample_limit"] = args.sample_limit
        print(json.dumps(insights(model, **insight_kwargs), ensure_ascii=False, allow_nan=False))
    elif args.markdown:
        sys.stdout.write(markdown_scan(model, source_fingerprint=fingerprint, **page_kwargs))
    elif args.map:
        print(
            json.dumps(
                cell_map(model, source_fingerprint=fingerprint, **page_kwargs),
                ensure_ascii=False,
                allow_nan=False,
            )
        )
    elif args.paired:
        print(
            json.dumps(
                paired_views(model, source_fingerprint=fingerprint, **page_kwargs),
                ensure_ascii=False,
                allow_nan=False,
            )
        )
    else:
        sys.stdout.write(model.to_json() + "\n")
    return 0


def _cmd_calculate(args: argparse.Namespace) -> int:
    from .canonical_xlsx import export_canonical
    from .intake import intake_workbook_model
    from .model import calculate as calculate_model
    from .model import calculation_report, hydrate

    raw = _bytes(args.source, "source")
    if args.source.suffix.lower() == ".xlsx":
        workbook = intake_workbook_model(args.source)
    else:
        workbook = hydrate(raw)
    if args.bindings is not None:
        selected = _bindings(_read(args.bindings, "--bindings file"))
        document = workbook.to_dict()
        document["bindings"] = selected
        workbook = hydrate(json.dumps(document))
    workbook = calculate_model(workbook)
    if args.model is not None:
        with _Output("--model file"), args.model.open("x", encoding="utf-8") as stream:
            stream.write(workbook.to_json())
            stream.write("\n")
    if args.xlsx is not None:
        with _Output("--xlsx file"):
            export_canonical(workbook, args.xlsx)
    print(json.dumps(calculation_report(workbook, raw), ensure_ascii=False, allow_nan=False))
    return 0


def _cmd_extract(args: argparse.Namespace) -> int:
    from .extraction import extract_xlsx

    result = extract_xlsx(
        args.source, patterns=args.patterns, sheet=args.sheet, offset=args.offset, limit=args.limit
    )
    # Keep the wire encoding within the extractor's checked byte budget.
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
    return 0


def _cmd_agent(args: argparse.Namespace) -> int:
    from .agent import AgentWorkbook
    from .toolkit import operating_scenario

    if bool(args.source) == args.scenario:
        raise ValueError("agent requires exactly one source or --scenario")
    if args.scenario and args.bindings:
        raise ValueError("--bindings requires a source workbook")
    model = (
        operating_scenario(backend=args.backend)
        if args.scenario
        else _model(args.source, args.bindings, args.backend)
    )
    adapter = AgentWorkbook(model, output_dir=args.output_dir)
    if sys.stdin.isatty():
        # Only a person at a terminal sees this; a host's pipe never does.
        print(
            'workbook-forge agent: reading one JSON request per line, for example '
            '{"id":"1","operation":"discover","arguments":{}}; end with Ctrl-D',
            file=sys.stderr,
        )
    return _agent_loop(adapter, sys.stdin.buffer, sys.stdout)


def _cmd_run_or_scenario(args: argparse.Namespace) -> int:
    from .toolkit import operating_scenario
    from .xlsx import export_xlsx

    model = (
        operating_scenario(backend=args.backend)
        if args.command == "scenario"
        else _model(args.source, args.bindings, args.backend)
    )
    inputs = _object(args.inputs, "--inputs")
    if inputs:
        model.set_inputs(inputs)
    result = model.calculate(workers=args.workers)
    if result["diagnostics"] or result["stale"]:
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        return 1
    if args.xlsx:
        with _Output("--xlsx file"):
            export_xlsx(model, args.xlsx, report=result)
    if args.command == "scenario" and args.model:
        # This is a portable interchange artifact, not a live state store.
        with _Output("--model file"), args.model.open("x", encoding="utf-8") as stream:
            json.dump(model.to_dict(), stream, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help(sys.stderr)
        return 2
    from .canonical_xlsx import CanonicalPackageError

    try:
        if args.command == "intake":
            return _cmd_intake(args)
        if args.command == "calculate":
            return _cmd_calculate(args)
        if args.command == "extract":
            return _cmd_extract(args)
        if args.command == "agent":
            return _cmd_agent(args)
        if args.command == "capabilities":
            print(json.dumps(workbook_capabilities(), ensure_ascii=False, allow_nan=False))
            return 0
        if args.command == "inspect":
            print(
                json.dumps(
                    _model(args.source, args.bindings, args.backend).inspect(),
                    ensure_ascii=False,
                    allow_nan=False,
                )
            )
            return 0
        return _cmd_run_or_scenario(args)
    except (
        ValueError,
        OSError,
        RuntimeError,
        KeyError,
        TypeError,
        ImportError,
        RecursionError,
        WorkbookError,
        CanonicalPackageError,
    ) as error:
        message = os_error_message(error) if isinstance(error, OSError) else str(error)
        payload: dict[str, object] = {"error": message}
        code = getattr(error, "code", None)
        if isinstance(code, str) and code:
            payload["code"] = code
        print(json.dumps(payload, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

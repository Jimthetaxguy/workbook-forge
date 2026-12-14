"""CLI entry: python -m tools.excel_desktop <generate|observe|compare> ..."""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in {"-h", "--help"}:
        print(
            "usage: python -m tools.excel_desktop {generate|observe|compare} ...\n"
            "  generate  synthetic workbooks + observe manifest\n"
            "  observe   Excel Desktop full recalc → sanitized receipts\n"
            "  compare   receipts vs independent expected (+ engine diffs)"
        )
        return 0 if args else 2
    command, rest = args[0], args[1:]
    if command == "generate":
        from .generate import main as generate_main

        return generate_main(rest)
    if command == "observe":
        from .observe import main as observe_main

        return observe_main(rest)
    if command == "compare":
        from .compare import main as compare_main

        return compare_main(rest)
    print(f"unknown command: {command}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

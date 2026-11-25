"""Printing: JSON for agents (--json), plain text for people. Errors are JSON too in JSON mode."""

from __future__ import annotations

import json
from typing import Any, Iterable, TextIO

from .errors import SreError


class Printer:
    def __init__(self, stdout: TextIO, stderr: TextIO, json_mode: bool = False):
        self.stdout = stdout
        self.stderr = stderr
        self.json_mode = json_mode

    def emit(self, data: Any, text: str | None = None) -> None:
        if self.json_mode:
            self.stdout.write(json.dumps(data, indent=2, ensure_ascii=False, default=str) + "\n")
        else:
            body = text if text is not None else json.dumps(data, indent=2, ensure_ascii=False, default=str)
            self.stdout.write(body.rstrip("\n") + "\n")

    def info(self, message: str) -> None:
        self.stderr.write(message.rstrip("\n") + "\n")

    def error(self, err: SreError) -> None:
        if self.json_mode:
            self.stdout.write(json.dumps({"error": err.to_dict()}, indent=2, ensure_ascii=False) + "\n")
            return
        lines = [f"error: {err.message}"]
        lines += [f"  - {d}" for d in err.details]
        if err.hint:
            lines.append(f"hint: {err.hint}")
        self.stderr.write("\n".join(lines) + "\n")


def _cell(value: Any) -> str:
    text = "" if value is None else str(value)
    return " ".join(text.split())


def table(headers: list[str], rows: Iterable[Iterable[Any]], max_widths: dict[int, int] | None = None) -> str:
    """Left-aligned text table. Cells wider than max_widths[col] are cut with an ellipsis."""
    max_widths = max_widths or {}
    cells = [[_cell(c) for c in row] for row in rows]
    for row in cells:
        for i, c in enumerate(row):
            limit = max_widths.get(i)
            if limit and len(c) > limit:
                row[i] = c[: limit - 1] + "…"
    widths = [len(h) for h in headers]
    for row in cells:
        for i, c in enumerate(row):
            if i < len(widths):
                widths[i] = max(widths[i], len(c))
    def line(values: list[str]) -> str:
        return "  ".join(v.ljust(widths[i]) for i, v in enumerate(values)).rstrip()
    out = [line(list(headers))]
    out += [line(row + [""] * (len(headers) - len(row))) for row in cells]
    return "\n".join(out)

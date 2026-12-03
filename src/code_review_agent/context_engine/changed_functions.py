"""Full source of the functions a diff changes, for the model stages.

A diff hunk shows three lines of context. Real-PR misses (an unvalidated file
extension used several lines later, a removed escaping helper) needed the whole
enclosing function. This module renders each changed Python function in full
(from the verified head source) and a fixed window for other languages, with
line numbers so the model can cite exact lines.
"""

from __future__ import annotations

import ast

from code_review_agent.diff_parser import DiffParser

MAX_CONTEXT_CHARS = 12_000
WINDOW = 15  # lines around changes outside a Python function, or in other languages


def _enclosing_ranges(tree: ast.AST, lines: set[int]) -> tuple[list[tuple[int, int]], set[int]]:
    """Innermost function containing each changed line; returns ranges and uncovered lines."""
    functions = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        and getattr(node, "end_lineno", None)
    ]
    ranges: set[tuple[int, int]] = set()
    uncovered: set[int] = set()
    for line in lines:
        containing = [f for f in functions if f.lineno <= line <= (f.end_lineno or f.lineno)]
        if not containing:
            uncovered.add(line)
            continue
        inner = max(containing, key=lambda f: f.lineno)
        start = min([inner.lineno] + [d.lineno for d in inner.decorator_list])
        ranges.add((start, inner.end_lineno or inner.lineno))
    return sorted(ranges), uncovered


def _windows(lines: set[int], total: int) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for line in sorted(lines):
        start, end = max(1, line - WINDOW), min(total, line + WINDOW)
        if merged and start <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def build_changed_function_context(
    raw_diff: str, sources: dict[str, str], max_chars: int = MAX_CONTEXT_CHARS
) -> str:
    """Numbered source of changed functions (Python) or windows (other files)."""
    blocks: list[str] = []
    used = 0
    truncated = False
    for fd in DiffParser.parse_diff(raw_diff or "").files:
        text = sources.get(fd.target_file)
        added = {ln for ln, _ in DiffParser.extract_added_lines_with_numbers(fd)}
        if fd.is_deleted_file or not text or not added:
            continue
        lines = text.splitlines()
        ranges: list[tuple[int, int]] = []
        if fd.target_file.endswith(".py"):
            try:
                found, uncovered = _enclosing_ranges(ast.parse(text), added)
                ranges = found + _windows(uncovered, len(lines))
            except SyntaxError:
                ranges = _windows(added, len(lines))
        else:
            ranges = _windows(added, len(lines))
        for start, end in sorted(set(ranges)):
            body = "\n".join(
                f"{'+' if n in added else ' '}{n:5d} | {lines[n - 1]}"
                for n in range(start, min(end, len(lines)) + 1)
            )
            block = f"### {fd.target_file} (lines {start}-{end}; '+' = changed)\n```\n{body}\n```"
            if used + len(block) > max_chars:
                truncated = True
                break
            blocks.append(block)
            used += len(block)
        if truncated:
            break
    if not blocks:
        return ""
    header = "Full source of the changed functions (verified head):\n"
    note = "\n(Context truncated at the size limit.)" if truncated else ""
    return header + "\n\n".join(blocks) + note

"""
aic_tools.notebook — Read notebook cell outputs from .ipynb JSON.

Bypasses the built-in read_notebook_cell_output tool size limit by reading
the .ipynb JSON directly from disk.

Usage (CLI):
    python -m aic_tools.notebook <notebook.ipynb>                     # overview of every cell (same as --summary)
    python -m aic_tools.notebook <notebook.ipynb> --summary [--tail N]
    python -m aic_tools.notebook <notebook.ipynb> --errors            # error outputs; exit status 1 if there are any
    python -m aic_tools.notebook <notebook.ipynb> <cell_number> [max_lines]
    python -m aic_tools.notebook <notebook.ipynb> last [max_lines]    # the last code cell that has output
    python -m aic_tools.notebook <notebook.ipynb> <cell_number> --grep PATTERN
    python -m aic_tools.notebook <notebook.ipynb> --image <cell_number> [--out file.png]
    python -m aic_tools.notebook <notebook.ipynb> --by-id <cell_id> [max_lines]
    python -m aic_tools.notebook <notebook.ipynb> --list

Usage (API):
    from aic_tools.notebook import (read_cell_output, read_cell_output_by_id, read_last_output,
                                    list_cells, summarize, find_errors, extract_images)
    read_cell_output("path/to/notebook.ipynb", 14)
    read_cell_output("path/to/notebook.ipynb", 14, full=True)
    read_cell_output("path/to/notebook.ipynb", 14, grep="Rg")
    read_cell_output_by_id("path/to/notebook.ipynb", "VSC-abc123")

Arguments:
    notebook     Path to the .ipynb file
    cell_number  1-based number over ALL cells, markdown cells included (matches
                 VS Code display); the overview prints the numbers
    max_lines    Max lines to print (default: 100, 0 = all)
    --summary    One line per cell: number, type, execution count, first line, and
                 what the outputs are (stdout / stderr lines, images, other results,
                 errors); --tail N also prints the last N stdout lines of each cell
    --errors     List the error outputs (cell, ename, evalue); exit status 1 if any
    last         The last code cell that has any output
    --grep PAT   Print only the output lines that match the regular expression PAT
                 (the whole output is searched, max_lines applies to the matches)
    --image N    Write the images of cell N to files and print their paths
                 (--out FILE sets the name; default: a temporary folder)
    --list       List all cells with number, ID, type, and first line (no outputs)
    --by-id      Look up a cell by its VS Code cell ID
    --full       Show all output types including tracebacks and all mime types
                 (stderr streams are always shown, labelled [stderr])

A markdown cell prints its first lines instead of "no output".

Routing rule for AI assistants:
    After copilot_getNotebookSummary, check each cell's mime types.
    If a cell has application/vnd.code.notebook.stdout, call this tool
    instead of read_notebook_cell_output — the built-in tool will fail
    with "output too large" for stdout-heavy cells.
    Do not guess cell numbers: run the overview first.
"""

import argparse
import base64
import json
import re
import sys
import tempfile
from pathlib import Path

MARKDOWN_LINES = 10


def _load_notebook(nb_path):
    """Load and return (path, notebook_dict)."""
    path = Path(nb_path)
    if not path.exists():
        raise FileNotFoundError(f"Notebook not found: {nb_path}")
    with open(path, encoding="utf-8") as f:
        return path, json.load(f)


def _source(cell) -> str:
    source = cell.get("source", "")
    return "".join(source) if isinstance(source, list) else source


def _text(value) -> str:
    return "".join(value) if isinstance(value, list) else str(value)


def _format_cell_outputs(cell, cell_number: int, max_lines: int, full: bool) -> str:
    """Format the outputs of a single code cell."""
    if cell["cell_type"] != "code":
        lines = _source(cell).splitlines()
        shown = lines[:MARKDOWN_LINES]
        more = f"\n... ({len(lines) - MARKDOWN_LINES} more lines)" if len(lines) > MARKDOWN_LINES else ""
        return (f"Cell {cell_number} is a {cell['cell_type']} cell — no output; its first lines:\n"
                + "\n".join(shown) + more)

    outputs = cell.get("outputs", [])
    if not outputs:
        return f"Cell {cell_number}: (no output)"

    lines_out: list[str] = []
    lines_out.append(
        f"Cell {cell_number} (execution_count={cell.get('execution_count')}):"
    )
    lines_out.append("")

    for out in outputs:
        out_type = out.get("output_type", "")
        if out_type == "stream":
            stream_name = out.get("name", "stdout")
            text = "".join(out.get("text", []))
            lines = text.splitlines()
            if stream_name != "stdout":
                lines_out.append(f"[{stream_name}]")
            if max_lines and len(lines) > max_lines:
                lines_out.extend(lines[:max_lines])
                lines_out.append(
                    f"... ({len(lines) - max_lines} more lines,"
                    f" use max_lines=0 to see all)"
                )
            else:
                lines_out.extend(lines)
        elif out_type in ("execute_result", "display_data"):
            data = out.get("data", {})
            if full:
                for mime, content in data.items():
                    text = "".join(content) if isinstance(content, list) else str(content)
                    lines_out.append(f"[{out_type} {mime}]")
                    lines_out.append(text)
            elif "text/plain" in data:
                lines_out.append(f"[{out_type}] {''.join(data['text/plain'])}")
            else:
                lines_out.append(f"[{out_type}] (mime types: {list(data.keys())})")
        elif out_type == "error":
            ename = out.get("ename", "")
            evalue = out.get("evalue", "")
            lines_out.append(f"[error] {ename}: {evalue}")
            if full:
                traceback = out.get("traceback", [])
                for tb_line in traceback:
                    # Traceback lines may contain ANSI escape codes
                    lines_out.append(tb_line)
        else:
            lines_out.append(f"[{out_type}]")

    return "\n".join(lines_out)


def _grep(text: str, pattern: str, max_lines: int) -> str:
    """The lines of ``text`` that match the regular expression ``pattern`` (the header line is kept)."""
    try:
        rx = re.compile(pattern)
    except re.error as exc:
        raise ValueError(f"invalid --grep pattern {pattern!r}: {exc}") from None
    lines = text.splitlines()
    header, body = lines[:1], lines[1:]
    hits = [ln for ln in body if rx.search(ln)]
    shown = hits[:max_lines] if max_lines else hits
    out = header + shown
    if len(shown) < len(hits):
        out.append(f"... ({len(hits) - len(shown)} more matching lines, use max_lines=0 to see all)")
    if not hits:
        out.append(f"(no line matches {pattern!r})")
    return "\n".join(out)


def _render(cell, cell_number: int, max_lines: int, full: bool, grep) -> str:
    if grep is None or cell["cell_type"] != "code":
        return _format_cell_outputs(cell, cell_number, max_lines, full)
    return _grep(_format_cell_outputs(cell, cell_number, 0, full), grep, max_lines)


def read_cell_output(nb_path, cell_number: int, max_lines: int = 100,
                     full: bool = False, grep=None) -> str:
    """Return the output of a notebook cell as a string.

    Args:
        nb_path:     Path to the .ipynb file (str or Path).
        cell_number: 1-based cell index (all cells, matching VS Code display).
        max_lines:   Maximum lines to return. 0 = unlimited.
        full:        If True, include full tracebacks and all mime types.
        grep:        Regular expression: keep only the matching output lines
                     (the whole output is searched; max_lines applies to the matches).

    Raises:
        FileNotFoundError: if the notebook file does not exist.
        ValueError:        if cell_number is out of range or grep is not a valid pattern.
    """
    _, nb = _load_notebook(nb_path)
    cells = nb["cells"]
    if cell_number < 1 or cell_number > len(cells):
        raise ValueError(
            f"cell_number {cell_number} out of range: the cells are numbered 1-{len(cells)}"
            f" (markdown cells count; run without a cell number for the overview)"
        )
    return _render(cells[cell_number - 1], cell_number, max_lines, full, grep)


def read_cell_output_by_id(nb_path, cell_id: str, max_lines: int = 100,
                           full: bool = False, grep=None) -> str:
    """Return the output of a notebook cell looked up by its cell ID.

    Args:
        nb_path:  Path to the .ipynb file (str or Path).
        cell_id:  The cell ID (e.g. "VSC-abc123"). Prefix '#' is stripped.
        max_lines: Maximum lines to return. 0 = unlimited.
        full:     If True, include full tracebacks and all mime types.
        grep:     Regular expression: keep only the matching output lines.

    Raises:
        FileNotFoundError: if the notebook file does not exist.
        KeyError:          if no cell with the given ID is found.
    """
    _, nb = _load_notebook(nb_path)
    cell_id = cell_id.lstrip("#")
    for i, cell in enumerate(nb["cells"]):
        cid = cell.get("id", "")
        if cid == cell_id or cid.lstrip("#") == cell_id:
            return _render(cell, i + 1, max_lines, full, grep)
    raise KeyError(f"No cell with id '{cell_id}' found")


def read_last_output(nb_path, max_lines: int = 100, full: bool = False, grep=None) -> str:
    """Return the output of the last code cell that has any output."""
    _, nb = _load_notebook(nb_path)
    for i in range(len(nb["cells"]) - 1, -1, -1):
        cell = nb["cells"][i]
        if cell["cell_type"] == "code" and cell.get("outputs"):
            return _render(cell, i + 1, max_lines, full, grep)
    return "(no code cell has output)"


def list_cells(nb_path) -> str:
    """List all cells in a notebook with number, ID, type, and first source line.

    Args:
        nb_path: Path to the .ipynb file (str or Path).

    Returns:
        A formatted table string.
    """
    _, nb = _load_notebook(nb_path)
    lines: list[str] = []
    lines.append(f"{'#':>3}  {'ID':<20}  {'Type':<8}  First line")
    lines.append("-" * 70)
    for i, cell in enumerate(nb["cells"]):
        cid = cell.get("id", "")
        ctype = cell["cell_type"]
        source = cell.get("source", "")
        if isinstance(source, list):
            source = "".join(source)
        first_line = source.split("\n", 1)[0][:50]
        lines.append(f"{i+1:>3}  {cid:<20}  {ctype:<8}  {first_line}")
    return "\n".join(lines)


def _first_line(cell, width=60) -> str:
    for line in _source(cell).splitlines():
        if line.strip():
            return line.strip()[:width]
    return ""


def _describe_outputs(cell):
    """(description, stdout lines, error names) of the outputs of a code cell."""
    stdout, stderr, images, results, errors = [], 0, 0, 0, []
    for out in cell.get("outputs", []):
        kind = out.get("output_type", "")
        if kind == "stream":
            lines = _text(out.get("text", "")).splitlines()
            if out.get("name", "stdout") == "stderr":
                stderr += len(lines)
            else:
                stdout.extend(lines)
        elif kind in ("execute_result", "display_data"):
            if any(m.startswith("image/") for m in out.get("data", {})):
                images += 1
            else:
                results += 1
        elif kind == "error":
            errors.append(out.get("ename", "error"))
    parts = []
    if stdout:
        parts.append(f"stdout {len(stdout)} lines")
    if stderr:
        parts.append(f"stderr {stderr} lines")
    if images:
        parts.append(f"{images} image{'s' if images > 1 else ''}")
    if results:
        parts.append(f"{results} result{'s' if results > 1 else ''}")
    if errors:
        parts.append("ERROR " + ", ".join(errors))
    return ", ".join(parts), stdout, errors


def summarize(nb_path, tail: int = 0) -> str:
    """One line per cell: number, type, execution count, first line and a description of the outputs.

    The numbers are the 1-based numbers of ``read_cell_output`` (markdown cells count). With ``tail`` > 0 the last
    ``tail`` stdout lines of every code cell follow its line.
    """
    _, nb = _load_notebook(nb_path)
    cells = nb["cells"]
    lines = [f"{'#':>3}  {'type':<4}  {'exec':>4}  {'first line':<60}  outputs"]
    failed = []
    for i, cell in enumerate(cells, 1):
        if cell["cell_type"] != "code":
            lines.append(f"{i:>3}  {'md':<4}  {'':>4}  {_first_line(cell):<60}")
            continue
        description, stdout, errors = _describe_outputs(cell)
        if errors:
            failed.append(i)
        count = cell.get("execution_count")
        lines.append(f"{i:>3}  {'code':<4}  {'-' if count is None else count:>4}  {_first_line(cell):<60}  {description or '(no output)'}")
        if tail and stdout:
            lines.extend(f"        | {ln[:140]}" for ln in stdout[-tail:])
    n_code = sum(c["cell_type"] == "code" for c in cells)
    lines.append(f"{len(cells)} cells, {n_code} code; "
                 + (f"cells with errors: {', '.join(map(str, failed))}" if failed else "no error outputs"))
    return "\n".join(lines)


def find_errors(nb_path) -> list:
    """The error outputs of the notebook as ``(cell_number, ename, evalue)`` tuples."""
    _, nb = _load_notebook(nb_path)
    return [(i, out.get("ename", ""), out.get("evalue", ""))
            for i, cell in enumerate(nb["cells"], 1) if cell["cell_type"] == "code"
            for out in cell.get("outputs", []) if out.get("output_type") == "error"]


_IMAGE_SUFFIX = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/svg+xml": ".svg"}


def extract_images(nb_path, cell_number: int, out=None) -> list:
    """Write the images of a code cell to files and return their paths.

    With ``out`` one image is written to exactly that path; several images get ``_1``, ``_2``, ... before the suffix.
    Without it the files go to ``<temp>/aic_notebook_images/<notebook>_cell<N>_<k><suffix>``.
    Raises ValueError if the cell number is out of range or the cell has no image.
    """
    path, nb = _load_notebook(nb_path)
    cells = nb["cells"]
    if cell_number < 1 or cell_number > len(cells):
        raise ValueError(f"cell_number {cell_number} out of range: the cells are numbered 1-{len(cells)}")
    cell = cells[cell_number - 1]
    found = []
    for output in cell.get("outputs", []) if cell["cell_type"] == "code" else []:
        data = output.get("data", {})
        for mime in _IMAGE_SUFFIX:
            if mime in data:
                found.append((mime, _text(data[mime])))
                break
    if not found:
        raise ValueError(f"cell {cell_number} has no image output")
    if out:
        target = Path(out)
        names = [target] if len(found) == 1 else [target.with_name(f"{target.stem}_{k}{target.suffix}") for k in range(1, len(found) + 1)]
    else:
        folder = Path(tempfile.gettempdir()) / "aic_notebook_images"
        names = [folder / f"{path.stem}_cell{cell_number}_{k}{_IMAGE_SUFFIX[m]}" for k, (m, _) in enumerate(found, 1)]
    written = []
    for name, (mime, content) in zip(names, found):
        name.parent.mkdir(parents=True, exist_ok=True)
        name.write_bytes(content.encode("utf-8") if mime == "image/svg+xml" else base64.b64decode(content))
        written.append(name)
    return written


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="aic_tools.notebook", description="Read notebook cell outputs from the .ipynb JSON "
                                 "(cells are numbered from 1 over all cells, markdown cells included). "
                                 "Without a cell number: the overview of every cell.")
    ap.add_argument("notebook", help="path to the .ipynb file")
    ap.add_argument("rest", nargs="*", metavar="cell [max_lines]",
                    help="a cell number or 'last' (the last code cell with output), then max_lines (default 100, 0 = all)")
    ap.add_argument("--summary", action="store_true", help="one line per cell with a description of its outputs")
    ap.add_argument("--tail", type=int, default=0, metavar="N", help="with the overview: the last N stdout lines of each cell")
    ap.add_argument("--errors", action="store_true", help="list the error outputs; exit status 1 if there are any")
    ap.add_argument("--list", action="store_true", help="list cells with number, ID, type and first line")
    ap.add_argument("--by-id", metavar="CELL_ID", help="look up a cell by its cell ID")
    ap.add_argument("--grep", metavar="PATTERN", help="only the output lines that match the regular expression")
    ap.add_argument("--image", type=int, metavar="N", help="write the images of cell N to files and print the paths")
    ap.add_argument("--out", metavar="FILE", help="with --image: the file name")
    ap.add_argument("--full", action="store_true", help="all mime types and full tracebacks")
    a = ap.parse_args(argv)

    def numbers(items):
        try:
            return [int(x) for x in items]
        except ValueError:
            ap.error(f"expected numbers, got {items!r}")

    try:
        if a.list:
            print(list_cells(a.notebook))
        elif a.errors:
            errors = find_errors(a.notebook)
            for cell, ename, evalue in errors:
                print(f"Cell {cell}: {ename}: {evalue}")
            print(f"{len(errors)} error output(s)" if errors else "no error outputs")
            return 1 if errors else 0
        elif a.image is not None:
            for p in extract_images(a.notebook, a.image, a.out):
                print(p)
        elif a.by_id:
            max_lines = numbers(a.rest[:1])[0] if a.rest else 100
            print(read_cell_output_by_id(a.notebook, a.by_id, max_lines, a.full, a.grep))
        elif not a.rest or a.summary:
            print(summarize(a.notebook, a.tail))
        elif a.rest[0] == "last":
            max_lines = numbers(a.rest[1:2])[0] if len(a.rest) > 1 else 100
            print(read_last_output(a.notebook, max_lines, a.full, a.grep))
        else:
            cell, *more = numbers(a.rest[:2])
            print(read_cell_output(a.notebook, cell, more[0] if more else 100, a.full, a.grep))
    except (FileNotFoundError, ValueError, KeyError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

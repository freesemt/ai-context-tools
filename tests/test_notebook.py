"""tests for aic_tools.notebook"""

import json
import pathlib
import tempfile
import pytest

from aic_tools.notebook import read_cell_output, read_cell_output_by_id, list_cells


def _make_notebook(cells: list[dict]) -> pathlib.Path:
    """Create a minimal .ipynb file in a temp dir and return its path."""
    nb = {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {"kernelspec": {"name": "python3", "display_name": "Python 3"}},
        "cells": cells,
    }
    p = pathlib.Path(tempfile.mktemp(suffix=".ipynb"))
    p.write_text(json.dumps(nb), encoding="utf-8")
    return p


def _code_cell(source: str, outputs: list[dict], cell_id: str = "test-id") -> dict:
    return {
        "cell_type": "code",
        "source": source,
        "metadata": {},
        "outputs": outputs,
        "execution_count": None,
        "id": cell_id,
    }


def _markdown_cell(source: str, cell_id: str = "md-id") -> dict:
    return {
        "cell_type": "markdown",
        "source": source,
        "metadata": {},
        "id": cell_id,
    }


def _stdout_output(text: str) -> dict:
    return {"output_type": "stream", "name": "stdout", "text": text}


def _stderr_output(text: str) -> dict:
    return {"output_type": "stream", "name": "stderr", "text": text}


def _error_output(ename: str, evalue: str, traceback: list[str]) -> dict:
    return {
        "output_type": "error",
        "ename": ename,
        "evalue": evalue,
        "traceback": traceback,
    }


def _display_data(data: dict) -> dict:
    return {"output_type": "display_data", "data": data, "metadata": {}}


# ---------------------------------------------------------------------------
# Basic happy-path tests
# ---------------------------------------------------------------------------

def test_read_single_line():
    nb = _make_notebook([_code_cell("print('hello')", [_stdout_output("hello\n")])])
    result = read_cell_output(nb, 1)
    assert "hello" in result


def test_read_multiline():
    text = "line1\nline2\nline3\n"
    nb = _make_notebook([_code_cell("...", [_stdout_output(text)])])
    result = read_cell_output(nb, 1)
    assert "line1" in result
    assert "line2" in result
    assert "line3" in result


def test_max_lines_truncates():
    text = "\n".join(f"line{i}" for i in range(20)) + "\n"
    nb = _make_notebook([_code_cell("...", [_stdout_output(text)])])
    result = read_cell_output(nb, 1, max_lines=5)
    lines = [l for l in result.splitlines() if l.startswith("line")]
    assert len(lines) == 5


def test_max_lines_zero_means_all():
    text = "\n".join(f"line{i}" for i in range(100)) + "\n"
    nb = _make_notebook([_code_cell("...", [_stdout_output(text)])])
    result = read_cell_output(nb, 1, max_lines=0)
    lines = [l for l in result.splitlines() if l.startswith("line")]
    assert len(lines) == 100


def test_second_cell():
    cells = [
        _code_cell("first", [_stdout_output("first output\n")]),
        _code_cell("second", [_stdout_output("second output\n")]),
    ]
    nb = _make_notebook(cells)
    assert "second output" in read_cell_output(nb, 2)


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------

def test_no_stdout_returns_message():
    # Cell with no outputs at all
    nb = _make_notebook([_code_cell("x = 1", [])])
    result = read_cell_output(nb, 1)
    assert "(no output)" in result or result.strip() == ""


def test_cell_out_of_range():
    nb = _make_notebook([_code_cell("x=1", [])])
    with pytest.raises((IndexError, ValueError)):
        read_cell_output(nb, 99)


def test_accepts_string_path():
    nb = _make_notebook([_code_cell("...", [_stdout_output("ok\n")])])
    result = read_cell_output(str(nb), 1)
    assert "ok" in result


# ---------------------------------------------------------------------------
# Issue D: stderr and error traceback support
# ---------------------------------------------------------------------------

def test_stderr_shown_with_label():
    nb = _make_notebook([_code_cell("...", [_stderr_output("warning msg\n")])])
    result = read_cell_output(nb, 1)
    assert "[stderr]" in result
    assert "warning msg" in result


def test_error_basic():
    nb = _make_notebook([_code_cell("...", [
        _error_output("ValueError", "bad value", ["tb line 1", "tb line 2"])
    ])])
    result = read_cell_output(nb, 1)
    assert "ValueError" in result
    assert "bad value" in result
    # Without full=True, traceback is NOT shown
    assert "tb line 1" not in result


def test_error_full_traceback():
    nb = _make_notebook([_code_cell("...", [
        _error_output("TypeError", "oops", ["frame 1", "frame 2", "frame 3"])
    ])])
    result = read_cell_output(nb, 1, full=True)
    assert "TypeError" in result
    assert "frame 1" in result
    assert "frame 3" in result


def test_mixed_stdout_stderr():
    nb = _make_notebook([_code_cell("...", [
        _stdout_output("out1\n"),
        _stderr_output("err1\n"),
        _stdout_output("out2\n"),
    ])])
    result = read_cell_output(nb, 1)
    assert "out1" in result
    assert "err1" in result
    assert "out2" in result


# ---------------------------------------------------------------------------
# Issue E: cell-ID lookup and list_cells
# ---------------------------------------------------------------------------

def test_list_cells():
    cells = [
        _markdown_cell("# Title", cell_id="md-001"),
        _code_cell("print('hi')", [_stdout_output("hi\n")], cell_id="code-001"),
        _code_cell("x = 1", [], cell_id="code-002"),
    ]
    nb = _make_notebook(cells)
    result = list_cells(nb)
    assert "md-001" in result
    assert "code-001" in result
    assert "code-002" in result
    assert "markdown" in result
    assert "code" in result


def test_read_by_id():
    cells = [
        _code_cell("first", [_stdout_output("aaa\n")], cell_id="cell-aaa"),
        _code_cell("second", [_stdout_output("bbb\n")], cell_id="cell-bbb"),
    ]
    nb = _make_notebook(cells)
    result = read_cell_output_by_id(nb, "cell-bbb")
    assert "bbb" in result
    assert "aaa" not in result


def test_read_by_id_with_hash_prefix():
    cells = [
        _code_cell("x", [_stdout_output("found\n")], cell_id="VSC-abc123"),
    ]
    nb = _make_notebook(cells)
    # Should work with or without '#' prefix
    result = read_cell_output_by_id(nb, "#VSC-abc123")
    assert "found" in result


def test_read_by_id_not_found():
    nb = _make_notebook([_code_cell("x", [], cell_id="real-id")])
    with pytest.raises(KeyError):
        read_cell_output_by_id(nb, "nonexistent-id")


# ---------------------------------------------------------------------------
# Issue F: --full flag for all output types
# ---------------------------------------------------------------------------

def test_full_display_data():
    nb = _make_notebook([_code_cell("...", [
        _display_data({
            "text/plain": ["<Figure>"],
            "image/png": ["iVBOR...base64..."],
        })
    ])])
    # Without full: only text/plain
    result = read_cell_output(nb, 1)
    assert "<Figure>" in result
    assert "iVBOR" not in result

    # With full: all mime types
    result_full = read_cell_output(nb, 1, full=True)
    assert "text/plain" in result_full
    assert "image/png" in result_full
    assert "iVBOR" in result_full


def test_full_execute_result():
    nb = _make_notebook([_code_cell("...", [{
        "output_type": "execute_result",
        "data": {"text/plain": ["42"], "text/html": ["<b>42</b>"]},
        "metadata": {},
        "execution_count": 1,
    }])])
    result_full = read_cell_output(nb, 1, full=True)
    assert "text/html" in result_full
    assert "<b>42</b>" in result_full

# ---------------------------------------------------------------------------
# aic-notebook overview, errors, last, grep, image, markdown cells (ai-context-tools#7, #8)
# ---------------------------------------------------------------------------

import base64
import subprocess
import sys

from aic_tools import notebook as nbmod

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode("ascii")


def _mixed_notebook():
    err = {"output_type": "error", "ename": "ValueError", "evalue": "bad value", "traceback": ["tb line"]}
    return _make_notebook([
        _markdown_cell("# Title\nsome text"),
        {**_code_cell("print('a')", [_stdout_output("one\ntwo\nRg = 31.2\nfour\n"), _stderr_output("warn\n")]), "execution_count": 3},
        _markdown_cell("## Next"),
        _code_cell("plot()", [_display_data({"text/plain": ["<Figure>"], "image/png": [PNG]})]),
        _code_cell("boom()", [err]),
        _code_cell("quiet = 1", []),
    ])


def test_overview_lists_every_cell_with_a_description_of_its_outputs():
    text = nbmod.summarize(_mixed_notebook())
    rows = text.splitlines()
    assert rows[1].split()[:2] == ["1", "md"] and "# Title" in rows[1]
    assert "stdout 4 lines, stderr 1 lines" in rows[2] and rows[2].split()[2] == "3"
    assert "1 image" in rows[4] and "ERROR ValueError" in rows[5] and "(no output)" in rows[6]
    assert rows[-1] == "6 cells, 4 code; cells with errors: 5"
    assert "| four" in nbmod.summarize(_mixed_notebook(), tail=1) and "| Rg = 31.2" not in nbmod.summarize(_mixed_notebook(), tail=1)


def test_find_errors_and_the_exit_status(capsys):
    nb = _mixed_notebook()
    assert nbmod.find_errors(nb) == [(5, "ValueError", "bad value")]
    assert nbmod.main([str(nb), "--errors"]) == 1
    assert "Cell 5: ValueError: bad value" in capsys.readouterr().out
    clean = _make_notebook([_code_cell("x", [_stdout_output("fine\n")])])
    assert nbmod.main([str(clean), "--errors"]) == 0 and "no error outputs" in capsys.readouterr().out


def test_no_cell_number_prints_the_overview_not_the_help(capsys):
    assert nbmod.main([str(_mixed_notebook())]) == 0
    out = capsys.readouterr().out
    assert out.startswith("  #  type") and "cells with errors" in out


def test_last_reads_the_last_code_cell_with_output():
    assert "ValueError" in nbmod.read_last_output(_mixed_notebook())          # cell 6 has no output, cell 5 is the last with one
    assert nbmod.read_last_output(_make_notebook([_markdown_cell("x")])) == "(no code cell has output)"


def test_grep_searches_the_whole_output_before_max_lines():
    nb = _mixed_notebook()
    text = read_cell_output(nb, 2, max_lines=1, grep=r"^Rg")
    assert "Rg = 31.2" in text and "two" not in text
    assert "no line matches" in read_cell_output(nb, 2, grep="zzz")
    with pytest.raises(ValueError, match="invalid --grep"):
        read_cell_output(nb, 2, grep="(")


def test_a_markdown_cell_shows_its_first_lines_and_a_bad_number_names_the_range():
    text = read_cell_output(_mixed_notebook(), 1)
    assert "markdown cell" in text and "# Title" in text and "some text" in text
    with pytest.raises(ValueError, match=r"numbered 1-6.*markdown cells count"):
        read_cell_output(_mixed_notebook(), 0)


def test_extract_images_writes_the_decoded_file(tmp_path):
    nb = _mixed_notebook()
    out = tmp_path / "fig.png"
    assert nbmod.extract_images(nb, 4, out) == [out] and out.read_bytes().startswith(b"\x89PNG")
    default = nbmod.extract_images(nb, 4)[0]
    assert default.name.endswith("_cell4_1.png") and default.read_bytes() == out.read_bytes()
    with pytest.raises(ValueError, match="no image"):
        nbmod.extract_images(nb, 2)


def test_cli_runs_as_a_module_with_last_and_grep(tmp_path):
    nb = _mixed_notebook()
    run = lambda *a: subprocess.run([sys.executable, "-X", "utf8", "-m", "aic_tools.notebook", str(nb), *a], capture_output=True, text=True, encoding="utf-8")
    r = run("2", "--grep", "Rg")
    assert r.returncode == 0 and "Rg = 31.2" in r.stdout
    assert run("last").returncode == 0 and run("99").returncode == 1 and run("x").returncode == 2

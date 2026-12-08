"""tests for aic_tools.textedit (moved from molass-researcher/shared/test_shared.py, ai-context-tools#9)"""

import json
import subprocess
import sys

import pytest

from aic_tools import textedit


def _write(tmp_path, data, name="t.md"):
    p = tmp_path / name
    p.write_bytes(data)
    return str(p)


def test_replace_once_keeps_utf8_and_crlf_and_counts_lines(tmp_path):
    p = _write(tmp_path, "Rg \u00c5\r\nline 2 \u03a6\r\nline 3\r\n".encode("utf-8"))
    assert textedit.replace_once(p, "line 2 \u03a6", "line 2 \u00d7 two\nextra") == 2
    assert open(p, "rb").read() == "Rg \u00c5\r\nline 2 \u00d7 two\r\nextra\r\nline 3\r\n".encode("utf-8")


def test_replace_once_refuses_missing_or_repeated_text_and_leaves_the_file(tmp_path):
    raw = b"a b\na b\nc\n"
    p = _write(tmp_path, raw)
    with pytest.raises(ValueError, match="0 times"):
        textedit.replace_once(p, "zzz", "y")
    with pytest.raises(ValueError, match="2 times"):
        textedit.replace_once(p, "a b", "y")
    assert open(p, "rb").read() == raw


def test_replace_many_is_all_or_nothing(tmp_path):
    raw = b"one\ntwo\nthree\n"
    p = _write(tmp_path, raw)
    with pytest.raises(ValueError):
        textedit.replace_many(p, [("one", "1"), ("missing", "x")])
    assert open(p, "rb").read() == raw
    assert textedit.replace_many(p, [("one", "1"), ("three", "3")]) == 2
    assert open(p, "rb").read() == b"1\ntwo\n3\n"


def test_a_single_bare_pair_is_rejected_not_unrolled(tmp_path):
    p = _write(tmp_path, b"Interparticle correction\n")
    with pytest.raises(TypeError):
        textedit.replace_many(p, ("Interparticle", "Inter"))
    with pytest.raises(TypeError):
        textedit.replace_many(p, "ab")
    assert open(p, "rb").read() == b"Interparticle correction\n"


def test_a_stray_lf_in_a_crlf_file_is_normalised(tmp_path):
    p = _write(tmp_path, b"a\r\nb\nc\r\nd\r\n")
    textedit.replace_once(p, "d", "e")
    assert open(p, "rb").read() == b"a\r\nb\r\nc\r\ne\r\n"


def test_a_bom_or_invalid_utf8_is_refused(tmp_path):
    with pytest.raises(ValueError, match="BOM"):
        textedit.replace_once(_write(tmp_path, b"\xef\xbb\xbfabc\n", "b.md"), "abc", "x")
    with pytest.raises(ValueError, match="UTF-8"):
        textedit.replace_once(_write(tmp_path, b"\x83abc\n", "c.md"), "abc", "x")


# ---- command line: a JSON file of edits ----

def _edits(tmp_path, entries):
    p = tmp_path / "edits.json"
    p.write_text(json.dumps(entries, ensure_ascii=False), encoding="utf-8")
    return str(p)


def test_edits_json_applies_to_several_files_keeps_endings_and_reports_removed_lines(tmp_path, capsys):
    (tmp_path / "a.md").write_bytes("one \u00c5\r\ntwo\r\nthree\r\n".encode("utf-8"))
    (tmp_path / "b.tex").write_bytes(b"x y z\nplain\n")
    (tmp_path / "old.txt").write_text("plain\n", encoding="utf-8")
    (tmp_path / "new.txt").write_text("PLAIN\nextra \u03a6\n", encoding="utf-8")
    edits = _edits(tmp_path, [{"file": "a.md", "old": "two", "new": "2 \u00d7 two"},
                              {"file": "b.tex", "pairs": [["x", "X"], ["z", "Z"]]},
                              {"file": "b.tex", "old_file": "old.txt", "new_file": "new.txt"}])
    assert textedit.main([edits, "--base", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert (tmp_path / "a.md").read_bytes() == "one \u00c5\r\n2 \u00d7 two\r\nthree\r\n".encode("utf-8")           # CRLF and non-ASCII kept
    assert (tmp_path / "b.tex").read_bytes() == "X y Z\nPLAIN\nextra \u03a6\n".encode("utf-8")
    assert "a.md: 1 line(s) changed, 1 removed" in out and "  - two" in out and "b.tex: 3 line(s) changed" in out


def test_edits_json_is_all_or_nothing_across_files(tmp_path, capsys):
    (tmp_path / "a.md").write_text("alpha\n", encoding="utf-8")
    (tmp_path / "b.md").write_text("beta beta\n", encoding="utf-8")
    edits = _edits(tmp_path, [{"file": "a.md", "old": "alpha", "new": "ALPHA"}, {"file": "b.md", "old": "beta", "new": "B"}])     # beta occurs twice
    assert textedit.main([edits, "--base", str(tmp_path)]) == 2
    assert "occurs 2 times" in capsys.readouterr().out
    assert (tmp_path / "a.md").read_text(encoding="utf-8") == "alpha\n"                    # the good edit was not applied either
    missing = _edits(tmp_path, [{"file": "a.md", "old": "alpha", "new": "A"}, {"file": "nope.md", "old": "x", "new": "y"}])
    assert textedit.main([missing, "--base", str(tmp_path)]) == 2 and (tmp_path / "a.md").read_text(encoding="utf-8") == "alpha\n"


def test_edits_json_dry_run_writes_nothing(tmp_path, capsys):
    (tmp_path / "a.md").write_text("keep me\nand me\n", encoding="utf-8")
    edits = _edits(tmp_path, [{"file": "a.md", "old": "keep me", "new": "changed"}])
    assert textedit.main([edits, "--base", str(tmp_path), "--dry-run"]) == 0
    assert (tmp_path / "a.md").read_text(encoding="utf-8") == "keep me\nand me\n"
    out = capsys.readouterr().out
    assert "would change" in out and "  - keep me" in out and "dry run: nothing written" in out


def test_edits_json_refuses_damaged_text_and_malformed_entries(tmp_path, capsys):
    (tmp_path / "a.md").write_text("Rg \u00c5 value\n", encoding="utf-8")
    for entries, match in (
            ([{"file": "a.md", "old": "Rg \u00c5", "new": "Rg ?"}], "gained '?'"),                           # what a cp932 pipe does
            ([{"file": "a.md", "old": "value", "new": "\recommend"}], "control character"),                  # `r eaten by PowerShell
            ([{"file": "a.md", "old": "value", "new": "bad \ufffd"}], "control character"),
            ([{"file": "a.md", "old": "value"}], "needs 'old' and 'new'"),
            ([{"file": "a.md", "pairs": ["value", "x"]}], "pairs"),
            ([{"file": "a.md", "old": "value", "new": "x", "extra": 1}], "unknown key"),
            ([{"file": "a.md", "old_file": "o.txt", "new": "x"}], "old_file and new_file together"),
            ([], "non-empty list")):
        assert textedit.main([_edits(tmp_path, entries), "--base", str(tmp_path)]) == 2
        assert match in capsys.readouterr().out
    assert (tmp_path / "a.md").read_text(encoding="utf-8") == "Rg \u00c5 value\n"
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    assert textedit.main([str(broken)]) == 2 and "not valid JSON" in capsys.readouterr().out


def test_edits_json_runs_as_a_script_and_accepts_a_bom_in_the_json(tmp_path):
    (tmp_path / "a.md").write_text("old text \u00c5\n", encoding="utf-8")
    p = tmp_path / "edits.json"
    p.write_bytes(b"\xef\xbb\xbf" + json.dumps([{"file": "a.md", "old": "old text", "new": "new text"}]).encode("utf-8"))       # a PowerShell 5.1 file
    result = subprocess.run([sys.executable, "-X", "utf8", textedit.__file__, str(p), "--base", str(tmp_path)], capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0 and (tmp_path / "a.md").read_text(encoding="utf-8") == "new text \u00c5\n", result.stdout + result.stderr

"""
aic_tools.textedit -- safe text replacement for repository files (ai-context-tools#9; first written as molass-researcher/shared/textedit.py, molass-researcher#9, #21).

Why: an ad-hoc PowerShell helper (``Rep file @(@("old","new"))``) once replaced every ``l`` and ``c`` of a README, because
Windows PowerShell 5.1 unrolls a single pair into two strings; and an edit left one lone LF in a CRLF file, so git reported
the whole file (635 lines) as changed. Use these functions instead of writing replacement code:

    from aic_tools.textedit import replace_once, replace_many
    replace_once(path, "old text", "new text")                        # raises unless "old text" occurs exactly once
    replace_many(path, [("old a", "new a"), ("old b", "new b")])      # all or nothing; each old occurs exactly once

Both work on bytes: UTF-8 in and out, no BOM added (a file that has one is refused, so the BOM stays visible: strip it
deliberately), the file's dominant line ending is kept and a stray lone LF in a CRLF file is normalised. ``old`` and ``new``
are written with ``\\n``. They return the number of changed lines and print a one-line summary.
Standard library only.

Command line (molass-researcher#21): edits that are written in a JSON file (made with the editor's create tool, so no PowerShell pipe, no cp932 and no ``sys.path`` line):

    py -X utf8 -m aic_tools.textedit edits.json [--dry-run] [--base DIR]        (or the script aic-textedit)

    [{"file": "a.md", "old": "text", "new": "other text"},
     {"file": "b.tex", "pairs": [["x", "y"], ["z", "w"]]},
     {"file": "c.md", "old_file": "old_block.txt", "new_file": "new_block.txt"}]

Every ``old`` must occur exactly once in its file (as it stands before any replacement); **nothing is written unless every edit of every file can be applied**. Paths are
relative to the current folder, or to ``--base``. A new text with a control character (a PowerShell backtick escape such as ``r or ``b), U+FFFD, or a '?' where the
old text had a non-ASCII character is refused. For each file the changed lines and the **removed lines** are printed (as a diff review before a commit); ``--dry-run``
prints them without writing. Exit status: 0 done, 2 refused or error.
"""
import difflib
import json
import os
import re
import sys
import tempfile

BOM = b"\xef\xbb\xbf"


def _read(path):
    with open(path, "rb") as f:
        raw = f.read()
    if raw.startswith(BOM):
        raise ValueError(f"{path}: starts with a UTF-8 BOM; strip it first (for example with Python: ``Path.write_text(Path.read_text(encoding='utf-8-sig'), encoding='utf-8')``)")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as e:
        raise ValueError(f"{path}: not valid UTF-8 ({e})") from None
    crlf = text.count("\r\n")
    lf_only = text.count("\n") - crlf
    return text.replace("\r\n", "\n"), ("\r\n" if crlf > lf_only else "\n"), crlf > 0 and lf_only > 0


def _check_pairs(pairs):
    if isinstance(pairs, (str, bytes)) or (isinstance(pairs, (list, tuple)) and len(pairs) == 2
                                            and all(isinstance(p, str) for p in pairs)):
        raise TypeError("pairs must be a list of (old, new) pairs, e.g. [(old, new)]; a single bare pair is the "
                        "PowerShell unrolling trap")
    checked = []
    for pair in pairs:
        if not (isinstance(pair, (list, tuple)) and len(pair) == 2 and all(isinstance(p, str) for p in pair)):
            raise TypeError(f"each pair must be (old, new) strings, not {pair!r}")
        if pair[0] == "":
            raise ValueError("old must not be empty")
        checked.append((pair[0].replace("\r\n", "\n"), pair[1].replace("\r\n", "\n")))
    return checked


def _changed_lines(before, after):
    a, b = before.split("\n"), after.split("\n")
    return sum(max(i2 - i1, j2 - j1) for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
               if tag != "equal")


def replace_in_text(text, pairs, name="text"):
    """The ``replace_many`` logic on a string (``\\n`` line endings): every ``old`` must occur exactly once in ``text`` as it
    stands before any replacement. Returns the new text; raises ValueError otherwise. For callers that must validate edits
    to several files before writing any of them."""
    pairs = _check_pairs(pairs)
    for old, _ in pairs:
        n = text.count(old)
        if n != 1:
            raise ValueError(f"{name}: {old[:60]!r} occurs {n} times, expected exactly once")
    for old, new in pairs:
        text = text.replace(old, new, 1)
    return text


def rewrite(path, new_text):
    """Write ``new_text`` (``\\n`` line endings) to the file, keeping its dominant line ending, UTF-8 without BOM, via a
    temporary file. Returns the number of changed lines. For callers that built the whole new text themselves."""
    text, eol, mixed = _read(path)
    if new_text != text or mixed:
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)))
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(new_text.replace("\n", eol).encode("utf-8"))
            os.replace(tmp, path)
        except BaseException:
            os.unlink(tmp)
            raise
    changed = _changed_lines(text, new_text)
    print(f"{path}: {changed} line(s) changed, {'CRLF' if eol == chr(13) + chr(10) else 'LF'} kept"
          + (", mixed line endings normalised" if mixed else ""))
    return changed


def removed_lines(before, after):
    """The lines of ``before`` (``\\n`` line endings) that are not in ``after``, in order, as a unified diff would show them."""
    return [line[1:] for line in difflib.unified_diff(before.split("\n"), after.split("\n"), lineterm="", n=0) if line.startswith("-") and not line.startswith("---")]


def guard_question_marks(old, new, what):
    """Refuse a replacement that lost non-ASCII characters of ``old`` and gained '?' (a cp932 pipe does exactly that)."""
    lost = {c for c in old if ord(c) > 127} - set(new)
    if lost and new.count("?") > old.count("?"):
        raise ValueError(f"{what}: the new text lost {''.join(sorted(lost))!r} and gained '?': damaged by a pipe? "
                         f"Write the text with the editor's create tool (a file, not a pipe).")


CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0d\x0e-\x1f\x7f\ufffd]")      # includes a lone CR: ``r of PowerShell


def guard_control_characters(text, what):
    """Refuse a text with a control character or U+FFFD (a double-quoted PowerShell string turns ``r into CR and ``b into a backspace)."""
    m = CONTROL.search(text.replace("\r\n", "\n"))                  # CR LF is a line ending; a lone CR is not
    if m:
        raise ValueError(f"{what}: contains the control character {m.group(0)!r} at position {m.start()} (damaged text? a backtick escape of PowerShell?)")


def replace_many(path, pairs):
    """Apply every (old, new) pair to the file, each ``old`` matching exactly once in the text as it stands before any
    replacement; nothing is written unless all of them do. Returns the number of changed lines."""
    text, _, _ = _read(path)
    return rewrite(path, replace_in_text(text, pairs, path))


def replace_once(path, old, new):
    """Replace ``old`` by ``new``; raises ValueError unless ``old`` occurs exactly once. Returns the number of changed lines."""
    return replace_many(path, [(old, new)])


# ---- command line: a JSON file of edits (molass-researcher#21) ---------------------------------------------------------------

def _read_text_file(path):
    with open(path, "rb") as f:
        raw = f.read()
    return raw.decode("utf-8-sig").replace("\r\n", "\n")


def load_edits(json_path, base=None):
    """``{file path: [(old, new), ...]}`` (insertion order) from a JSON file of edits; raises ValueError for a malformed entry."""
    base = base or os.getcwd()
    resolve = lambda p: p if os.path.isabs(p) else os.path.join(base, p)
    try:
        entries = json.loads(_read_text_file(json_path))
    except json.JSONDecodeError as exc:
        raise ValueError(f"{json_path}: not valid JSON ({exc})") from None
    if not isinstance(entries, list) or not entries:
        raise ValueError(f"{json_path}: expected a non-empty list of edits")
    plan = {}
    for i, e in enumerate(entries, 1):
        where = f"edit {i}"
        if not isinstance(e, dict) or not isinstance(e.get("file"), str):
            raise ValueError(f"{where}: needs a 'file' string")
        unknown = set(e) - {"file", "old", "new", "pairs", "old_file", "new_file"}
        if unknown:
            raise ValueError(f"{where}: unknown key(s) {sorted(unknown)}")
        if "pairs" in e:
            if len(set(e) & {"old", "new", "old_file", "new_file"}):
                raise ValueError(f"{where}: 'pairs' cannot be combined with old/new")
            pairs = [tuple(p) for p in e["pairs"]] if isinstance(e["pairs"], list) else None
            if not pairs or not all(len(p) == 2 and all(isinstance(x, str) for x in p) for p in pairs):
                raise ValueError(f"{where}: 'pairs' must be a non-empty list of [old, new] string pairs")
        elif "old_file" in e or "new_file" in e:
            if not ("old_file" in e and "new_file" in e) or "old" in e or "new" in e:
                raise ValueError(f"{where}: use old_file and new_file together (and not old / new)")
            pairs = [(_read_text_file(resolve(e["old_file"])).rstrip("\n"), _read_text_file(resolve(e["new_file"])).rstrip("\n"))]
        elif isinstance(e.get("old"), str) and isinstance(e.get("new"), str):
            pairs = [(e["old"], e["new"])]
        else:
            raise ValueError(f"{where}: needs 'old' and 'new' strings, 'pairs', or 'old_file' and 'new_file'")
        for old, new in pairs:
            guard_question_marks(old, new, f"{where} ({e['file']})")
            guard_control_characters(new, f"{where} ({e['file']}) new text")
        plan.setdefault(resolve(e["file"]), []).extend(pairs)
    return plan


def apply_edits(json_path, dry_run=False, base=None, out=print):
    """Apply a JSON file of edits to its files, all or nothing. Returns ``{path: (changed lines, removed lines)}``."""
    plan = load_edits(json_path, base)
    results = {}
    new_texts = {}
    for path, pairs in plan.items():                              # phase 1: every edit of every file must apply before anything is written
        text, _eol, _mixed = _read(path)
        new_texts[path] = replace_in_text(text, pairs, path)
        results[path] = (_changed_lines(text, new_texts[path]), removed_lines(text, new_texts[path]))
    for path, (changed, removed) in results.items():
        out(f"{path}: {changed} line(s) {'would change' if dry_run else 'changed'}, {len(removed)} removed")
        for line in removed[:20]:
            out(f"  - {line[:110]}")
        if len(removed) > 20:
            out(f"  ... {len(removed) - 20} more removed line(s)")
    if not dry_run:
        for path, new_text in new_texts.items():                  # phase 2
            rewrite(path, new_text)
    else:
        out("dry run: nothing written")
    return results


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Apply a JSON file of exactly-one-match edits to files, all or nothing.")
    ap.add_argument("edits", help="the JSON file of edits (UTF-8)")
    ap.add_argument("--dry-run", action="store_true", help="show the changed and removed lines, write nothing")
    ap.add_argument("--base", help="folder that the paths of the edits refer to (default: the current folder)")
    args = ap.parse_args(argv)
    try:
        apply_edits(args.edits, dry_run=args.dry_run, base=args.base)
    except (ValueError, TypeError, OSError) as exc:
        print(f"textedit: refused, nothing written: {exc}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

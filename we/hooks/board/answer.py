#!/usr/bin/env python3
"""The one place where an answer to a board question takes effect, and the one writer of its line.

Usage: answer.py <file> <id> <accept|deny|followup|update|withdraw|read|rebuild> <ts> [<session>]

`apply` serves the /board pane (this command line), `board.py answer`, a reply `board.py signals`
reads from a ticket, and the machine's side of weside. Its order, and why:

1. For an Accept on a `merge-go`, one `gh` call reads the change request's head and state, before
   any lock: the call may hang for 30 s, and every writer of the board waits 10 s for its lock.
2. The board's lock.
3. The question is open, and is the one the answer was given to (`key`: a number restarts with an
   empty state directory). An entry that came before is found by its `entry_id` and works once.
4. A change request already merged closes the question as done (`pr_merged`, `detail:
   already_merged`): nothing to arm, nothing to ask again. One with another head than the question's
   takes no yes: the line is `stale_head`, which closes nothing and tells the asker to ask again.
5. Control characters, escape sequences and invisible characters leave the owner's words. Where a
   companion passed them on (`answered_from: companion`), the line also holds its name (`through`).
6. One line, O_APPEND, in one write. It is effect and record at once, so there is no gap between.

The comparison in 4 is seconds old when the line is written, up to the wait for the lock, and the
head may move right after it: it spares a yes that is already void, it does not bind one. What binds
is the head that travels with the go (`head` in the line, named in the delivered text): the asking
session compares it when it arms, and `arm_pr.sh` arms the head it reads then. Never drop the head
from the text because "answer.py checked it".

A head that cannot be read lets a click through as before (the text still names the head to compare)
and holds an answer from weside back (`head_unread`): its caller tries again.

An Accept on a one-way `merge-go` question that carries a skipped Codex finding (`ask
--codex-finding`) also posts one PR comment through `gh` (`post_go`): first line exactly
`<!-- board-go Q<n> head=<the question's 40-hex head> -->`, then the human's
answer quoted (a fixed line instead of words a companion passed on: they were said in a chat), the finding (a `#a-#b` range spelled out, `expand_ranges`) and the asking session's reason. A CI job counts that marker on the
PR's current head as the skip. Each post leaves one `go-comment` line in <stem>-questions.jsonl;
a question with a posted comment is not posted again, and the same Accept once more retries one
that failed.

The command line's exits: 0 written, or a press after an earlier Accept, Deny or Withdraw (a
`duplicate-answer` line in <stem>-questions.jsonl); 3 the line is written but the go comment failed;
4 with a note on stderr, which the pane shows, when the press did not count (settled before, or the
head moved); 1 nothing written. A pane's line carries no `via`, and the command line refuses one.
Read and Refresh (`read`, `rebuild`) answer no question and are only appended.
"""

import json
import os
import re
import subprocess
import sys
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

GH_TIMEOUT_S = 30
HEAD = re.compile(r"[0-9a-f]{40}")
_SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"

PANE = ("accept", "deny", "followup", "update", "withdraw", "read", "rebuild")
# board.py close-merged's answers on a merge-go question whose PR merged or closed; never a press.
PR_DONE = {"pr_merged": "PR merged", "pr_closed": "PR closed"}
# An Accept that found another head than the question's; closes nothing.
STALE_HEAD = "stale_head"
ANSWERS = (*PANE, *PR_DONE, STALE_HEAD)
# The presses that answer a question; Read and Refresh do not.
QUESTION_PRESSES = ("accept", "deny", "followup", "update", "withdraw")


# What a line may carry beside its five fields, in this order; an empty one is left out.
MORE = (
    "via",
    "quote",
    "ask",
    "recommendation",
    "pr",
    "head",
    "head_now",
    "detail",
    "entry_id",
    "answered_at",
    "answered_from",
    "through",
)
_CONTROL = re.compile(
    r"(?:\x1b\]|\x9d)[^\x07\x1b\x9c\n]*(?:\x07|\x1b\\|\x9c)"  # OSC with its payload; one that never
    # ends on its line loses only its start below, so it takes none of the owner's words with it
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"  # CSI
    r"|\x1b[ -/]*[0-~]"  # the other escapes
    r"|[\x00-\x08\x0b-\x1f\x7f-\x9f]"  # every other control but tab and newline
    r"|[\u00ad\u034f\u061c\u17b4\u17b5\u180e\u200b\u200e\u200f\u202a-\u202e\u2060-\u206f\ufe00-\ufe0d\ufeff\ufff9-\ufffb]"
    # direction marks, invisible ones
    r"|[\u115f\u1160\u2800\u3164\uffa0]"  # letters and a sign by category that show nothing
    r"|[\U000e0000-\U000e007f\U000e0100-\U000e01ef]"  # invisible tags (three flags turn black) and
    # variation selectors; the joiners, U+FE0E and U+FE0F of an emoji stay
)


def clean(text):
    """The owner's words without control characters and escape sequences; line breaks and tabs stay."""
    return _CONTROL.sub("", re.sub(r"\r\n?|[\x85\u2028\u2029]", "\n", text or ""))


def _one_line(text):
    return " ".join(clean(text).split())


NAME_CHARS = 60


def companion_name(value):
    """A companion's name as it may stand in a line: one line, letters, digits, space, `-`, `.` and
    apostrophes, at most `NAME_CHARS`; else "". It is foreign text inside sentences of ours and in a
    PR comment, so nothing that closes a bracket, ends a field, mentions or refers survives. One
    without a letter or digit to see is none."""
    if not isinstance(value, str):
        return ""
    kept = (
        c if c in " -.'\u2019" or unicodedata.category(c)[0] in "LMN" else " "
        for c in clean(value)
    )
    name = " ".join("".join(kept).split())[:NAME_CHARS].rstrip()
    return name if any(unicodedata.category(c)[0] in "LN" for c in name) else ""


def _comment_name(value):
    """The name for the go comment, as code and without a number: a repo's CI reads skipped findings
    anywhere in that comment, `#` or not, and GitHub links what it reads outside code."""
    kept = "".join(c for c in companion_name(value) if unicodedata.category(c)[0] != "N")
    name = companion_name(kept)
    return f"`{name}`" if any(c.isalpha() for c in name) else ""


def _free_time(answers, qid, ts):
    """`ts` (default now), a millisecond later for each line on the question that has it already: the
    ledger knows a delivery by id, `ts` and role, and would take the second line for delivered."""
    ts = ts or _iso_ms(datetime.now(timezone.utc))
    taken = {a.get("ts") for a in answers if a.get("id") == qid}
    while ts in taken:
        try:
            at = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        except ValueError:
            at = datetime.now(timezone.utc)
        ts = _iso_ms(at + timedelta(milliseconds=1))
    return ts


def _iso_ms(at):
    return at.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def append(path, qid, answer, ts, session, **more):
    if answer not in ANSWERS:
        raise ValueError(f"answer must be one of {', '.join(ANSWERS)}")
    unknown = set(more) - set(MORE)
    if unknown:
        raise ValueError(f"unknown field(s): {', '.join(sorted(unknown))}")
    record = {"id": qid, "answer": answer, "ts": ts, "session": session or None}
    record.update({field: more[field] for field in MORE if more.get(field)})
    line = json.dumps(record, ensure_ascii=False) + "\n"
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, line.encode("utf-8"))
    finally:
        os.close(fd)
    return record


def _stem_path(answers_path, suffix):
    """The file beside the answers file: <stem>-answers.jsonl → <stem><suffix>."""
    folder, name = os.path.split(answers_path)
    stem = name[: -len("-answers.jsonl")] if name.endswith("-answers.jsonl") else None
    return os.path.join(folder, stem + suffix) if stem else None


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _log_lines(path):
    try:
        with open(path, encoding="utf-8") as fh:
            rows = [json.loads(line) for line in fh if line.strip()]
    except (OSError, ValueError):
        return []
    return [r for r in rows if isinstance(r, dict)]


def _gh_reason(done):
    why = (done.stderr or "").strip().splitlines()
    return why[-1] if why else f"gh exit {done.returncode}"


def _view(pr, run):
    """(state, head) of a change request, None when it cannot be read now."""
    try:
        done = run(
            ["gh", "pr", "view", pr, "--json", "state,headRefOid"],
            capture_output=True,
            text=True,
            timeout=GH_TIMEOUT_S,
            check=False,
        )
        if done.returncode != 0:
            return None
        got = json.loads(done.stdout)
        state, head = got["state"], got["headRefOid"]
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
        return None
    return (state, head) if isinstance(head, str) and HEAD.fullmatch(head) else None


def _merge_pr(item, answer):
    """The change request an answer lets go: an Accept on a `merge-go`, else None."""
    if answer != "accept" or not item or item.get("cause") != "merge-go":
        return None
    return str(item.get("pr_url") or "") or None


def _question_key(qid, lines, item):
    """The key weside knows the question by; `crew_document.py` owns it, loaded only for an answer
    that names one."""
    folder = str(_SCRIPTS / "command_center")
    if folder not in sys.path:
        sys.path.insert(0, folder)
    import crew_document  # noqa: PLC0415

    asked = next((x for x in lines if x.get("outcome") == "posted"), {})
    return crew_document.question_key(qid, asked, {**asked, **(item or {})})


def _standing(state, qid, key):
    """(None, item) for an open question or news item, else (the outcome that refuses, None)."""
    status, item, lines, _answers = state.status(qid)
    on_board = item is not None or qid in state.ids()
    known = status is not None or on_board
    if not known or (key and _question_key(qid, lines, item) != key):
        return {"outcome": "unknown"}, None
    closer = state.closing_answer(qid)
    gone = any(x.get("outcome") in ("withdrawn", "superseded") for x in lines)
    if closer is None and on_board and not gone:
        return None, item
    return {"outcome": "closed", "status": status, "closer": closer, "on_board": on_board}, None


def _taken(line):
    """What a line that is written already did."""
    kind = line.get("answer")
    if kind == STALE_HEAD:
        return STALE_HEAD
    return "already_merged" if line.get("detail") == "already_merged" else "applied"


def apply(
    state,
    qid,
    answer,
    session,
    ts=None,
    via=None,
    quote=None,
    key=None,
    entry_id=None,
    answered_at=None,
    run=None,
    now=None,
    answered_from=None,
    through=None,
):
    """One answer of the owner on the board of `state` (`board.py` `StateDir`), in the order of the
    module docstring. Returns `outcome`, with the `line` it wrote and `go` (`post_go`) where it did:

    `applied` · `already_merged` · `stale_head` · `closed` (something else came first: its `status`
    and `closer`) · `unknown` (no such question here) · `head_unread` (only `via: weside`; nothing
    written). A repeated `entry_id` gives its first outcome again and retries a failed go comment.
    `ts` is the press of a click; without it the time of writing, which the deliverer needs for an
    answer that is a day old (`answered_at`), since it skips lines older than its own start."""
    run = run or subprocess.run
    quote, entry_id, answered_at = clean(quote), _one_line(entry_id), _one_line(answered_at)
    pr = seen = None
    refused, item = _standing(state, qid, None)
    if refused is None:
        pr = _merge_pr(item, answer)
        seen = _view(pr, run) if pr else None
    with state.locked():
        written = state.answers()
        line = entry_id and next((a for a in written if a.get("entry_id") == entry_id), None)
        if not line:
            refused, item = _standing(state, qid, key)
            if refused is not None:
                closer = refused.get("closer")
                again = closer is not None and closer.get("answer") == answer == "accept"
                if closer is not None and (refused["on_board"] or not again):
                    _log_duplicate(state, qid, answer, session, closer, entry_id, now)
            else:
                about = _merge_pr(item, answer)
                if about and about != pr:
                    seen = None  # another question took the number meanwhile: its head is not read
                if about and seen is None and via == "weside":
                    return {"outcome": "head_unread"}
                more = {"quote": quote, "via": via, "entry_id": entry_id}
                more["answered_at"] = answered_at
                more["answered_from"] = answered_from
                name = companion_name(through) if answered_from == "companion" else ""
                more["through"] = name
                kind = answer
                if about:
                    more["pr"], asked = about, item.get("head")
                    more["head"] = asked
                    if seen and seen[0] == "MERGED":
                        kind = "pr_merged"
                        more["detail"] = "already_merged"
                    elif seen and asked and seen[1] != asked:
                        kind = STALE_HEAD
                        more["head_now"] = seen[1]
                line = state.append_answer(
                    qid, kind, session, ts=_free_time(written, qid, ts), **more
                )
    if line:
        go = post_go(str(state.answers_path), line, run=run, now=now)
        return {"outcome": _taken(line), "line": line, "go": go}
    closer = refused.get("closer")
    if answer == "accept" and closer and closer.get("answer") == "accept" and not entry_id:
        again = {**closer, "quote": quote or closer.get("quote")}
        refused["go"] = post_go(str(state.answers_path), again, run=run, now=now)
    return refused


def _log_duplicate(state, qid, answer, session, closer, entry_id, now):
    if entry_id and any(x.get("entry_id") == entry_id for x in state.questions()):
        return
    line = {
        "id": qid,
        "ts": (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "outcome": "duplicate-answer",
        "answer": answer,
        "session": session,
        "closed_by": closer.get("answer"),
    }
    state.append_question({**line, "entry_id": entry_id} if entry_id else line)


_FINDING_RANGE = re.compile(r"#(\d+)\s*[-\u2013\u2014]\s*#?(\d+)")
_RANGE_CAP = 50


def expand_ranges(text):
    """`#1-#3`, `#1\u2013#3`, `#1-3` as `#1, #2, #3`: the CI controller reads each `#n` alone, a
    range counts there as its first number. A reversed or over-long range stays as written."""

    def spell(m):
        a, b = int(m.group(1)), int(m.group(2))
        if a > b or b - a >= _RANGE_CAP:
            return m.group(0)
        return ", ".join(f"#{n}" for n in range(a, b + 1))

    return _FINDING_RANGE.sub(spell, text)


def go_body(item, record):
    """The comment that carries the human's yes on a one-way PR as the skip of its Codex finding."""
    qid = item["id"]
    carried = record.get("answered_from") == "companion"
    said = "" if carried else (record.get("quote") or "").strip()
    said = said or "Go (Accept on the board)"
    through = _comment_name(record.get("through"))
    where = {
        "chat": f"in the chat of {record.get('session')}",
        "ticket": f"on {record.get('session')}",
        "weside": f"in weside, through {through}" if through else "in weside",
    }.get(record.get("via"), f"on the board pane in {record.get('session') or 'a session'}")
    when = record.get("answered_at") or record.get("ts")
    quoted = "\n".join(f"> {line}" for line in said.splitlines())
    return (
        f"<!-- board-go {qid} head={item['head']} -->\n"
        f"{quoted}\n"
        f"— the human's answer to {qid}, {when}, {where}\n\n"
        f"Codex finding skipped on this yes: {expand_ranges(item['codex_finding'])}\n"
        f"Reason of the asking session: {expand_ranges(item['codex_reason'])}\n"
    )


def post_go(answers_path, record, run=None, now=None):
    """None when the answer carries no go to post; else (True, comment url or note) or
    (False, the reason the post failed). One `go-comment` line in <stem>-questions.jsonl."""
    if record.get("answer") != "accept":
        return None
    board_path = _stem_path(answers_path, ".json")
    log_path = _stem_path(answers_path, "-questions.jsonl")
    board = _read_json(board_path) if board_path else None
    # The queue item, else its `posted` line: a question pruned after its answer keeps its fields there.
    item = next(
        (
            q
            for q in ((board or {}).get("owner_queue") or [])
            if isinstance(q, dict) and q.get("id") == record.get("id")
        ),
        None,
    ) or next(
        (
            r
            for r in _log_lines(log_path)
            if r.get("id") == record.get("id") and r.get("outcome") == "posted"
        ),
        None,
    )
    if not item or item.get("cause") != "merge-go" or not item.get("codex_finding"):
        return None
    if any(
        r.get("id") == item["id"] and r.get("outcome") == "go-comment" and r.get("ok")
        for r in _log_lines(log_path)
    ):
        return None
    pr, head = str(item.get("pr_url") or ""), str(item.get("head") or "")
    if not pr or not HEAD.fullmatch(head):
        ok, text = False, f"{item['id']} has no PR or no 40-hex head sha to bind the go to"
    else:
        try:
            done = (run or subprocess.run)(
                ["gh", "pr", "comment", pr, "--body-file", "-"],
                input=go_body(item, record),
                capture_output=True,
                text=True,
                timeout=GH_TIMEOUT_S,
                check=False,
            )
            out = (done.stdout or "").strip()
            ok = done.returncode == 0
            text = out or "posted" if ok else _gh_reason(done)
        except FileNotFoundError:
            ok, text = False, "gh not found"
        except subprocess.TimeoutExpired:
            ok, text = False, f"gh ran past {GH_TIMEOUT_S} s"
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    line = {
        "id": item["id"],
        "ts": stamp,
        "outcome": "go-comment",
        "ok": ok,
        "pr": pr,
        "head": head,
    }
    line["url" if ok else "error"] = text
    if log_path:
        fd = os.open(log_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            os.write(fd, (json.dumps(line, ensure_ascii=False) + "\n").encode("utf-8"))
        finally:
            os.close(fd)
    return ok, text


def go_failure(record, result):
    """The stderr line of a failed go comment, or None."""
    if result is None or result[0]:
        return None
    return (
        f"{record['id']}: the answer is saved, but the go comment on the PR failed: {result[1]}; "
        "the CI job does not see this yes until it is posted; `board.py answer "
        f"{record['id']} accept --session <name> --via chat` posts it again"
    )


def _boardlib():
    """board.py: the board's lock, its logs and the one definition of an open question. Loaded for a
    press on a question only."""
    if str(_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(_SCRIPTS))
    import board  # noqa: PLC0415

    return board


def _note(qid, got):
    """Why a press did not count, for the pane; None for one that did, or that repeats an answer."""
    if got["outcome"] == STALE_HEAD:
        return f"{qid}: your yes doesn't count, the PR has changed since. You'll be asked again."
    settled = got["line"] if got["outcome"] == "already_merged" else got.get("closer")
    if settled:
        done = PR_DONE.get(settled["answer"])
        return f"{qid} is already settled: {done}" if done else None
    if got["outcome"] == "closed":
        return f"{qid} is already settled: {got['status']}"
    return None


def _press(path, qid, answer, ts, session):
    board_path = _stem_path(path, ".json")
    if board_path is None:
        print(f"answer.py: {path} is no <board>-answers.jsonl", file=sys.stderr)
        return 1
    boardlib = _boardlib()
    try:
        got = apply(boardlib.StateDir(board_path), qid, answer, session, ts=ts)
    except (boardlib.BoardError, OSError, ValueError) as err:
        print(f"answer.py: {err}", file=sys.stderr)
        return 1
    if got["outcome"] == "unknown":
        print(f"answer.py: {qid} is not on {board_path}", file=sys.stderr)
        return 1
    note = _note(qid, got)
    if note:
        print(note, file=sys.stderr)
        return 4
    failed = go_failure({"id": qid}, got.get("go"))
    if failed:
        print(f"answer.py: {failed}", file=sys.stderr)
        return 3
    return 0


def main(argv):
    if any(arg.startswith("--") for arg in argv[1:]):
        print(
            "answer.py: a pane's line has no options; a chat answer goes through board.py answer",
            file=sys.stderr,
        )
        return 2
    if len(argv) not in (5, 6):
        print(__doc__.strip().splitlines()[2], file=sys.stderr)
        return 2
    if argv[3] not in PANE:
        print(f"answer.py: answer must be one of {', '.join(PANE)}", file=sys.stderr)
        return 2
    session = argv[5] if len(argv) == 6 else None
    if argv[3] in QUESTION_PRESSES:
        return _press(*argv[1:5], session)
    append(*argv[1:5], session)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

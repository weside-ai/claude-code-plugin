#!/usr/bin/env python3
"""Which weside circle a directory belongs to: the one place that decides it.

Usage:
  crew_circle.py of [DIR]     the circle's number of DIR (default the cwd), exit 1 when it has none
  crew_circle.py ask [DIR]    for `/we:setup`: one JSON object `{ask, why, current, circles}`; `ask`
                              is true only where a choice leads somewhere (below)
  crew_circle.py install [DIR] [--picked]
                              for `/we:setup`: registers the crew with the `weside` CLI's background
                              service; one JSON object (`install`)

A crew's sessions, questions and state texts leave the machine for the circle this module names and
for no other (`command_center/crew_document.py`), so a wrong answer here shows one circle's work in
another. Every doubt therefore ends in "no circle", which sends nothing.

The rule. A folder has the circle of its crew (`crew_lookup.py` tells which), and the crew's one main
repo names it: `weside.circle_id` in its `.weside/config.json`, a bare number. The same key in any
other repo is not read. It opens nothing: only the circle's creator may write to its board. Asked is
the repo's **main checkout** (`crew_lookup.checkout_of`), never the worktree a session stands in: a
branch cut before the key was set would lose it. Without a crew, or without the key, there is no
circle. Where it cannot be told, `CircleUnreadableError` is raised: the crew is in doubt (also while
one main repo of the directory cannot be read), or the config that decides cannot be read or holds
no positive number. A caller that keeps a document must not read a half-written file as "this repo left
its circle".

`asker_checkout` is what `board.py` writes beside a question: both outlive their session, so the
place they were written in is kept, not the session. `carries` keeps a board line, which goes over
to the next session of its name, from taking one circle's text into another.

`ask`. A question whose answer nothing would ever fill is not asked: the `weside` CLI has to know the
background service, and its login has to list the person's circles. The first is told by the JSON object
`weside crew service status --json` prints, not by the exit code: an older CLI prints its help and exits
0. No collector has to run, the choice brings it. The default circle is never offered: weside refuses a
board in it.

`install` is the one place that starts anything unattended for a crew, and only `/we:setup` calls it,
never a hook. `picked` says that the person chose a circle in this very run. Without it only a crew that
is registered already is registered again, which carries a changed state directory over; so a circle
that came with the repo, and a service the person removed, start nothing. Nor does it change the
account or the address then: the CLI would take today's of both, so only a choice may (`_same_sender`). What the service does and
how it ends is the CLI's (`weside crew service --help`).

`note_session` and `noted_env` are two ends of one file per session: what it was started as. Where
there is no `/proc` (macOS), no other process can read a session's environment, so it writes that down
itself at its start, only in a repo with a circle and only the role and the companion.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import claude_home  # noqa: E402
import crew as crew_mod  # noqa: E402
import crew_lookup  # noqa: E402
import install_launcher  # noqa: E402
import state_prune  # noqa: E402
from crew_lookup import checkout_of  # noqa: E402

CONFIG = Path(".weside") / "config.json"
FOLDER = "crew"  # below the crew's state directory: every file plugin and CLI share
LOCK = "collector.lock"
SESSIONS = "sessions"  # below `FOLDER`: one note per session
SESSION_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
CLI = "weside"
CLI_SINCE = "1.19.0"  # the first with the service
CLI_TIMEOUT_S = 20
INSTALL_TIMEOUT_S = 180  # it ends the running service first and waits until the new one runs
# the variables the service hands on to the collector; the CLI refuses any other name
KEPT_ENV = (
    "WE_STATE_DIR",
    "CLAUDE_CONFIG_DIR",
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "NO_PROXY",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
)


class CircleUnreadableError(Exception):
    """It cannot be told right now; the message names what could not be read."""


def carries(old: str | None, new: str | None) -> bool:
    """Whether what a session wrote in the folder `old` may go on under its name in `new`: only
    within one circle. An `old` nobody can place carries on only where no circle is named."""
    if old == new:
        return True
    try:
        here = circle_of(new) if new and Path(new).is_dir() else None
        if not old or not Path(old).is_dir():
            return here is None
        return circle_of(old) == here
    except CircleUnreadableError:
        return False


def asker_checkout(rows: list, lines: list, env=None) -> str | None:
    """The main checkout the asking session works in, for `board.py ask`: from the directory
    `claude agents --json` lists for it (`rows`), else its board line's (`lines`); the shell may stand in
    another repo. None when neither names the session: the crew document then waits for a listing
    that does. Without a session (a person's own shell) the shell's directory counts."""
    sid = (os.environ if env is None else env).get("CLAUDE_CODE_SESSION_ID")
    if not sid:
        return str(checkout_of(Path.cwd()))
    places = [r.get("cwd") for r in rows if isinstance(r, dict) and r.get("sessionId") == sid]
    places += [x.get("cwd") for x in lines if isinstance(x, dict) and x.get("session_id") == sid]
    place = next((p for p in places if isinstance(p, str) and p), None)
    return str(checkout_of(place)) if place else None


def crew_of(cwd: str | Path) -> Path | None:
    """The crew file whose circle may have what is done in the folder `cwd`, None without a crew.
    Raises `CircleUnreadableError` where only the role could be told."""
    answer = crew_lookup.lookup(checkout_of(cwd))
    if answer.kind == crew_lookup.UNKNOWN or not answer.sure:
        raise CircleUnreadableError(answer.why)
    return answer.path


def circle_of(cwd: str | Path | None) -> int | None:
    """The circle of the crew the folder `cwd` belongs to, None without one (module docstring § The
    rule)."""
    if not cwd:
        return None
    here = Path(cwd).expanduser()
    if not here.is_absolute() or not here.is_dir():
        return None  # a removed worktree says nothing about its repo any more
    crew_file = crew_of(here)
    return named_in(crew_file.parent.parent) if crew_file else None


def named_in(repo: Path) -> int | None:
    """The circle the main checkout of `repo` names in its config, None without the key."""
    home = checkout_of(repo)
    if crew_lookup.repo_of(home)[1]:
        raise CircleUnreadableError(f"{home}: a worktree without a main checkout")
    return _number_in(home / CONFIG)


def _number_in(path: Path) -> int | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise CircleUnreadableError(f"{path}: {type(exc).__name__}") from None
    block = data.get("weside", {}) if isinstance(data, dict) else None
    if isinstance(block, dict) and "circle_id" not in block:
        return None
    number = block.get("circle_id") if isinstance(block, dict) else None
    if isinstance(number, bool) or not isinstance(number, int) or number <= 0:
        raise CircleUnreadableError(f"{path}: weside.circle_id is no circle's number")
    return number


def folder(state_dir: Path) -> Path:
    return Path(state_dir) / FOLDER


def collector_runs(state_dir: Path) -> bool:
    """Whether a collector holds its lock in this state directory."""
    try:
        fd = os.open(str(folder(state_dir) / LOCK), os.O_RDONLY)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except OSError:
        return True
    finally:
        os.close(fd)
    return False


def note_session(cwd: str | Path, session_id: str, env) -> None:
    """Writes what the session was started as, from its environment `env`; nothing without a circle.
    Old notes go here too: a machine where no collector runs has nobody else to drop them."""
    try:
        if not SESSION_ID.fullmatch(session_id) or circle_of(cwd) is None:
            return
        crew_file = crew_of(cwd)
    except CircleUnreadableError:
        return
    notes = folder(crew_mod.state_dir(crew_file, crew_mod.load(crew_file))) / SESSIONS
    # each on its own: `mode` holds for the last folder of a call only
    notes.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    notes.mkdir(exist_ok=True, mode=0o700)
    note = {
        "role": env.get("WE_ROLE_ID") or env.get("WE_ROLE") or None,
        "companion": env.get("WESIDE_COMPANION") or None,
    }
    fd, tmp = tempfile.mkstemp(prefix=f".{session_id}.", dir=str(notes))  # mode 600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(note, fh, ensure_ascii=False)
        os.replace(tmp, notes / f"{session_id}.json")
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    state_prune.prune(notes, "*.json")


def noted_env(notes: Path, session_id: str) -> dict[str, str]:
    """A session's note in the words of its environment, as `start.env_values` gives them."""
    if not SESSION_ID.fullmatch(session_id):
        return {}
    try:
        note = json.loads((notes / f"{session_id}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    note = note if isinstance(note, dict) else {}
    named = {"WE_ROLE": note.get("role"), "WESIDE_COMPANION": note.get("companion")}
    return {k: v for k, v in named.items() if isinstance(v, str) and v}


def _cli(*args: str, timeout: float = CLI_TIMEOUT_S) -> subprocess.CompletedProcess | None:
    """One call of the CLI; None when it is missing or does not answer."""
    if shutil.which(CLI) is None:
        return None
    try:
        return subprocess.run(
            [CLI, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def _object(out: subprocess.CompletedProcess | None) -> dict:
    """The JSON object a call printed, whatever its exit code; {} for anything else."""
    try:
        data = json.loads(out.stdout) if out else None
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def service_status() -> dict | None:
    """What the background service says of itself, `supported: false` on a system it is not made for;
    None where this CLI has none."""
    status = _object(_cli("crew", "service", "status", "--json"))
    return status if "service" in status else None


def _api_url() -> str | None:
    """The address the CLI uses now, None when it does not tell. The rest of its settings is not read."""
    url = _object(_cli("config", "show", "--json")).get("api_url")
    return url.rstrip("/") if isinstance(url, str) and url else None


def _host(url) -> str | None:
    """The address in a sentence: its host, never a sign-in written into it."""
    try:
        place = urlsplit(url).netloc if isinstance(url, str) else ""
    except ValueError:
        return None
    return place.rpartition("@")[2] or None


def _circles() -> list[dict] | None:
    """The person's own circles but the default one, `{id, name}`; None when the CLI is not logged in
    or does not answer. Nothing of its output is passed on but the two fields."""
    out = _cli("circles", "list", "--json")
    try:
        data = json.loads(out.stdout) if out and out.returncode == 0 else None
    except ValueError:
        return None
    rows = data.get("circles") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return None
    return [
        {"id": r["id"], "name": str(r.get("name") or "")}
        for r in rows
        if isinstance(r, dict) and isinstance(r.get("id"), int) and r.get("is_default") is False
    ]


def may_ask(cwd: str | Path | None = None) -> dict:
    """What `/we:setup` needs to ask its circle question, or why it does not ask. A repo another
    main repo lists is never asked: that one names the circle. `address`: where this CLI sends to.
    `registered`: this crew's service is installed already, so a skip does not mean that nothing is sent."""
    here = Path(cwd or Path.cwd())
    out: dict = {"ask": False, "why": "", "current": None, "address": None}
    out.update(registered=False, circles=[])
    answer = crew_lookup.lookup(here)
    if answer.kind == crew_lookup.UNKNOWN:
        return {**out, "why": f"the crew cannot be told: {answer.why}"}
    if answer.listed:
        return {
            **out,
            "why": f"the crew's main repo names the circle: {answer.path.parent.parent}",
        }
    status = service_status()
    if status is None or status.get("supported") is False:
        old = f"the {CLI} CLI is missing or too old: install or update it to {CLI_SINCE} or later"
        return {
            **out,
            "why": f"the {CLI} CLI has no crew service for this system" if status else old,
        }
    address = _host(_api_url())
    if address is None:
        return {**out, "why": f"the {CLI} CLI does not tell which address it sends to"}
    circles = _circles()
    if circles is None:
        return {**out, "why": f"the {CLI} CLI is not logged in, or weside does not answer"}
    out["registered"] = _registered(status, crew_lookup.checkout_of(here)) is not None
    with contextlib.suppress(CircleUnreadableError):
        out["current"] = named_in(here)
    return {**out, "ask": True, "address": address, "circles": circles}


def _kept_env() -> list[str]:
    """The names of `KEPT_ENV` that are set. A claude-swap profile is no config folder to keep: it
    belongs to one account's sessions and goes with it."""
    names = [n for n in KEPT_ENV if os.environ.get(n)]
    if "CLAUDE_CONFIG_DIR" in names:
        profiles = [p.resolve() for p in claude_home.swap_profiles()]
        if claude_home.config_dir().resolve() in profiles:
            names.remove("CLAUDE_CONFIG_DIR")
    return names


def _registered(status: dict | None, folder: Path) -> dict | None:
    crews = (status or {}).get("crews")
    rows = [c for c in crews if isinstance(c, dict)] if isinstance(crews, list) else []
    return next((c for c in rows if c.get("folder") == str(folder)), None)


STOPPED = f"The service is stopped, so nothing is sent. Start it with: {CLI} crew service start"
# faults of `status` with which the registered account is not, or not surely, the one signed in here
OTHER_SENDER = {"other_account", "signed_out", "other_machine_home"}


def _same_sender(status: dict, crew: dict) -> bool:
    """Whether registering again keeps account and address. Only of a running service does the CLI
    compare the account for certain (a stopped one it does not ask); not told counts as no."""
    faults = status.get("faults")
    if status.get("service") != "running" or not isinstance(faults, list):
        return False
    codes = {f.get("code") if isinstance(f, dict) else None for f in faults}
    registered = str(crew.get("api_url") or "").rstrip("/")
    return not codes & {None, *OTHER_SENDER} and bool(registered) and registered == _api_url()


class NotInstalled(Exception):  # noqa: N818 (an outcome of `install`, most often no error)
    """Nothing is registered; `fields` are what `install` returns of it."""

    def __init__(self, state: str, say: str = "", circle: int | None = None):
        super().__init__(state, say)
        self.fields = {"state": state, "say": say, "circle": circle}


def _to_register(here: Path, picked: bool) -> tuple:
    """(the main checkout, the crew's state directory, its circle) of `here`; raises `NotInstalled`."""
    main = crew_lookup.checkout_of(here)
    root = crew_lookup.repo_of(here)[0] or here
    answer = crew_lookup.lookup(main)
    if answer.kind == crew_lookup.UNKNOWN:
        raise NotInstalled("failed", f"the crew cannot be told: {answer.why}")
    if answer.listed:  # its main repo registers the crew
        raise NotInstalled("none")
    try:
        circle, chosen = named_in(main), _number_in(root / CONFIG)
        if picked and root != main:
            crew_here = (root / crew_lookup.CREW_FILE).is_file()
            if chosen != circle or (answer.path is None and crew_here):
                raise NotInstalled("main_checkout", circle=chosen)
        if circle is None:
            raise NotInstalled("none")
        if answer.path is None:
            raise NotInstalled("no_crew", circle=circle)
        return main, crew_mod.state_dir(answer.path, crew_mod.load(answer.path)), circle
    except (CircleUnreadableError, crew_mod.CrewError) as exc:
        raise NotInstalled("failed", str(exc)) from None


def _register(main: Path, state_dir: Path) -> tuple:
    """(what the service says of itself, what the CLI told the person); raises `NotInstalled`."""
    said = io.StringIO()
    with contextlib.redirect_stdout(said):
        refused = install_launcher.cmd_apply(force=False, collector=True)
    if refused:
        raise NotInstalled("failed", said.getvalue().strip())
    keep = [x for name in _kept_env() for x in ("--keep-env", name)]
    place = ["--crew-dir", str(main), "--state-dir", str(state_dir), *keep]
    command = ["--", str(install_launcher.collector_tool()[0]), str(main)]
    done = _cli("crew", "service", "install", *place, *command, timeout=INSTALL_TIMEOUT_S)
    if done is None:
        raise NotInstalled("failed", f"the {CLI} CLI is missing or did not answer")
    # before its status it says what the person has to know: a proxy left out, a stop that holds
    before = done.stdout.partition("Service: ")[0].strip()
    say = "\n".join(filter(None, (before, done.stderr.strip() if done.returncode else "")))
    status = service_status() or {}
    if done.returncode or status.get("service") not in ("running", "stopped"):
        raise NotInstalled("failed", say or f"look at: {CLI} crew service status")
    return status, say


def install(cwd: str | Path | None = None, picked: bool = False) -> dict:
    """Registers the crew of `cwd` with the service (module docstring): `state` and what the closing
    text of `/we:setup` needs. `say` is the CLI's or the installer's own words.

    - `none`: nothing to do · `no_crew`: a circle and no crew · `main_checkout`: the crew or the
      chosen circle stand in this worktree only, and the collector reads the main checkout.
    - `pick_again`: registered, but account or address may be others now; nothing was changed.
    - `on`: it runs; `start` is when it begins by itself (`machine`, `login`, `signed_in`,
      `manual`), `step` the command that is missing for more.
    - `stopped`: the person's earlier stop holds; with `picked` the new values are stored · `failed`.
    """
    out: dict = {"state": "", "circle": None, "address": None, "start": None, "step": None}
    out["say"] = ""
    try:
        main, state_dir, circle = _to_register(Path(cwd or Path.cwd()).resolve(), picked)
        if not picked:
            now = service_status()
            before = _registered(now, main)
            if before is None:
                raise NotInstalled("none", circle=circle)
            if now.get("service") == "stopped":
                raise NotInstalled("stopped", STOPPED, circle)
            if not _same_sender(now, before):
                raise NotInstalled("pick_again", circle=circle)
        status, say = _register(main, state_dir)
    except NotInstalled as exc:
        return {**out, **exc.fields}
    begins = status.get("begins") if isinstance(status.get("begins"), dict) else {}
    return {
        "state": "on" if status["service"] == "running" else "stopped",
        "circle": circle,
        "address": _host((_registered(status, main) or {}).get("api_url")),
        "start": begins.get("when"),
        "step": begins.get("step"),
        "say": say,
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="crew_circle.py", description=__doc__.split("\n")[0])
    p.add_argument("verb", choices=("of", "ask", "install"))
    p.add_argument("dir", nargs="?", default=".")
    p.add_argument("--picked", action="store_true", help="install: a circle was chosen just now")
    args = p.parse_args(argv)
    here = Path(args.dir).resolve()
    if args.verb == "ask":
        print(json.dumps(may_ask(here), ensure_ascii=False))
        return 0
    if args.verb == "install":
        print(json.dumps(install(here, args.picked), ensure_ascii=False))
        return 0
    try:
        number = circle_of(here)
    except CircleUnreadableError as exc:
        print(f"crew_circle: {exc}", file=sys.stderr)
        return 1
    if number is None:
        print(f"crew_circle: {here} names no circle", file=sys.stderr)
        return 1
    print(number)
    return 0


if __name__ == "__main__":
    sys.exit(main())

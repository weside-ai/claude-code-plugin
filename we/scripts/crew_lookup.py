"""Which crew a folder belongs to: the one place that decides it, for the role and for the circle.

**The rule** (`lookup`). A repo's own `.weside/crew.json`, looked for from the folder up to the repo
root, is its crew. Else the crew is the one main repo whose `crew.json` lists this repo in `repos`, by
the repo's `origin`. A repo without an origin, a folder that is no repo and a
repo in no list have no crew. An entry of `repos` is on the main repo's host: the same name on another
host is another repo (`address`). A repo never joins by itself, and what its own config says counts for
nothing.

The answer is one of three, and the two readers take it differently:

- `FOUND`. The role takes it as it is. The circle also needs `sure`: while one entry of the directory
  cannot be read, that crew may name the repo too, and its work would go to the wrong people. A repo
  with a crew file of its own is always sure.
- `NONE`: no crew.
- `UNKNOWN`: cannot be told, with the reason in `why` and `code`. Nothing new of the repo leaves the
  machine and what was sent stays.

**The directory** of main repos, `crews.json` in the state folder (`WE_STATE_DIR`, else the default;
never a crew's own `state_dir`, which is known only after the lookup): `{"crews": [<path of a main
checkout>, …]}` and nothing else. Which repos a crew has is read from its `crew.json` each time, never
stored. `enter` writes it: the start hook in a main repo (which also drops folders that are gone
and repos that gave their crew up, and repairs a broken file) and the collector. Of two checkouts of one main repo the first that can be
read counts, so a throwaway clone takes nothing over. A missing directory means no crew.
A listed main repo whose crew file is gone from the merged state too has no crew any more (`_gave_up`).

The rule reads the crew files on disk. `in_lists` takes another reader of them, so the workers' rights
and the risk class follow the same rule over origin's default branch (`risk_runner.listed_crew`).

An origin is read from the git config behind the `.git` mark, not asked of git: a lookup runs in every
hook (`_gave_up` asks it, where a crew file is missing), and an inherited `GIT_DIR` would bend git's answer.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, NamedTuple

CREW_FILE = Path(".weside") / "crew.json"
DEFAULT_STATE_DIR = "~/.claude/we-state"
DIRECTORY = "crews.json"
GIT_TIMEOUT_S = 5
GITHUB = "github.com"
FOUND, NONE, UNKNOWN = "found", "none", "unknown"
# why it cannot be told (`Answer.code`)
BROKEN, UNREAD, TWO, ORIGIN = "directory", "entry", "two", "origin"
_SECTION = re.compile(r'\[\s*([A-Za-z0-9.-]+)(?:\s+"((?:[^"\\]|\\.)*)")?\s*\]')
_NAMED = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


class LookupUnreadError(Exception):
    """Something the rule needs is there and cannot be read; the message names it."""


class NoCrewError(LookupUnreadError):
    """A main repo of the directory has no crew file in the state a reader reads: it lists nobody."""


class Answer(NamedTuple):
    kind: str
    path: Path | None = None  # the crew file, of `FOUND` alone
    sure: bool = True
    why: str = ""  # of `UNKNOWN`, and of a `FOUND` that is not sure
    code: str = ""
    listed: bool = False  # found in a main repo's `repos`, not beside the folder


class Crew(NamedTuple):
    """A main repo of the directory that can be read."""

    ident: str
    file: Path
    repos: frozenset


# --- repos --------------------------------------------------------------------------------------


def repo_of(folder: Path) -> tuple:
    """(root, whether it is a linked worktree, its git dir) of the checkout `folder` lies in; the
    root is None in no repo. A mark that cannot be read or leads nowhere counts as linked, to a git
    dir of None."""
    for root in (folder, *folder.parents):
        mark = root / ".git"
        if mark.is_dir():
            return root, False, mark
        if mark.is_file():
            try:
                named = mark.read_text(encoding="utf-8").partition("gitdir:")[2].strip()
            except (OSError, UnicodeDecodeError):
                return root, True, None
            gitdir = (root / named).resolve()
            if not named or not gitdir.is_dir():
                return root, True, None
            return root, gitdir.parent.name == "worktrees", gitdir
    return None, False, None


def checkout_of(cwd: str | Path) -> Path:
    """The main checkout of the repo `cwd` lies in; `cwd` itself where there is no repo. A linked
    worktree that no main checkout stands behind (a submodule's, a bare repo's, a removed one's)
    answers with its own root."""
    here = Path(cwd).expanduser().resolve()
    root, linked, gitdir = repo_of(here)
    if not linked:
        return root or here
    common = gitdir.parent.parent if gitdir else None
    return common.parent if common and common.name == ".git" and common.is_dir() else root


def _common_dir(gitdir: Path) -> Path:
    """The git dir every worktree of the repo shares, where its config lies."""
    try:
        named = (gitdir / "commondir").read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return gitdir
    return (gitdir / named).resolve()


def address(url: str) -> str | None:
    """The repo behind an address, lower case: `owner/repo` on github.com, else `<host>/<path>`; None
    without a path of two parts. Its ssh and https forms give the same, user and port left out. An ssh
    alias is not resolved: it counts as a host of its own, and a path on disk as the host `file`."""
    text = url.strip()
    scheme, is_url, rest = text.partition("://")
    before, is_scp, after = text.partition(":")
    if is_url:
        named, _, path = rest.partition("/")
        host = named.rpartition("@")[2].partition(":")[0] if scheme.lower() != "file" else "file"
    elif is_scp and "/" not in before:
        host, path = before.rpartition("@")[2], after
    else:
        host, path = "file", text
    host, parts = host.lower(), [p for p in path.lower().rstrip("/").split("/") if p]
    if not host or len(parts) < 2:
        return None
    parts[-1] = parts[-1].removesuffix(".git")
    return "/".join(parts if host == GITHUB and len(parts) == 2 else [host, *parts])


def on_host_of(main: str | None, repo: str) -> str | None:
    """The address of an entry of `repos`: on the host of the main repo, whose address is `main`."""
    if main is None:
        return None
    host = "" if main.count("/") == 1 else main.split("/")[0] + "/"
    return host + repo.lower().removesuffix(".git")


def _value(text: str) -> str:
    """A value of a git config: quotes and escapes taken off, a comment cut."""
    out, kept, quoted, chars = "", 0, False, iter(text.strip())
    for char in chars:
        if char == '"':
            quoted = not quoted
            kept = len(out)
            continue
        if char in "#;" and not quoted:
            break
        escaped = char == "\\"
        out += next(chars, "") if escaped else char
        if quoted or escaped or not char.isspace():
            kept = len(out)
    return out[:kept]


@lru_cache(maxsize=256)
def _origin_in(config: str, _mtime_ns: int, _size: int) -> str | None:
    url, ours = None, False
    text = Path(config).read_text(encoding="utf-8")
    for raw in text.replace("\r\n", "\n").replace("\\\n", "").split("\n"):
        line = raw.strip()
        head = _SECTION.match(line)
        if head:
            section, sub = head.group(1).lower(), head.group(2)
            ours = (section, sub) in (("remote", "origin"), ("remote.origin", None))
            line = line[head.end() :].strip()
        name, is_set, value = line.partition("=")
        if ours and is_set and name.strip().lower() == "url":
            url = _value(value)  # the last one counts, as for git
    return url


def origin(folder: str | Path) -> str | None:
    """The `address` of the `origin` of the repo `folder` lies in; None without a repo or an origin.
    Read once per process while the config stays as it is. Raises `LookupUnreadError`."""
    root, _linked, gitdir = repo_of(Path(folder).expanduser().resolve())
    if root is None:
        return None
    if gitdir is None:
        raise LookupUnreadError(f"{root / '.git'}: leads to no git directory")
    try:
        config = _common_dir(gitdir) / "config"
        stat = config.stat()
        url = _origin_in(str(config), stat.st_mtime_ns, stat.st_size)
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise LookupUnreadError(f"{gitdir}: origin not read ({type(exc).__name__})") from None
    return address(url) if url else None


def crew_id(crew_path: Path) -> str:
    """Who a crew is, for telling two crews apart: the `address` of the repo holding the crew file,
    else that repo's git common dir, else the file's path. Two worktrees of one repo share it."""
    file = Path(crew_path).resolve()
    with contextlib.suppress(LookupUnreadError, OSError, UnicodeDecodeError):
        named = origin(file.parent)
        if named:
            return named
        gitdir = repo_of(file.parent)[2]
        common = _common_dir(gitdir) if gitdir else None
        if common and (common / "HEAD").exists():
            return str(common)
    return str(file)


def earlier_ids(crew_path: Path) -> frozenset:
    """What `crew_id` was for this crew before its repo got an address: the repo's git common dir, and
    before it was a repo the path of the crew file (of the main checkout, for a worktree). Without its
    current id."""
    file = Path(crew_path).resolve()
    ids = {str(file)}
    with contextlib.suppress(LookupUnreadError, OSError, UnicodeDecodeError, ValueError):
        root, _linked, gitdir = repo_of(file.parent)
        if gitdir:
            ids = {str(_common_dir(gitdir)), str(checkout_of(root) / file.relative_to(root))}
    return frozenset(ids - {crew_id(file)})


# --- the directory ------------------------------------------------------------------------------


def directory_file(env: Any = None) -> Path | None:
    """Where the directory lies; None where a test run may not look (`WE_STATE_FORBIDDEN`)."""
    env = os.environ if env is None else env
    folder = Path(str(env.get("WE_STATE_DIR") or "").strip() or DEFAULT_STATE_DIR).expanduser()
    here = os.path.realpath(folder)
    for named in str(env.get("WE_STATE_FORBIDDEN") or "").split(os.pathsep):
        live = os.path.realpath(os.path.expanduser(named.strip())) if named.strip() else None
        if live and (here == live or here.startswith(live.rstrip(os.sep) + os.sep)):
            return None
    return folder / DIRECTORY


def _entries(file: Path | None) -> list | None:
    """The paths of the directory, None without one. Raises `LookupUnreadError`."""
    try:
        data = json.loads(file.read_text(encoding="utf-8")) if file else None
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise LookupUnreadError(f"{file}: not read ({type(exc).__name__})") from None
    if file is None:
        return None
    mains = data.get("crews") if isinstance(data, dict) else None
    if not isinstance(mains, list) or not all(isinstance(m, str) and m for m in mains):
        raise LookupUnreadError(f"{file}: holds no list of main repos")
    return mains


def _gave_up(main: str) -> bool:
    """Whether the main repo at `main` has no crew any more: its crew file is neither in the working
    tree nor on origin's default branch. An old branch lacks it in the working tree alone, and a merged
    state git cannot tell counts as a doubt: no."""
    if (Path(main) / CREW_FILE).exists() or not (Path(main) / ".git").exists():
        return False
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    args = ["git", "-C", main, "ls-tree", "--full-tree", "--name-only", "origin/HEAD", "--"]
    try:
        out = subprocess.run(
            [*args, str(CREW_FILE)],
            capture_output=True,
            text=True,
            check=False,
            timeout=GIT_TIMEOUT_S,
            env=env,
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    return out.returncode == 0 and not out.stdout.strip()


def _on_disk(file: Path) -> Any:
    """What a crew file holds in the working tree. Raises `LookupUnreadError`."""
    try:
        return json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise LookupUnreadError(f"{file}: not read ({type(exc).__name__})") from None


Reader = Callable[[Path], Any]  # a crew file's content; raises `LookupUnreadError`, `NoCrewError`


def _crew_in(main: str, read: Reader = _on_disk) -> Crew:
    """The main repo at `main`. Raises `LookupUnreadError`."""
    file = Path(main) / CREW_FILE
    data = read(file)
    repos = data.get("repos", []) if isinstance(data, dict) else None
    if not isinstance(repos, list) or not all(
        isinstance(r, str) and _NAMED.fullmatch(r) for r in repos
    ):
        raise LookupUnreadError(f"{file}: `repos` is no list of owner/repo")
    ours = origin(main)  # one that cannot be read makes the crew nobody's
    named = {on_host_of(ours, r) for r in repos} - {None}
    return Crew(crew_id(file), file, frozenset(named))


def crews(env: Any = None, read: Reader = _on_disk) -> tuple:
    """(the crews of the directory that can be read, one per main repo; why each other entry cannot).
    An entry whose repo gave its crew up (`_gave_up`) or has none where `read` looks is neither.
    Raises `LookupUnreadError` for the directory itself."""
    found: dict = {}
    unread = []
    for main in _entries(directory_file(env)) or []:
        try:
            crew = _crew_in(main, read)
        except NoCrewError:
            continue
        except LookupUnreadError as exc:
            if not _gave_up(main):
                unread.append(str(exc))
            continue
        found.setdefault(crew.ident, crew)
    return list(found.values()), unread


def by_name(repo: str, read: Reader = _on_disk) -> Answer:
    """The crew of a repo by its `address`; no checkout of it is needed."""
    wanted = repo.lower()
    try:
        known, unread = crews(read=read)
    except LookupUnreadError as exc:
        return Answer(UNKNOWN, sure=False, why=str(exc), code=BROKEN)
    own = next((c for c in known if c.ident == wanted), None)
    if own:
        return Answer(FOUND, own.file)
    naming = [c for c in known if wanted in c.repos]
    if len(naming) > 1:
        files = " and ".join(str(c.file) for c in naming)
        why = f"{wanted} is in the `repos` of two crews: {files}"
        return Answer(UNKNOWN, sure=False, why=why, code=TWO)
    if naming:
        code = UNREAD if unread else ""
        return Answer(FOUND, naming[0].file, not unread, "; ".join(unread), code, listed=True)
    if unread:
        return Answer(UNKNOWN, sure=False, why="; ".join(unread), code=UNREAD)
    return Answer(NONE)


def in_lists(root: str | Path, read: Reader = _on_disk) -> Answer:
    """The crew that lists the repo at `root`, whatever crew file the repo itself holds. `read` gives
    the content of each main repo's crew file."""
    with contextlib.suppress(LookupUnreadError):  # a broken directory: `by_name` says so
        if not _entries(directory_file()):
            return Answer(NONE)
    try:
        named = origin(root)
    except LookupUnreadError as exc:
        return Answer(UNKNOWN, sure=False, why=str(exc), code=ORIGIN)
    return by_name(named, read) if named else Answer(NONE)


def lookup(start: str | Path | None = None) -> Answer:
    """The crew of the folder `start` (default the cwd), by the rule of the module docstring."""
    here = Path(start or Path.cwd()).resolve()
    for folder in (here, *here.parents):
        own = folder / CREW_FILE
        if own.is_file():
            return Answer(FOUND, own)
        if (folder / ".git").exists():
            return in_lists(folder)
    return Answer(NONE)


def enter(start: str | Path | None = None, repair: bool = False) -> bool:
    """Puts the main checkout of the repo `start` lies in into the directory, when it holds a crew
    file and no readable checkout of the same main repo stands there yet; True when it wrote. With
    `repair` (a session's start) folders that are gone or gave their crew up leave, and a broken file is written anew with
    the main repos still legible in it: losing one would hide that it names a repo too."""
    main = checkout_of(start or Path.cwd())
    root, linked, _gitdir = repo_of(main)
    file = directory_file()
    if root is None or linked or file is None or not (main / CREW_FILE).is_file():
        return False
    if _with(main, file, repair) is None:
        return False
    import fcntl  # noqa: PLC0415  (no file lock on this platform: nothing is entered)

    file.parent.mkdir(parents=True, exist_ok=True)
    with open(file.with_suffix(".lock"), "a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        mains = _with(main, file, repair)
        if mains is None:
            return False
        fd, tmp = tempfile.mkstemp(prefix=f".{file.name}.", dir=str(file.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"crews": mains}, fh, ensure_ascii=False, indent=2)
            os.replace(tmp, file)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    return True


def _with(main: Path, file: Path, repair: bool) -> list | None:
    """The directory's paths once `main` is entered; None when nothing changes."""
    broken = False
    try:
        before = _entries(file) or []
    except LookupUnreadError:
        if not repair:
            return None
        broken, before = True, _legible(file)
    after = [m for m in before if Path(m).is_dir() and not _gave_up(m)] if repair else list(before)
    ours, there = crew_id(main / CREW_FILE), str(main) in after
    for other in () if there else after:
        with contextlib.suppress(LookupUnreadError):
            there = there or _crew_in(other).ident == ours
    if not there:
        after.append(str(main))
    return after if broken or after != before else None


def _legible(file: Path) -> list:
    """The absolute paths a broken directory still spells whole."""
    try:
        text = file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return list(dict.fromkeys(re.findall(r'"(/[^"\\\n]+)"', text)))

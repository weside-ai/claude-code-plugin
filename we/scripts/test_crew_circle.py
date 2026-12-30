"""crew_circle.py: which circle a directory belongs to, and when `/we:setup` may ask for one."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import crew_circle
import crew_lookup
import install_launcher
import worker_launch


def git(path, *args):
    subprocess.run(
        ["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True,
        capture_output=True,
    )


def config(folder, circle=None, **more):
    (folder / ".weside").mkdir(parents=True, exist_ok=True)
    doc = {**more, **({"weside": {"circle_id": circle}} if circle is not None else {})}
    (folder / ".weside" / "config.json").write_text(json.dumps(doc))


CREW = {"version": 2, "roles": {"coordinator": "ada"}, "members": {"ada": {"name": "Ada"}}}


def repo(path, circle=None, with_config=True, crew=True, repos=()):
    """A repo with the origin `acme/<folder>`; with `crew` a main repo that lists `repos`."""
    path.mkdir(parents=True)
    git(path, "init", "-q")
    git(path, "commit", "-q", "--allow-empty", "-m", "c")
    git(path, "remote", "add", "origin", f"https://github.com/acme/{path.name}")
    if with_config:
        config(path, circle)
    if crew:
        (path / ".weside").mkdir(exist_ok=True)
        (path / ".weside" / "crew.json").write_text(json.dumps({**CREW, "repos": list(repos)}))
    return path


@pytest.fixture
def directory(own_state_dir):
    """`name(*mains)` writes the directory of main repos."""
    own_state_dir.mkdir()

    def name(*mains):
        doc = {"crews": [str(m) for m in mains]}
        (own_state_dir / "crews.json").write_text(json.dumps(doc))

    return name


def test_the_crews_main_checkout_names_the_circle(tmp_path, directory):
    """AC 2: worktree, subfolder, listed repo; a listed repo's own number and a folder above count
    for nothing."""
    base = tmp_path / "work"
    base.mkdir()
    config(base, 5)
    own = repo(base / "own", 7, repos=["acme/listed"])
    directory(own)
    (own / "src" / "deep").mkdir(parents=True)
    git(own, "worktree", "add", "-q", str(base / "own-branch"), "-b", "b")  # no config on it
    config(own / "src", 9)
    listed = repo(base / "listed", 8, crew=False)
    git(listed, "worktree", "add", "-q", str(base / "listed-branch"), "-b", "b")
    for place in (own, own / "src" / "deep", base / "own-branch", listed, base / "listed-branch"):
        assert crew_circle.circle_of(place) == 7, place
    keyless, nobodys = repo(base / "keyless"), repo(base / "nobodys", 8, crew=False)
    (base / "plain").mkdir()
    nowhere = (keyless, nobodys, base / "plain", base / "removed", "relative", "", None)
    for place in nowhere:
        assert crew_circle.circle_of(place) is None, place
    assert crew_lookup.checkout_of(base / "own-branch") == own.resolve()
    assert crew_lookup.checkout_of(base / "plain") == (base / "plain").resolve()


def test_a_crew_in_doubt_has_no_circle_to_tell(tmp_path, directory):
    """The role takes the crew that is found beside an unread one; the circle does not."""
    own, listed = (
        repo(tmp_path / "own", 7, repos=["acme/listed"]),
        repo(tmp_path / "listed", crew=False),
    )
    directory(own, tmp_path / "gone")
    assert crew_lookup.lookup(listed).kind == crew_lookup.FOUND
    with pytest.raises(crew_circle.CircleUnreadableError, match="gone"):
        crew_circle.circle_of(listed)
    assert crew_circle.circle_of(own) == 7


@pytest.mark.parametrize(
    "block",
    [{"circle_id": v} for v in ("7", 0, -3, True, 7.0, [7], {"id": 7}, None)] + ["7", None],
)
def test_a_circle_that_is_there_and_wrong_is_a_doubt(tmp_path, block):
    own = repo(tmp_path / "own")
    (own / ".weside" / "config.json").write_text(json.dumps({"weside": block}))
    with pytest.raises(crew_circle.CircleUnreadableError):
        crew_circle.circle_of(own)


def test_without_the_key_there_is_no_circle(tmp_path):
    own = repo(tmp_path / "own", with_config=False)
    assert crew_circle.circle_of(own) is None
    for doc in ({}, {"weside": {}}):
        config(own, **doc)
        assert crew_circle.circle_of(own) is None


def test_a_doubt_is_no_answer(tmp_path, directory):
    """A half-written config, a worktree whose repo is gone."""
    own = repo(tmp_path / "own", 7)
    directory(own)
    git(own, "worktree", "add", "-q", str(tmp_path / "tree"), "-b", "b")
    (own / ".weside" / "config.json").write_text('{"weside": {"circle_id": 7')
    with pytest.raises(crew_circle.CircleUnreadableError):
        crew_circle.circle_of(own)
    (own / ".git").rename(own / "gone")
    with pytest.raises(crew_circle.CircleUnreadableError):
        crew_circle.circle_of(tmp_path / "tree")


def test_a_worktree_without_a_main_checkout_behind_it(tmp_path, directory):
    """A submodule's or a bare repo's: with a crew file of its own nothing says whether its key is
    current; as a listed repo it has the crew by its origin."""
    source, top = repo(tmp_path / "source", 5), repo(tmp_path / "top", 7)
    git(source, "add", "-f", ".")
    git(source, "commit", "-qm", "c")
    git(top, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(source), "sub")
    git(top / "sub", "worktree", "add", "-q", str(tmp_path / "sub-tree"), "-b", "b")
    git(tmp_path, "clone", "-q", "--bare", str(source), str(tmp_path / "store.git"))
    git(tmp_path / "store.git", "worktree", "add", "-q", str(tmp_path / "bare-tree"), "-b", "b")
    git(tmp_path, "clone", "-q", "--bare", str(source), str(tmp_path / "hub" / ".git"))
    git(tmp_path / "hub" / ".git", "worktree", "add", "-q", str(tmp_path / "hub-tree"), "-b", "b")
    assert crew_circle.circle_of(top / "sub") == 5
    for tree in ("sub-tree", "bare-tree"):
        (tmp_path / tree / "deep").mkdir()
        for place in (tmp_path / tree, tmp_path / tree / "deep"):
            with pytest.raises(crew_circle.CircleUnreadableError):
                crew_circle.circle_of(place)
    assert crew_lookup.checkout_of(tmp_path / "hub-tree") == (tmp_path / "hub").resolve()
    main = repo(tmp_path / "main", 6, repos=["acme/top", "acme/source"])
    directory(main)
    (tmp_path / "bare-tree" / ".weside" / "crew.json").unlink()
    git(tmp_path / "store.git", "remote", "set-url", "origin", "https://github.com/acme/source")
    assert crew_circle.circle_of(tmp_path / "bare-tree") == 6


@pytest.mark.parametrize("named", ["../own/.git/worktrees/pruned", "../gone/.git/modules/x", ""])
def test_a_mark_that_leads_nowhere_is_a_doubt(tmp_path, directory, named):
    """A pruned worktree, a submodule whose repo moved: not the circle of what the path spells."""
    directory(repo(tmp_path / "own", 7))
    (tmp_path / "tree").mkdir()
    (tmp_path / "tree" / ".git").write_text(f"gitdir: {named}\n")
    with pytest.raises(crew_circle.CircleUnreadableError):
        crew_circle.circle_of(tmp_path / "tree")


def test_an_inherited_git_dir_decides_nothing(tmp_path, monkeypatch):
    """Set in every git hook."""
    own, plain = repo(tmp_path / "own", 7), tmp_path / "plain" / "deep"
    plain.mkdir(parents=True)
    git(own, "worktree", "add", "-q", str(tmp_path / "tree"), "-b", "b")
    monkeypatch.setenv("GIT_DIR", str(own / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(own))
    assert crew_circle.circle_of(plain) is None and crew_lookup.checkout_of(plain) == plain
    assert crew_circle.circle_of(tmp_path / "tree") == 7


def test_a_line_carries_on_within_one_circle(tmp_path):
    one, same = repo(tmp_path / "one", 7), repo(tmp_path / "same", 7)
    other, plain, bare = repo(tmp_path / "other", 8), tmp_path / "plain", tmp_path / "bare"
    plain.mkdir()
    bare.mkdir()
    gone = tmp_path / "gone"
    cases = {
        (one, same): True,
        (one, other): False,
        (one, plain): False,
        (plain, one): False,
        (plain, bare): True,
        (gone, one): False,
        (gone, plain): True,  # where no circle is named, nothing changes
        (None, one): False,
        (None, plain): True,
    }
    for (old, new), told in cases.items():
        assert crew_circle.carries(old and str(old), str(new)) is told, (old, new)
    (one / ".weside" / "config.json").write_text("{")
    assert crew_circle.carries(str(one), str(same)) is False


CIRCLES = {
    "circles": [
        {"id": 1, "name": "Private", "is_default": True, "live_memory_count": 9},
        {"id": 7, "name": "Harbour", "is_default": False, "live_memory_count": 2},
    ]
}


STATUS = {
    "ok": True,
    "supported": True,
    "service": "running",
    "begins": {"when": "machine", "text": "It starts with this computer."},
    "crews": [],
    "faults": [],
}
API = "https://api.weside.ai"
FAKE = """#!{python}
import json, os, sys
here, args = {here!r}, sys.argv[1:]
with open(here + "/calls", "a") as fh:
    fh.write(json.dumps(args) + "\\n")
says = json.load(open(here + "/says.json"))
key = " ".join(a for a in args[:3] if not a.startswith("-"))
out, err, code = says.get(key, ["", "unknown command", 1])
if key == "crew service install" and code == 0:
    crews = [{{"folder": args[args.index("--crew-dir") + 1], "api_url": {api!r}}}]
    says["crew service status"][0] = json.dumps({{**json.loads(says["crew service status"][0]), "crews": crews}})
    json.dump(says, open(here + "/says.json", "w"))
print(out)
print(err, file=sys.stderr)
sys.exit(code)
"""


@pytest.fixture
def cli(tmp_path, monkeypatch, own_state_dir):
    """A machine with a home of its own and a `weside` that logs its calls; `says[verb]` is what
    it prints, says and exits with."""
    here, home = tmp_path / "bin", tmp_path / "home"
    here.mkdir()
    home.mkdir()
    fake = here / "weside"
    fake.write_text(FAKE.format(python=sys.executable, here=str(here), api=API))
    fake.chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", f"{here}{os.pathsep}/usr/bin{os.pathsep}/bin")
    for name in crew_circle.KEPT_ENV:
        if name != "WE_STATE_DIR":
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(install_launcher, "BIN_DIR", home / ".local" / "bin")

    class Cli:
        folder, collector = here, home / ".local" / "bin" / "we-crew-collector"

        def __init__(self):
            self.says = {
                "crew service status": [json.dumps(STATUS), "", 0],
                "config show": [json.dumps({"api_url": API, "supabase_anon_key": "k"}), "", 0],
                "circles list": [json.dumps(CIRCLES), "", 0],
                "crew service install": ["Service: runs", "", 0],
            }

        def ready(self):
            (here / "says.json").write_text(json.dumps(self.says))

        def status(self, **more):
            self.says["crew service status"][0] = json.dumps({**STATUS, **more})

        @staticmethod
        def calls(*start):
            log = here / "calls"
            rows = [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
            return [r for r in rows if r[: len(start)] == list(start)]

    return Cli()


@pytest.mark.parametrize(
    "case", ["no cli", "old cli", "windows", "no address", "not logged in", "all there"]
)
def test_setup_asks_only_where_a_choice_leads_somewhere(tmp_path, cli, case):
    """A CLI that knows the service, and a login; no collector has to run, the default circle is
    never offered. An older CLI prints its help for the unknown verb and exits 0."""
    here = tmp_path / "repo"
    config(here, 7)
    git(here, "init", "-q")
    cli.status(ok=False, service="not_installed", supported=case != "windows")
    cli.says["crew service status"][2] = 1
    if case == "no cli":
        (cli.folder / "weside").unlink()
    elif case == "old cli":
        cli.says["crew service status"] = ["Usage:\n  weside crew [command]", "", 0]
    elif case == "no address":
        cli.says["config show"] = ["{}", "", 0]
    elif case == "not logged in":
        cli.says["circles list"] = ["", "login", 1]
    cli.ready()
    got = crew_circle.may_ask(here)
    if case == "all there":
        assert got == {
            "ask": True,
            "why": "",
            "current": 7,
            "address": "api.weside.ai",
            "registered": False,
            "circles": [{"id": 7, "name": "Harbour"}],
        }
        # a skip then leaves a program running: the question must not say that nothing is sent
        cli.status(service="stopped", crews=[{"folder": str(here.resolve()), "api_url": API}])
        cli.ready()
        assert crew_circle.may_ask(here)["registered"] is True
    else:
        assert got["ask"] is False and got["why"] and got["circles"] == []
        # an update helps against a missing or old CLI, and on no system the service is not made for
        assert ("1.19.0" in got["why"]) == (case in ("no cli", "old cli"))
    assert cli.calls("crew", "service", "install") == [] and not cli.collector.exists()


def test_a_picked_circle_registers_the_main_checkout(tmp_path, cli, monkeypatch):
    """The folder is never the worktree, only what is set of the kept names goes along, and a
    claude-swap profile does not."""
    own = repo(tmp_path / "own", 7)
    git(own, "worktree", "add", "-q", str(tmp_path / "tree"), "-b", "b")
    config(tmp_path / "tree", 7)
    profile = tmp_path / "home" / ".local/share/claude-swap/sessions/1-a"
    profile.mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(profile))
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy:1")
    monkeypatch.setenv("WESIDE_TOKEN", "secret")
    cli.ready()
    got = crew_circle.install(tmp_path / "tree", picked=True)
    assert got == {
        "state": "on",
        "circle": 7,
        "address": "api.weside.ai",
        "start": "machine",
        "step": None,
        "say": "",
    }
    [call] = cli.calls("crew", "service", "install")
    folder, state = str(own.resolve()), os.environ["WE_STATE_DIR"]
    want = ["crew", "service", "install", "--crew-dir", folder, "--state-dir", state]
    want += ["--keep-env", "WE_STATE_DIR", "--keep-env", "HTTPS_PROXY"]
    assert call == [*want, "--", str(cli.collector), folder]
    assert os.access(cli.collector, os.X_OK)
    assert not (cli.collector.parent / "wclaude").exists()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    crew_circle.install(own, picked=True)
    assert "CLAUDE_CONFIG_DIR" in cli.calls("crew", "service", "install")[1]


def test_without_a_pick_only_a_registered_crew_is_installed_again(tmp_path, cli):
    """AC 7: a circle that came with the repo starts nothing, nor does one after an uninstall."""
    own = repo(tmp_path / "own", 7)
    for crews in ([], [{"folder": str(tmp_path / "another")}]):
        cli.status(crews=crews)
        cli.ready()
        assert crew_circle.install(own)["state"] == "none"
    assert cli.calls("crew", "service", "install") == [] and not cli.collector.exists()
    fault = {"code": "network", "text": "x"}  # one that says nothing of the account
    cli.status(crews=[{"folder": str(own.resolve()), "api_url": API}], faults=[fault])
    cli.ready()
    assert crew_circle.install(own)["state"] == "on"
    assert len(cli.calls("crew", "service", "install")) == 1


@pytest.mark.parametrize(
    "case",
    ["account", "signed out", "copied home", "address", "no address", "stopped", "down", "broken"],
)
def test_without_a_pick_account_and_address_never_change(tmp_path, cli, case):
    """`install` takes whoever is signed in and wherever the CLI points now, so only a choice may."""
    own = repo(tmp_path / "own", 7)
    codes = {"account": "other_account", "signed out": "signed_out"}
    code = {**codes, "copied home": "other_machine_home"}.get(case, "network")
    cli.status(
        ok=False,
        service={"stopped": "stopped", "down": "not_running"}.get(case, "running"),
        crews=[{"folder": str(own.resolve()), "api_url": API}],
        faults="?" if case == "broken" else [{"code": code, "text": "x"}],
    )
    if case == "address":
        cli.says["config show"][0] = json.dumps({"api_url": "https://staging.example.org"})
    elif case == "no address":
        cli.says["config show"][0] = "{}"
    cli.ready()
    got = crew_circle.install(own)
    assert got["state"] == ("stopped" if case == "stopped" else "pick_again")
    assert ("weside crew service start" in got["say"]) == (case == "stopped")
    assert cli.calls("crew", "service", "install") == [] and not cli.collector.exists()
    assert crew_circle.install(own, picked=True)["state"] != "pick_again"


@pytest.mark.parametrize(
    "case", ["no circle", "no crew", "tree only", "other circle in the tree", "listed", "broken"]
)
def test_nothing_is_installed_without_crew_and_circle_in_the_main_checkout(
    tmp_path, cli, directory, case
):
    own = repo(tmp_path / "own", None if case == "no circle" else 7, crew=case != "no crew")
    place, state = own, {"no circle": "none", "no crew": "no_crew", "listed": "none"}.get(case)
    if case == "tree only":
        (own / ".weside" / "config.json").write_text("{}")
        git(own, "worktree", "add", "-q", str(tmp_path / "tree"), "-b", "b")
        place, state = tmp_path / "tree", "main_checkout"
        config(place, 7)
        (place / ".weside" / "crew.json").write_text("{}")
    elif case == "other circle in the tree":
        git(own, "worktree", "add", "-q", str(tmp_path / "tree"), "-b", "b")
        place, state = tmp_path / "tree", "main_checkout"
        config(place, 9)
    elif case == "listed":
        (own / ".weside" / "crew.json").write_text(json.dumps({"repos": ["acme/listed"]}))
        place = repo(tmp_path / "listed", crew=False)
        directory(own)
    elif case == "broken":
        (own / ".weside" / "crew.json").write_text("{")
        state = "failed"
    cli.ready()
    got = crew_circle.install(place, picked=True)
    assert got["state"] == state and (got["say"] != "") == (state == "failed")
    assert cli.calls("crew", "service", "install") == [] and not cli.collector.exists()


def test_the_command_line_passes_the_choice_on(tmp_path, cli, capsys):
    """`/we:setup` calls it this way, and the person's consent is in the flag."""
    own = repo(tmp_path / "own", 7)
    cli.ready()
    for flags, state, calls in (([], "none", 0), (["--picked"], "on", 1)):
        assert crew_circle.main(["install", str(own), *flags]) == 0
        assert json.loads(capsys.readouterr().out)["state"] == state
        assert len(cli.calls("crew", "service", "install")) == calls


def test_what_the_cli_says_is_passed_on(tmp_path, cli):
    """Stopped stays stopped, a refusal is told in the CLI's own words, a note before the status too."""
    own = repo(tmp_path / "own", 7)
    cli.status(service="stopped")
    cli.says["crew service install"] = ["Still stopped; start it.\nService: stopped by you", "", 0]
    cli.ready()
    got = crew_circle.install(own, picked=True)
    assert (got["state"], got["say"]) == ("stopped", "Still stopped; start it.")
    cli.says["crew service install"] = ["", "Error: This machine already carries the crew", 1]
    cli.ready()
    got = crew_circle.install(own, picked=True)
    assert (got["state"], got["say"]) == ("failed", "Error: This machine already carries the crew")
    cli.collector.write_text("mine")
    got = crew_circle.install(own, picked=True)
    assert got["state"] == "failed" and str(cli.collector) in got["say"]
    assert got["say"].endswith("--apply --collector --force")
    assert cli.collector.read_text() == "mine"


def test_setup_does_not_ask_in_a_repo_a_main_repo_lists(tmp_path, directory):
    main = repo(tmp_path / "main", 7, repos=["acme/listed"])
    listed = repo(tmp_path / "listed", crew=False)
    directory(main)
    got = crew_circle.may_ask(listed)
    assert got["ask"] is False and str(main) in got["why"]
    directory(main, tmp_path / "gone")
    (main / ".weside" / "crew.json").write_text("{")
    got = crew_circle.may_ask(listed)
    assert got["ask"] is False and "cannot be told" in got["why"]


def test_a_worktree_answers_like_the_launcher(tmp_path):
    """`checkout_of` and `worker_launch.main_checkout` name one main checkout."""
    own = repo(tmp_path / "own", 7)
    assert crew_lookup.checkout_of(own) == worker_launch.main_checkout(own).resolve()

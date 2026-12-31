"""ticket_rest.py: where the token may go, what may be written, and what an error says. `Server` is
the ticketing system of every test here and of `command_center/test_crew_wish_apply.py`: it lies in
one file, so a child process meets the same one. No test reaches a network."""

from __future__ import annotations

import http.server
import io
import json
import re
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "command_center"))
import ticket_rest as tr  # noqa: E402

TOKEN = "tok-Zq8xVw3LmN0pRsT5uY7k"  # a fake value
ADDRESS, ACCOUNT = "https://acme.atlassian.net", "bot@example.com"
KEY = "PROJ-12"
RIGHTS = ("BROWSE_PROJECTS", "TRANSITION_ISSUES", "ADD_COMMENTS")


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


class Server:
    """An opener over one JSON file: the issues, their comments, what it offers and how it fails.
    `fail`: a list of `[part of "<METHOD> <path>", status or "network" or "lost"]`, each used once;
    `lost` does the work and then loses the answer."""

    def __init__(self, path: Path):
        self.path = path
        if not path.exists():
            self.save({"issues": {}, "calls": [], "fail": [], "rights": list(RIGHTS), "off": []})

    def load(self) -> dict:
        return json.loads(self.path.read_text())

    def save(self, state: dict) -> None:
        self.path.write_text(json.dumps(state))

    def change(self, **what) -> None:
        self.save({**self.load(), **what})

    def issue(self, key=KEY, status="Backlog", parent="PROJ-1", components=("Shop",), **more):
        state = self.load()
        fields = {
            "status": {"name": status},
            "summary": "A story",
            "components": [{"name": c} for c in components],
            "labels": [],
            "updated": "2026-01-02T10:00:00.000+0000",
            "issuetype": {"name": "Story"},
            **more,
        }
        if parent:
            fields["parent"] = {"key": parent}
        state["issues"][key] = {"key": key, "fields": fields, "comments": []}
        self.save(state)

    def put(self, status, key=KEY) -> None:
        state = self.load()
        state["issues"][key]["fields"]["status"]["name"] = status
        self.save(state)

    def status(self, key=KEY) -> str:
        return self.load()["issues"][key]["fields"]["status"]["name"]

    def comments(self, key=KEY) -> list:
        return [text_of(c["body"]) for c in self.load()["issues"][key]["comments"]]

    def calls(self, part="") -> list:
        return [c for c in self.load()["calls"] if part in c]

    def moves(self) -> int:
        """How often a move took effect."""
        return self.load().get("moved", 0)

    def __call__(self, req, timeout=None):  # noqa: ARG002
        assert req.get_header("Authorization") and TOKEN not in req.full_url
        url = urlsplit(req.full_url)
        assert url.netloc == "acme.atlassian.net"
        line = f"{req.get_method()} {url.path}"
        state = self.load()
        state["calls"].append(line)
        hit = next((f for f in state["fail"] if f[0] in line), None)
        if hit:
            state["fail"].remove(hit)
        self.save(state)
        if hit and hit[1] == "network":
            raise urllib.error.URLError(f"no route, {TOKEN}")
        if hit and hit[1] != "lost":
            raise error(req.full_url, hit[1], f"not with {TOKEN}")
        body = json.loads(req.data) if req.data else None
        got = self.answer(req.full_url, url, body)
        if hit:
            raise urllib.error.URLError("the connection was reset")
        return Resp(json.dumps(got).encode() if got is not None else b"")

    def answer(self, full, url, body):
        state = self.load()
        query = parse_qs(url.query)
        path = (
            url.path.removeprefix("/rest/api/3") if hasattr("", "removeprefix") else url.path[11:]
        )
        if path == "/mypermissions":
            names = query["permissions"][0].split(",")
            have = {n: {"havePermission": n in state["rights"]} for n in names}
            return {"permissions": have}
        found = re.fullmatch(r"/issue/([^/]+)(/transitions|/comment)?", path)
        assert found, path
        issue = state["issues"].get(found[1])
        if issue is None or "BROWSE_PROJECTS" not in state["rights"]:
            raise error(full, 404, "Issue does not exist or you do not have permission to see it.")
        if found[2] is None:
            assert body is None
            return {"key": issue["key"], "fields": issue["fields"]}
        if found[2] == "/transitions":
            names = ["Backlog", "Selected for Development", "In Progress", "On Hold", "Done"]
            steps = [
                {"id": str(11 + n), "name": f"go {n}", "to": {"name": s}}
                for n, s in enumerate(names)
                if s not in state["off"]
            ]
            if body is None:
                return {"transitions": steps}
            assert set(body) == {"transition"} and set(body["transition"]) == {"id"}
            step = next(s for s in steps if s["id"] == body["transition"]["id"])
            issue["fields"]["status"]["name"] = step["to"]["name"]
            state["moved"] = state.get("moved", 0) + 1
            self.save(state)
            return None
        if body is None:
            start, size = int(query["startAt"][0]), int(query["maxResults"][0])
            part = issue["comments"][start : start + size]
            return {"comments": part, "total": len(issue["comments"]), "startAt": start}
        assert set(body) == {"body"}
        issue["comments"].append(body)
        self.save(state)
        return {"id": "1"}


def error(url, code, message):
    raw = json.dumps({"errorMessages": [message]}).encode()
    return urllib.error.HTTPError(url, code, "x", {}, io.BytesIO(raw))


def text_of(doc) -> str:
    return "\n".join("".join(t["text"] for t in p["content"]) for p in doc["content"])


@pytest.fixture
def server(tmp_path):
    server = Server(tmp_path / "server.json")
    server.issue()
    return server


@pytest.fixture
def tickets(server):
    return tr.Tickets(ADDRESS, ACCOUNT, TOKEN, server)


@pytest.mark.parametrize(
    "address",
    [
        "http://acme.atlassian.net",
        "https://acme.atlassian.net.evil.example",
        "https://evilatlassian.net",
        "https://atlassian.net",
        "https://me@acme.atlassian.net",
        "https://me:pw@acme.atlassian.net",
        "https://evil.example/@acme.atlassian.net",
        "https://acme.atlassian.net:8443",
        "https://acme.atlassian.net/other",
        "https://evil.example#.atlassian.net",
        "https://evil.example?.atlassian.net",
        "https://acme.atlassian.net\n",
        "https://evil.example\\.atlassian.net",
        "",
        None,
        7,
    ],
)
def test_the_token_goes_to_no_other_address(server, address):
    with pytest.raises(tr.AddressError) as why:
        tr.Tickets(address, ACCOUNT, TOKEN, server)
    assert TOKEN not in str(why.value) and server.calls() == []


def test_a_redirect_ends_the_call(tmp_path):
    """The second host never hears of the call, with or without the token."""
    asked = []

    class Two(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            self.send_response(302)
            self.send_header("Location", "/second")
            self.end_headers()

        def log_message(self, *a):
            pass

    with http.server.HTTPServer(("127.0.0.1", 0), Two) as local:
        threading.Thread(target=local.serve_forever, daemon=True).start()
        with pytest.raises(urllib.error.HTTPError):
            tr.opener()(
                urllib.request.Request(f"http://127.0.0.1:{local.server_port}/first"), timeout=5
            )
        local.shutdown()
    assert asked == ["/first"]


def test_a_redirect_counts_as_refused(server, tickets):
    server.change(fail=[["GET", 302]])
    with pytest.raises(tr.AccessError) as why:
        tickets.read(KEY)
    assert why.value.gap == "refused"


@pytest.mark.parametrize(
    ("status", "gap"),
    [
        (401, "refused"),
        (403, "refused"),
        (429, "unreachable"),
        (500, "unreachable"),
        (503, "unreachable"),
        ("network", "unreachable"),
    ],
)
def test_an_error_names_its_gap_and_never_the_token(server, tickets, status, gap):
    for call in (
        lambda: tickets.read(KEY),
        lambda: tickets.move(KEY, "on_hold", "14"),
        lambda: tickets.comment(KEY, ["x"]),
        lambda: tickets.commented(KEY, "x"),
        lambda: tickets.step(KEY, "On Hold"),
        lambda: tickets.may("PROJ", tr.READ),
    ):
        server.change(fail=[["", status]])
        with pytest.raises(tr.AccessError) as why:
            call()
        chain = [why.value, why.value.__cause__, why.value.__context__]
        assert why.value.gap == gap
        assert TOKEN not in repr(why.value) + str(why.value)
        assert why.value.__suppress_context__ or chain[2] is None
    assert server.moves() == 0


def test_a_missing_ticket_is_gone_only_where_reading_is_allowed(server, tickets):
    with pytest.raises(tr.GoneError):
        tickets.read("PROJ-99")
    server.change(rights=[])  # what an access that ran out may look like
    with pytest.raises(tr.AccessError) as why:
        tickets.read(KEY)
    assert why.value.gap == "refused"


@pytest.mark.parametrize("status", [401, 404, 429, 500, "network"])
def test_a_missing_ticket_is_not_gone_while_the_rights_are_not_read(server, tickets, status):
    server.change(fail=[["/mypermissions", status]])
    with pytest.raises(tr.AccessError):
        tickets.read("PROJ-99")


def test_a_ticket_under_another_key_is_not_this_one(server, tickets):
    state = server.load()
    state["issues"][KEY]["key"] = "OTHER-1"  # moved into another project
    server.save(state)
    with pytest.raises(tr.GoneError):
        tickets.read(KEY)


@pytest.mark.parametrize("key", ["PROJ-1/../2", "PROJ-1?x=1", "PROJ", "", "PROJ-1\n", None])
def test_a_key_that_is_none_leaves_no_call(server, tickets, key):
    for call in (tickets.read, lambda k: tickets.comment(k, ["x"])):
        with pytest.raises(tr.GoneError):
            call(key)
    assert server.calls() == []


def test_a_step_is_found_by_where_it_leads(server, tickets):
    assert tickets.step(KEY, "on hold") == "14"
    assert tickets.step(KEY, "Nowhere") is None
    tickets.move(KEY, "on_hold", "14")
    assert server.status() == "On Hold"


@pytest.mark.parametrize(
    "state", ["in_progress", "in_review", "in_test", "done", "", None, "gone"]
)
def test_no_other_target_leaves_the_helper(server, tickets, state):
    with pytest.raises(tr.TargetError):
        tickets.move(KEY, state, "13")
    assert server.calls() == []


def test_a_step_the_system_turns_down_is_no_outage(server, tickets):
    server.change(fail=[["POST", 400]])
    with pytest.raises(tr.TurnedDownError) as why:
        tickets.move(KEY, "on_hold", "14")
    assert TOKEN not in str(why.value)


def test_nothing_but_a_move_and_a_comment_can_be_written(server, tickets):
    """No way to delete a ticket or to change a field."""
    tickets.read(KEY)
    tickets.may("PROJ", tr.READ, *tr.WRITE)
    tickets.move(KEY, "backlog", tickets.step(KEY, "Backlog"))
    tickets.comment(KEY, ["x"])
    tickets.commented(KEY, "x")
    written = [c for c in server.calls() if not c.startswith("GET ")]
    issue = f"POST /rest/api/3/issue/{KEY}"
    assert written == [f"{issue}/transitions", f"{issue}/comment"]
    source = Path(tr.__file__).read_text()
    assert "PUT" not in source and "DELETE" not in source and "PATCH" not in source


def test_a_comment_addresses_nobody_and_formats_nothing(server, tickets):
    lines = ["[~accountid:123] @all *bold* {code}x{code} [a|https://evil.example]", "", "second"]
    tickets.comment(KEY, lines)
    [comment] = server.load()["issues"][KEY]["comments"]
    assert comment["body"]["type"] == "doc" and comment["body"]["version"] == 1
    assert [p["type"] for p in comment["body"]["content"]] == ["paragraph"] * 2
    for part in comment["body"]["content"]:
        assert part["content"] == [{"type": "text", "text": part["content"][0]["text"]}]
    assert server.comments() == [f"{lines[0]}\nsecond"]


def test_an_own_comment_is_found_on_a_late_page(server, tickets):
    tickets.comment(KEY, ["about entry-7"])
    for n in range(tr.PAGE + 5):
        tickets.comment(KEY, [f"talk {n}"])
    assert tickets.commented(KEY, "entry-7") and not tickets.commented(KEY, "entry-8")
    state = server.load()
    state["issues"][KEY]["comments"].reverse()
    server.save(state)
    assert tickets.commented(KEY, "entry-7")


def test_the_token_shows_in_no_text_of_the_object(tickets):
    assert TOKEN not in repr(tickets) + str(tickets)

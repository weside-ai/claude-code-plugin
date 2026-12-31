#!/usr/bin/env python3
"""The ticketing system written to directly, with a token: `Tickets`. Its one user is
`command_center/crew_wishes.py`; a session moves tickets through its own ticketing tool
(`ticket_adapter.py`), never through this.

Jira Cloud. It reads a ticket, moves it and comments on it, and reads the access's own permissions.
There is no call that deletes a ticket or changes a field, and `move` takes no target but `TARGETS`.

- **The token goes to one place.** `address` is https, a host below `HOST` and nothing else: no user,
  no port, no path. It is checked before the token is put anywhere, and a redirect ends the call.
- **No error holds it.** Every error text passes `ticket_fetch`'s scrubbing, and no exception keeps the one
  it came from.
- **What an error says of the wish.** `AccessError`: nothing, the access or the way is not there
  now; `gap` is `refused` (401, 403, a redirect, a right that is missing) or `unreachable` (no
  answer, 429, 5xx, any answer that cannot be read). `GoneError`: there is no such ticket.
  `TurnedDownError`: the system takes this write not at all.
- **A 404 is not yet a missing ticket.** The system answers an access that ran out the same way. So
  the own permissions are read first, and the ticket is gone only where reading the project is allowed.
- **A comment is plain text**: one paragraph a line, no mark, no mention, no link.
"""

from __future__ import annotations

import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "command_center"))
import ticket_fetch as tf  # noqa: E402

HOST = ".atlassian.net"
ADDRESS = re.compile(r"https://(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+atlassian\.net/?")
KEY = re.compile(r"([A-Z][A-Z0-9_]*)-[0-9]+")
API = "/rest/api/3"
TARGETS = ("on_hold", "backlog", "selected")
READ = "BROWSE_PROJECTS"
WRITE = ("TRANSITION_ISSUES", "ADD_COMMENTS")
TIMEOUT_S = 30
PAGE, PAGES = 100, 50


class AddressError(Exception):
    """The address may not get the token; the message does not repeat it."""


class TargetError(Exception):
    """A move to a state nobody may ask for here."""


class AccessError(Exception):
    """The ticketing system takes no call now; `gap` says which way (module docstring)."""

    def __init__(self, gap: str, line: str):
        super().__init__(line)
        self.gap = gap


class GoneError(Exception):
    """No ticket of this key."""


class TurnedDownError(Exception):
    """A write the system does not take."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None  # urllib then raises the redirect as an error


def opener():
    return urllib.request.build_opener(_NoRedirect).open


def address_of(value) -> str:
    """The address without its last slash, or `AddressError`."""
    if not isinstance(value, str) or not ADDRESS.fullmatch(value):
        raise AddressError(f"the address is not https with a host that ends in {HOST}")
    return value.rstrip("/")


def _paragraphs(lines: list) -> dict:
    parts = [
        {"type": "paragraph", "content": [{"type": "text", "text": line}]}
        for line in lines
        if line
    ]
    return {"type": "doc", "version": 1, "content": parts}


class Tickets:
    def __init__(self, address: str, account: str, token: str, open_=None, timeout=TIMEOUT_S):
        self.base = address_of(address)
        self._auth = tf.auth_header(account, token)
        self._secrets = tf.secrets_of(account, token)
        self._open, self._timeout = open_ or opener(), timeout
        self.answered = False  # whether any call was answered with a success

    def _call(self, path: str, query: dict | None = None, body: dict | None = None):
        url = f"{self.base}{API}{path}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        try:
            raw = tf.answer(
                tf.request(url, self._auth, body), self._open, self._timeout, self._secrets
            )
        except tf.FetchError as exc:
            raise self._error(exc, writes=body is not None) from None
        self.answered = True
        if body is not None:
            return None
        try:
            doc = json.loads(raw.decode("utf-8"))
        except ValueError:
            doc = None
        if not isinstance(doc, dict):
            raise AccessError("unreachable", "the answer is no JSON object")
        return doc

    @staticmethod
    def _error(exc: tf.FetchError, writes: bool) -> Exception:
        status = exc.status or 0
        if status == 404:
            return GoneError(exc.line)
        if status in (401, 403) or 300 <= status < 400:
            return AccessError("refused", exc.line)
        if writes and status in (400, 422):
            return TurnedDownError(exc.line)
        return AccessError("unreachable", exc.line)

    def _ticket(self, key, path: str = "", query: dict | None = None, body: dict | None = None):
        """A call at one ticket; `GoneError` only where the project may be read."""
        found = KEY.fullmatch(key) if isinstance(key, str) else None
        if not found:
            raise GoneError("no key of a ticket")
        try:
            return self._call(f"/issue/{key}{path}", query, body)
        except GoneError as exc:
            if not self.may(found.group(1), READ):
                raise AccessError("refused", "the project cannot be read") from None
            raise GoneError(str(exc)) from None

    # reading

    def may(self, project: str | None, *rights: str) -> bool:
        """Whether the access has each of `rights` in the project (anywhere without one)."""
        query = {"permissions": ",".join(rights)}
        if project:
            query["projectKey"] = project
        try:
            have = self._call("/mypermissions", query).get("permissions")
        except GoneError:  # no project this access knows of
            return False
        if not isinstance(have, dict):
            raise AccessError("unreachable", "the answer names no permissions")
        return all(
            isinstance(have.get(r), dict) and have[r].get("havePermission") is True for r in rights
        )

    def read(self, key: str) -> dict:
        """The ticket as `ticket_snapshot.records` takes it."""
        issue = self._ticket(key, query={"fields": ",".join(tf.FIELDS)})
        if issue.get("key") != key:  # it went into another project and has another key now
            raise GoneError("the ticket has another key now")
        fields = issue.get("fields")
        status = fields.get("status") if isinstance(fields, dict) else None
        if not isinstance(status, dict) or not isinstance(status.get("name"), str):
            raise AccessError("unreachable", "the answer names no status")
        return issue

    def step(self, key: str, status: str) -> str | None:
        """The id of the step that leads to `status` from where the ticket stands, None without one."""
        steps = self._ticket(key, "/transitions").get("transitions")
        if not isinstance(steps, list):
            raise AccessError("unreachable", "the answer lists no steps")
        want = status.strip().casefold()
        for s in steps:
            to = s.get("to") if isinstance(s, dict) else None
            name = to.get("name") if isinstance(to, dict) else None
            if isinstance(name, str) and name.strip().casefold() == want:
                return str(s["id"])
        return None

    def commented(self, key: str, mark: str) -> bool:
        """Whether a comment of the ticket holds `mark`."""
        start = 0
        for _ in range(PAGES):
            query = {"startAt": start, "maxResults": PAGE, "orderBy": "-created"}
            doc = self._ticket(key, "/comment", query)
            found = doc.get("comments")
            if not isinstance(found, list):
                raise AccessError("unreachable", "the answer lists no comments")
            if any(mark in json.dumps(c.get("body")) for c in found if isinstance(c, dict)):
                return True
            start += len(found)
            total = doc.get("total")
            if not found or not isinstance(total, int) or start >= total:
                return False
        return False

    # writing

    def move(self, key: str, target: str, step: str) -> None:
        """Take the step `step` (from `step`), which leads to the board state `target`."""
        if target not in TARGETS:
            raise TargetError("only on_hold, backlog and selected are moved to from here")
        self._ticket(key, "/transitions", body={"transition": {"id": step}})

    def comment(self, key: str, lines: list) -> None:
        self._ticket(key, "/comment", body={"body": _paragraphs(lines)})

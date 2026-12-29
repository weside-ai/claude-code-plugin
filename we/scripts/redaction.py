"""Credential-shaped strings, IBANs and e-mail addresses become a marker before text leaves its source.

The one list of patterns: `store_conversation_hook.py` redacts a turn before it reaches the
companion's memory, `command_center/crewd.py` every free text before the web view renders it.
Best effort: the patterns cover the common provider formats, not every secret.
"""

from __future__ import annotations

import re

# Characters a reader does not see (controls, zero-width, direction marks, variation selectors,
# tags). One inside a key must not hide it, and text without a match keeps them.
INVISIBLE = re.compile(
    "[\\x00-\\x08\\x0e-\\x1f\\x7f-\\x9f\\u00ad\\u034f\\u061c\\u180e\\u200b-\\u200f"
    "\\u202a-\\u202e\\u2060-\\u206f\\ufe00-\\ufe0f\\ufeff\\U000e0000-\\U000e007f]"
)

# A value that only names where the secret is: `<token>`, `$TOKEN`, `${…}`, `{{…}}`, `***`, a path
# or a read of the environment. It has to be the whole value: `$ABC!x9` is a password.
_PLACEHOLDER = (
    r"(?:<[A-Za-z0-9_. -]*>"
    r"|\$[A-Z_][A-Z0-9_]*"
    r"|\$\{[^}\s\"']{0,200}\}"
    r"|\$?\{\{[^{}\n]{0,200}\}\}"
    r"|\*{3,}"
    r"|(?:~|\.{1,2})/[A-Za-z0-9._/-]*"
    r"|/(?:home|Users|etc|var|usr|opt|run|tmp|mnt|srv|root|app|data|secrets)/[A-Za-z0-9._/-]*"
    r"|/(?:[a-z0-9._-]+/)+[a-z0-9._-]*"
    r"|(?:os\.environ|os\.getenv|process\.env|secrets)(?:\.[A-Za-z_]\w*)*(?:[\[(][^\s\"']*)?)"
)
# what may follow a placeholder that is the whole value
_VALUE_END = r"(?=[.,;:!?)\]}`]*(?:[\s\"'\\]|$))"

# IBAN length by country (IBAN registry)
_IBAN_LENGTHS = {
    entry[:2]: int(entry[2:])
    for entry in [
        "AD24",
        "AE23",
        "AL28",
        "AT20",
        "AZ28",
        "BA20",
        "BE16",
        "BG22",
        "BH22",
        "BI27",
        "BR29",
        "BY28",
        "CH21",
        "CR22",
        "CY28",
        "CZ24",
        "DE22",
        "DJ27",
        "DK18",
        "DO28",
        "EE20",
        "EG29",
        "ES24",
        "FI18",
        "FK18",
        "FO18",
        "FR27",
        "GB22",
        "GE22",
        "GI23",
        "GL18",
        "GR27",
        "GT28",
        "HN28",
        "HR21",
        "HU28",
        "IE22",
        "IL23",
        "IQ23",
        "IS26",
        "IT27",
        "JO30",
        "KW30",
        "KZ20",
        "LB28",
        "LC32",
        "LI21",
        "LT20",
        "LU20",
        "LV21",
        "LY25",
        "MC27",
        "MD24",
        "ME22",
        "MK19",
        "MN20",
        "MR27",
        "MT31",
        "MU30",
        "NI28",
        "NL18",
        "NO15",
        "OM23",
        "PK24",
        "PL28",
        "PS29",
        "PT25",
        "QA29",
        "RO24",
        "RS22",
        "RU33",
        "SA24",
        "SC31",
        "SD18",
        "SE24",
        "SI19",
        "SK24",
        "SM27",
        "SO23",
        "ST25",
        "SV28",
        "TL23",
        "TN24",
        "TR26",
        "UA29",
        "VA22",
        "VG24",
        "XK20",
        "YE30",
    ]
}


class _Checked:
    """A pattern whose hit also has to pass `valid`; the part of `re.Pattern` used here."""

    def __init__(self, regex: str, valid):
        self.regex, self.valid = re.compile(regex), valid
        self.pattern = regex

    def finditer(self, text: str):
        at = 0
        while match := self.regex.search(text, at):
            if self.valid(match.group()):
                yield match
                at = match.end()
            else:
                at = match.start() + 1  # a real one may begin inside a rejected one

    def search(self, text: str):
        return next(self.finditer(text), None)


def _mod97(iban: str) -> bool:
    plain = "".join(iban.split())
    return int("".join(str(int(char, 36)) for char in plain[4:] + plain[:4])) % 97 == 1


# one branch per length, so a hit never takes the word after the number
_IBAN = (
    r"(?<![A-Za-z0-9])(?i:"
    + "|".join(
        "(?:{})[0-9]{{2}}(?:[ \\u00a0]?[A-Za-z0-9]){{{}}}".format(
            "|".join(c for c, n in _IBAN_LENGTHS.items() if n == length), length - 4
        )
        for length in sorted(set(_IBAN_LENGTHS.values()))
    )
    + r")(?![A-Za-z0-9])"
)

KINDS = (
    (
        "a private key",
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    ),
    ("a private key", re.compile(r"AGE-SECRET-KEY-1[0-9A-Z]{20,}")),
    (
        # `scheme://name:password@host`, the name optional; only the password goes. Before the
        # assignment and e-mail patterns, which would take a part of it or the host with it.
        # A port (`host:8080/…`) is no password; the length bound keeps it linear.
        "a password, secret, token or key",
        re.compile(
            r"(?<![A-Za-z0-9+.-])[A-Za-z][A-Za-z0-9+.-]{0,30}://[^\s/:@\"']{0,256}:"
            rf"(?!{_PLACEHOLDER}@)"
            r"(?P<hide>[^\s\"'/]{1,256}(?=@)|(?![0-9]{1,5}[/?#])[^\s\"']{1,256}(?=@))"
        ),
    ),
    # `sk-…` keys, `sk-ant-…` and `sk-proj-…` included
    ("an API key", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}")),
    # GitHub: ghp_, gho_, ghs_ (the gh shim's installation tokens), ghu_, ghr_, and fine-grained PATs
    ("a GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}")),
    ("a GitHub token", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}")),
    ("an access token", re.compile(r"\bsbp_[A-Za-z0-9]{20,}")),
    ("a Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("an AWS key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("a Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("a JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    # a token-shaped rest (RFC 6750 token68), so prose like "Bearer authentication" stays
    ("a bearer token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]{16,}=*")),
    # HTTP Basic credentials (base64 of user:token, at least one digit, + or /), so "Basic setup" stays
    (
        "basic credentials",
        re.compile(r"(?i)\bBasic\s+(?=[A-Za-z0-9+/]*[0-9+/])[A-Za-z0-9+/]{16,}=*"),
    ),
    # Stripe secret and restricted keys (`pk_` is public) and webhook signing secrets
    ("an API key", re.compile(r"\b[sr]k_(?:live|test)_[A-Za-z0-9]{16,}")),
    ("a webhook secret", re.compile(r"\bwhsec_[A-Za-z0-9+/]{24,}=*")),
    ("an API key", re.compile(r"\bsb_secret_[A-Za-z0-9_-]{20,}")),
    ("a client secret", re.compile(r"\bGOCSPX-[A-Za-z0-9_-]{20,}")),
    # Perplexity, Groq, xAI, PostHog personal keys
    ("an API key", re.compile(r"\b(?:pplx-|gsk_|xai-|phx_)[A-Za-z0-9]{30,}")),
    # no `_` in the rest, so `npm_config_…` and `hf_hub_download` stay
    ("an access token", re.compile(r"\bnpm_[A-Za-z0-9]{30,}")),
    ("an access token", re.compile(r"\bhf_[A-Za-z0-9]{30,}")),
    # Sentry: organisation (`sntrys_`) and user (`sntryu_`) tokens
    ("an access token", re.compile(r"\bsntry[su]_[A-Za-z0-9+/_=-]{30,}")),
    # GitLab: personal, deploy, runner, trigger, CI job, feed, agent and OAuth secrets
    (
        "an access token",
        re.compile(r"\bgl(?:pat|dt|rt|ptt|cbt|ft|agent|soat|oas)-[A-Za-z0-9_-]{20,}"),
    ),
    # Telegram: bot id, then a secret that begins with `AA`; also inside `…/bot<token>/…`
    ("a bot token", re.compile(r"(?<![0-9])[0-9]{6,12}:AA[A-Za-z0-9_-]{32,}")),
    (
        # `NAME=value`, `name: value` and `"name": "value"`. `…_KEY` counts in capitals only:
        # `cache_key` and `primary_key` name no secret. The lookbehind keeps it linear.
        "a password, secret, token or key",
        re.compile(
            r"(?<![A-Za-z0-9_-])"
            r"(?:(?i:[A-Za-z0-9_-]*(?:password|passwd|passwort|kennwort|passphrase|pwd"
            r"|secret|token|api[_-]?key"
            r"|(?:secret|access|private)[_-]key))|[A-Z0-9_-]*[_-]KEY)"
            r"(?:\\{0,3}[\"'])?\s*[:=]\s*(?:\\{0,3}[\"'])?"
            rf"(?!{_PLACEHOLDER}{_VALUE_END})[^\s\"']{{12,}}"
        ),
    ),
    ("an IBAN", _Checked(_IBAN, _mod97)),
    (
        "an e-mail address",
        re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    ),
)
PATTERNS = tuple(pattern for _kind, pattern in KINDS)


def _span(match: re.Match) -> tuple[int, int]:
    """What of a match is replaced: its group `hide`, else all of it."""
    return match.span("hide" if "hide" in match.re.groupindex else 0)


def _replace(pattern, marker: str, text: str) -> tuple[str, int]:
    """`text` with the hits of `pattern` replaced, and their number; then once more as if
    `INVISIBLE` characters were not there."""
    parts, done = [], 0
    for match in pattern.finditer(text):
        start, end = _span(match)
        parts += [text[done:start], marker]
        done = end
    text, hits = "".join(parts) + text[done:], len(parts) // 2
    if not INVISIBLE.search(text):
        return text, hits
    at = [i for i, char in enumerate(text) if not INVISIBLE.match(char)]
    parts, done = [], 0
    for match in pattern.finditer("".join(text[i] for i in at)):
        start, end = _span(match)
        parts += [text[done : at[start]], marker]
        done = at[end - 1] + 1
    return "".join(parts) + text[done:], hits + len(parts) // 2


def redact(text: str, marker: str = "[REDACTED]") -> str:
    """`text` with every match of `PATTERNS` replaced by `marker`."""
    for pattern in PATTERNS:
        text, _hits = _replace(pattern, marker, text)
    return text


def redacted_kinds(text: str) -> list[str]:
    """What `redact` finds in `text`, by kind and never by its words."""
    found = []
    for kind, pattern in KINDS:
        text, hits = _replace(pattern, "[REDACTED]", text)
        if hits and kind not in found:
            found.append(kind)
    return found

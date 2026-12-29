"""One redaction, two paths: every pattern of `redaction.PATTERNS` holds in the conversation hook
and in the web view (`command_center/crewd.py`)."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "command_center"))
sys.path.insert(0, str(HERE.parent / "hooks"))
import crewd  # noqa: E402
import redaction  # noqa: E402
import store_conversation_hook as hook  # noqa: E402

# one sample per pattern, in the order of PATTERNS (the count check below binds the two)
SAMPLES = [
    "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n-----END OPENSSH PRIVATE KEY-----",
    "AGE-SECRET-KEY-1" + "Q" * 40,
    "postgresql://app:" + "Zz9!" * 4 + "@postgres:5432/db",
    "sk-ant-" + "b" * 40,
    "ghs_" + "c" * 36,
    "github_pat_" + "d" * 40,
    "sbp_" + "e" * 40,
    "xoxb-" + "1" * 20,
    "AKIA" + "F" * 16,
    "AIza" + "g" * 35,
    "eyJ" + "g" * 20 + "." + "h" * 20 + "." + "i" * 20,
    "Bearer " + "t" * 30,
    "Basic Ym90QGV4YW1wbGUuY29tOnRvay0x",
    "sk_" + "live_" + "j" * 24,
    "wh" + "sec_" + "k" * 32,
    "sb_" + "secret_" + "l" * 31,
    "GOC" + "SPX-" + "m" * 28,
    "pp" + "lx-" + "s" * 40,
    "npm" + "_" + "n" * 36,
    "h" + "f_" + "o" * 34,
    "snt" + "rys_" + "p" * 60,
    "gl" + "pat-" + "q" * 20,
    "123456789" + ":" + "AA" + "r" * 33,
    "password=hunter2hunter2xyz",
    None,  # the IBAN, filled in below
    "someone@example.org",
]
MORE = [
    "sk-" + "a" * 32,
    "ghp_" + "c" * 36,
    "gho_" + "c" * 36,
    "ghu_" + "c" * 36,
    "ghr_" + "c" * 36,
    "sk_" + "test_" + "j" * 24,
    "rk_" + "live_" + "j" * 24,
    "rk_" + "test_" + "j" * 24,
    "snt" + "ryu_" + "p" * 64,
    "gl" + "dt-" + "q" * 20,
    "gs" + "k_" + "s" * 40,
    "xa" + "i-" + "s" * 40,
    "ph" + "x_" + "s" * 40,
]


def iban(country: str, account: str, off: int = 0) -> str:
    """An invented IBAN with its check digits; `off` makes them wrong."""
    digits = "".join(str(int(c, 36)) for c in account + country + "00")
    return f"{country}{(98 - int(digits) % 97 + off) % 100:02d}{account}"


def grouped(number: str) -> str:
    return " ".join(number[i : i + 4] for i in range(0, len(number), 4))


SAMPLES[SAMPLES.index(None)] = iban("DE", "123456780000012345")
IBANS = [
    form
    for number in (
        iban("DE", "123456780000012345"),
        iban("GB", "ABCD12345612345678"),
        iban("NO", "12345678901"),
        iban("MT", "ABCD12345000000000000012345"),
    )
    for form in (number, number.lower(), grouped(number), grouped(number.lower()))
]
WRONG_IBAN = iban("DE", "123456780000012345", off=1)

VALUE = "Zz9" * 8
ASSIGNED = [
    "STRIPE_API_" + "KEY=" + VALUE,
    "SERVICE_ROLE_" + "KEY=" + VALUE,
    "CLIENT_" + "SECRET=" + VALUE,
    "BOT_" + "TOKEN: " + VALUE,
    "export DB_" + "PASSWORD='" + VALUE + "'",
    '{"api_' + 'key": "' + VALUE + '"}',
    '{"client_' + 'secret":"' + VALUE + '"}',
    '{\\"access_' + 'token\\": \\"' + VALUE + '\\"}',
    "aws_secret_access_" + "key = " + VALUE,
    "pass" + "word=$ABC!" + VALUE,
    "API_" + "KEY=/abc/" + VALUE,
    "Pass" + "wort: " + VALUE,
    "Kenn" + "wort=" + VALUE,
    "DB_" + "PWD=" + VALUE,
    "pass" + "phrase: " + VALUE,
    "COMMIT_" + "TOKEN=" + "0123456789abcdef" * 2 + "01234567",
]

UNTOUCHED = [
    "0123456789abcdef" * 2 + "01234567",
    '{"question": {"head": "' + "0123456789abcdef" * 2 + "01234567" + '"}}',
    "Set the API_KEY setting before the start.",
    "STRIPE_SECRET_KEY: the key of the account",
    "API_KEY=<token> and TOKEN=$TOKEN",
    "password: <your-password>",
    "CLIENT_SECRET=$CLIENT_SECRET_VALUE",
    "GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}",
    "SSH_PRIVATE_KEY=~/.ssh/id_ed25519",
    "DEPLOY_KEY=/home/user/.ssh/id_ed25519",
    "cache_key=board:questions:open, primary_key: member_identifier",
    "see we/scripts/redaction.py and ABC-1234",
    "npm_config_registry, hf_hub_download, task_live_" + "j" * 24,
    "https://host:8080/pfad and postgres://localhost:5432/db",
    "http://host:8080/node_modules/@scope/pkg",
    "redis://$USER:$PASSWORD@host",
    "postgresql://app:<password>@db:5432/x",
    "PWD=/home/user/Projects/App",
    "password: ${DB_PASSWORD}, token: os.environ.get(",
    WRONG_IBAN,
    grouped(WRONG_IBAN),
    iban("DE", "1234567800000123"),  # check digits fit, the length for the country does not
    iban("ZZ", "123456780000012345"),  # no such country
    "de" + "0123456789abcdef" * 2 + "012345",
    "a family \U0001f468\u200d\U0001f469 and a soft\u00adhyphen",
]

HIDDEN = ["\x00", "\u200b", "\u200d", "\u2060", "\ufeff", "\u00ad"]


@pytest.mark.parametrize("sample", SAMPLES[14:23] + MORE[5:] + ASSIGNED)
def test_a_secret_shape_is_replaced(sample):
    out = redaction.redact(f"value {sample} end")
    assert "[REDACTED]" in out and sample[-20:-4] not in out, out


@pytest.mark.parametrize("char", HIDDEN)
def test_an_invisible_character_does_not_hide_a_key(char):
    key = "gh" + "p_" + "c" * 36
    for split in (key[:2] + char + key[2:], key[:20] + char + key[20:]):
        assert redaction.redact(f"a{char} {split} b{char}") == f"a{char} [REDACTED] b{char}"
        assert redaction.redacted_kinds(split) == ["a GitHub token"]
    # and one that stands before a key does not glue it to the word before
    assert redaction.redact(f"x{char}{key}") == f"x{char}[REDACTED]"


@pytest.mark.parametrize("text", UNTOUCHED)
def test_text_without_a_secret_is_untouched(text):
    assert redaction.redact(text) == text


@pytest.mark.parametrize(
    "unit",
    [
        "a.",
        "token ",
        "A_KEY",
        "x-token-",
        "1",
        "npm_",
        "a\u200b.",
        "de12 ",
        "no1234",
        "a://a:",
        "password=$A.",
        "a://:",
        "secret" + " " * 50,
    ],
)
def test_long_input_stays_linear(unit):
    text = unit * (200_000 // len(unit))
    start = time.perf_counter()
    redaction.redact(text)
    assert time.perf_counter() - start < 5


PW = "p4ss!" + "#w/rd" * 2


@pytest.mark.parametrize(
    "before, secret, after",
    [
        ("postgresql://app:", "Zz9" * 8, "@postgres:5432/db"),
        ("redis://:", "Zz9" * 8, "@redis:6379"),
        ("DATABASE_URL=postgres://app:", PW, "@db.example.com:5432/db"),
        ("amqp://u:", "a@b" + "c!d", "@rabbit/v"),
        ("https://u:", "x1", "@host"),
    ],
)
def test_only_the_password_of_a_connection_address_goes(before, secret, after):
    assert redaction.redact(before + secret + after) == before + "[REDACTED]" + after


@pytest.mark.parametrize("number", IBANS)
def test_an_iban_is_replaced_and_the_words_around_it_stay(number):
    assert redaction.redact(f"pay {number} today") == "pay [REDACTED] today"
    assert redaction.redacted_kinds(number) == ["an IBAN"]


def test_every_pattern_has_a_sample():
    assert len(SAMPLES) == len(redaction.PATTERNS)
    for pattern, sample in zip(redaction.PATTERNS, SAMPLES):
        assert pattern.search(sample), pattern.pattern


# the patterns the hook gained with the shared list; the older ones stay in its own `RedactTest`
HOOK_NEW = [
    "ghs_" + "c" * 36,
    "gho_" + "c" * 36,
    "ghu_" + "c" * 36,
    "ghr_" + "c" * 36,
    "xoxb-" + "1" * 20,
    "AGE-SECRET-KEY-1" + "Q" * 40,
    "AIza" + "g" * 35,
    "Bearer " + "t" * 30,
    "someone@example.org",
]


def test_the_hook_redacts_the_patterns_it_gained():
    for s in HOOK_NEW:
        assert s not in hook.redact(f"value {s} end"), s
        assert "[REDACTED]" in hook.redact(f"value {s} end"), s


def test_the_web_view_redacts_every_sample():
    for s in SAMPLES + MORE:
        out = crewd.clean(f"value {s} end")
        assert s not in out and "[redacted]" in out, s


def test_ordinary_text_is_untouched():
    text = "Der Backfill hat 9799 Zeilen gefüllt, sha256 f93e8c0c3310 stimmt."
    assert crewd.clean(text) == text


def test_bearer_prose_stays_and_a_bearer_token_goes():
    for prose in (
        "The API uses Bearer authentication for every call.",
        "Send a bearer token in the header.",
        "Authorization: Bearer <token>",
        # 16+ letters with no digit, + or /: the Basic pattern's lookahead keeps prose
        "Basic AuthenticationSchemes are described below.",
    ):
        assert redaction.redact(prose) == prose, prose
    token = "Bearer eyJhbGciOi.abcDEF123456789_-xyz=="
    assert redaction.redact(f"Authorization: {token} end") == "Authorization: [REDACTED] end"

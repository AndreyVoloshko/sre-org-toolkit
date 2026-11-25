"""PNR and personal-data redaction. Runs on every text field before a write, and on read output.

Matches are replaced with `[REDACTED:<kind>]`. Rally FormattedIDs, ServiceNow numbers and
existing labels are protected so they are never caught. Patterns are a starting point to agree
with security; the corpus in tests/fixtures/redaction_corpus.json pins their behaviour.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any, Callable, Iterable, Iterator

Span = tuple[int, int]
Finder = Callable[[str], Iterator[Span]]

KIND_ORDER = ("pnr", "name", "email", "phone", "ticket", "card", "docs", "token")
KIND_LABELS = {"pnr": "PNR"}

# Keys whose string values are identifiers or enumerations, not free text.
STRUCTURAL_KEYS = frozenset({
    "_ref", "id", "type", "op", "kind", "state", "url", "target", "target_ref", "type_path",
    "iteration", "service", "tags", "parent", "owner", "field", "project", "workspace",
    "status", "created_at", "expires_at", "ts", "plan", "prefix",
})

SNOW_PREFIXES = ("SCTASK", "RITM", "TASK", "INC", "PRB", "CHG", "REQ")


def _structural(key: str | None, skip_keys: frozenset[str]) -> bool:
    """Identifier fields are never redacted: listed keys, and any Rally reference (*_ref, *_refs)."""
    return key is not None and (key in skip_keys or key.endswith(("_ref", "_refs")))

LABEL_RE = re.compile(r"\[REDACTED:[A-Za-z0-9_-]+\]")

# --------------------------------------------------------------------------- tokens

_TOKEN_PATTERNS = [
    (re.compile(r"(?i:\bbearer)\s+([A-Za-z0-9._~+/=-]{16,})"), 1),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}"), 0),
    (re.compile(r"(?<![A-Za-z0-9])_[A-Za-z0-9]{30,}(?![A-Za-z0-9])"), 0),
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})\b"), 0),
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), 0),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"), 0),
]
_ASSIGNMENT = re.compile(
    r"(?i:\b(?:api[_-]?key|secret|client[_-]?secret|password|passwd|pwd|token|access[_-]?key)\b)"
    r"\s*[:=]\s*(\"?)([^\s\"',;]{4,})\1"
)
_RUN = re.compile(r"(?<![A-Za-z0-9+/=_-])[A-Za-z0-9+/=_-]{32,}(?![A-Za-z0-9+/=_-])")
_PATH_SEGMENT = re.compile(r"^(?:[A-Za-z]+|\d+|[a-z0-9.-]+|v\d+(?:\.\d+)*)?$")


def _entropy(s: str) -> float:
    counts = Counter(s)
    return -sum(c / len(s) * math.log2(c / len(s)) for c in counts.values())


def _find_tokens(text: str) -> Iterator[Span]:
    for pattern, group in _TOKEN_PATTERNS:
        for m in pattern.finditer(text):
            yield m.span(group)
    for m in _ASSIGNMENT.finditer(text):
        value = m.group(2)
        if re.search(r"[\d\W_]", value) or len(value) >= 12:
            yield m.span(2)
    for m in _RUN.finditer(text):
        run = m.group(0)
        if re.fullmatch(r"[0-9a-fA-F-]+", run):
            continue  # SHAs, digests, UUIDs
        if not (re.search(r"[a-z]", run) and re.search(r"[A-Z]", run) and re.search(r"\d", run)):
            continue
        if "/" in run and all(_PATH_SEGMENT.match(seg) for seg in run.split("/")):
            continue  # URL paths
        if _entropy(run) >= 4.0:
            yield m.span()


# --------------------------------------------------------------------------- APIS passport data

_DOCS = re.compile(r"(?<![A-Za-z])DOCS[AO]?(?=[\s/])[^\n]*")


def _find_docs(text: str) -> Iterator[Span]:
    for m in _DOCS.finditer(text):
        if m.group(0).count("/") >= 3:
            yield m.span()


# --------------------------------------------------------------------------- email

_EMAIL = re.compile(r"(?<![A-Za-z0-9._%+-])([A-Za-z0-9._%+-]+)@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")


def _find_emails(text: str) -> Iterator[Span]:
    for m in _EMAIL.finditer(text):
        if m.group(1).lower() == "git":
            continue  # git@host:org/repo remotes
        yield m.span()


# --------------------------------------------------------------------------- tickets and cards

_TICKET = re.compile(r"(?<![\d/])(?:\d{3}-\d{10}|\d{13})(?!\d)")
_CARD = re.compile(r"(?<![\d/])(?:\d[ -]?){12,18}\d(?!\d)")


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _find_tickets(text: str) -> Iterator[Span]:
    for m in _TICKET.finditer(text):
        yield m.span()


def _find_cards(text: str) -> Iterator[Span]:
    for m in _CARD.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and _luhn(digits):
            yield m.span()


# --------------------------------------------------------------------------- phones

_PHONE_LABELED = re.compile(
    r"(?i:\b(?:phone|tel|telephone|mobile|mob|cell|fax)\b)\.?(?:\s*(?i:no\.?|number|#))?\s*[:=]?\s*"
    r"(\+?\d[\d\s().-]{5,}\d)"
)
_PHONE_INTL = re.compile(r"(?<![\w+])(?:\+|00)\d{1,3}(?:[\s.-]?\(?\d{1,4}\)?){2,6}(?!\d)")
_PHONE_US = re.compile(r"\(\d{3}\)\s?\d{3}[\s.-]\d{4}(?!\d)|(?<![\d-])\d{3}-\d{3}-\d{4}(?![\d-])")
_PHONE_TRUNK = re.compile(r"(?<![\d.:/-])0\d{1,4}[\s-]\d{2,4}[\s-]\d{2,4}(?:[\s-]\d{2,4})?(?![\d.:/-])")


def _digits(s: str) -> int:
    return sum(ch.isdigit() for ch in s)


def _find_phones(text: str) -> Iterator[Span]:
    for m in _PHONE_LABELED.finditer(text):
        if _digits(m.group(1)) >= 7:
            yield m.span(1)
    for m in _PHONE_INTL.finditer(text):
        if 9 <= _digits(m.group(0)) <= 17:
            yield m.span()
    for m in _PHONE_US.finditer(text):
        yield m.span()
    for m in _PHONE_TRUNK.finditer(text):
        if 9 <= _digits(m.group(0)) <= 12:
            yield m.span()


# --------------------------------------------------------------------------- names

_TITLES = frozenset({"MR", "MRS", "MS", "MISS", "MSTR", "DR", "CHD", "INF"})
_NAME_STOP = frozenset("""
    AND OR NOT YES NO ON OFF IN OUT UP DOWN LEFT RIGHT TRUE FALSE NULL NONE ALL ANY
    HTTP HTTPS TCP UDP IP SSH SSL TLS DNS API SDK CLI GUI UI UX URL URI REST SOAP GRPC
    GET PUT POST PATCH HEAD READ WRITE EXEC EXECUTE CREATE UPDATE DELETE INSERT SELECT
    PROD PRODUCTION STAGE STAGING DEV TEST QA UAT PREPROD PERF DR LIVE
    INPUT OUTPUT PUSH PULL START STOP OPEN CLOSE CLOSED SEND RECV RX TX IO
    ERROR ERRORS WARN WARNING INFO DEBUG TRACE FATAL CRITICAL MAJOR MINOR
    PASS FAIL FAILED OK NOK ACK NACK SYN FIN REQ RES REQUEST RESPONSE
    CPU RAM GPU DISK MEM DB SQL CACHE QUEUE TOPIC KAFKA REDIS CSV TSV JSON XML YAML HTML CSS
    AM PM UTC GMT CET CEST EST PST TODO FIXME SRE DEVOPS OPS NOC SOC
    PNR PNRS GDS TICKET TKT PAX SEAT FARE FARES SEGMENT SEGMENTS FLIGHT FLIGHTS
    AIRLINE AIRLINES CARRIER BOOKING BOOKINGS SABRE AMADEUS
    PRIMARY SECONDARY MASTER SLAVE LEADER FOLLOWER SOURCE TARGET FROM TO
""".split())
_GDS_NAME = re.compile(
    r"(?<![A-Za-z/])([A-Z]{2,}(?:[ -][A-Z]{2,}){0,2})/([A-Z]{2,}(?:[ -][A-Z]{2,}){0,2})(?![A-Za-z/])"
)
_LABELED_NAME = re.compile(
    r"(?i:\b(?:passenger|pax|traveller|traveler|guest|customer)(?:\s+names?)?s?)\s*[:=-]\s*"
    r"([A-Z][a-z]+(?:[ -][A-Z][a-z]+){1,3})"
)


def _find_names(text: str) -> Iterator[Span]:
    for m in _GDS_NAME.finditer(text):
        surname, given = m.group(1), m.group(2)
        given_words = given.split()
        has_title = (given_words[-1] in _TITLES and len(given_words) > 1) or any(
            given.endswith(t) and len(given) - len(t) >= 2 for t in ("MRS", "MR", "MSTR", "MISS")
        )
        if not has_title:
            if any(w in _NAME_STOP for w in surname.replace("-", " ").split()):
                continue
            if any(w in _NAME_STOP for w in given.replace("-", " ").split()):
                continue
            if len(surname.replace(" ", "")) < 3 or len(given.replace(" ", "")) < 3:
                continue
        yield m.span()
    for m in _LABELED_NAME.finditer(text):
        yield m.span(1)


# --------------------------------------------------------------------------- PNR locators

_PNR_KEYWORD = re.compile(
    r"(?i:\b(?:pnrs?|rlocs?|record\s+locators?|locators?|records?|"
    r"booking\s+(?:refs?|references?|codes?)|confirmation\s+(?:codes?|numbers?))\b)"
)
_LOCATOR = re.compile(r"(?<![A-Za-z0-9])[A-Z0-9]{6}(?![A-Za-z0-9])")
_PNR_STOP = frozenset("""
    UPDATE DELETE INSERT SELECT STATUS FAILED ACTIVE QUEUED CANCEL CREATE LOCKED EXPIRE
    SYNCED ERRORS SOURCE TARGET RECORD REMOTE BRANCH COMMIT BUFFER PARSED STORED SEARCH
    RETURN RESULT OBJECT STRING NUMBER CHANGE DELETED UPDATED REMOVE ADDED SERVER CLIENT
    ACCESS SYSTEM REPORT EXPORT IMPORT FORMAT SCHEMA LEGACY BACKUP ARCHIVE HEALTH LATEST
    MANUAL REVIEW PLEASE THANKS URGENT ISSUES ALERTS FILTER DOUBLE SINGLE
""".split())


def _find_pnrs(text: str, protected: list[Span]) -> Iterator[Span]:
    for kw in _PNR_KEYWORD.finditer(text):
        if _overlaps(protected, kw.span()):
            continue
        window = text[kw.end(): kw.end() + 60]
        cut = len(window)
        for stop in ("\n", ". ", ";"):
            i = window.find(stop)
            if i != -1:
                cut = min(cut, i)
        window = window[:cut]
        for tok in _LOCATOR.finditer(window):
            value = tok.group(0)
            if not re.search(r"[A-Z]", value) or value in _PNR_STOP:
                continue
            yield kw.end() + tok.start(), kw.end() + tok.end()


# --------------------------------------------------------------------------- engine


def _overlaps(spans: Iterable[Span], span: Span) -> bool:
    s, e = span
    return any(s < pe and ps < e for ps, pe in spans)


class Redactor:
    def __init__(self, allow: Iterable[str] = (), extra: Iterable[tuple[str, str] | list[str]] = (),
                 id_prefixes: Iterable[str] = ()):
        prefixes = sorted({p.upper() for p in id_prefixes} | set(SNOW_PREFIXES), key=lambda p: (-len(p), p))
        protect = [LABEL_RE.pattern]
        if prefixes:
            protect.append(r"(?<![A-Za-z0-9])(?i:" + "|".join(map(re.escape, prefixes)) + r")\d+(?![A-Za-z0-9])")
        protect.extend(allow)
        self._protect = [re.compile(p) for p in protect]
        self._extra = [(kind, re.compile(pattern)) for kind, pattern in extra]

    def _protected(self, text: str) -> list[Span]:
        spans: list[Span] = []
        for p in self._protect:
            spans.extend(m.span() for m in p.finditer(text) if m.end() > m.start())
        return spans

    def find(self, text: str) -> list[tuple[str, int, int]]:
        if not text:
            return []
        protected = self._protected(text)
        taken = list(protected)
        found: list[tuple[str, int, int]] = []
        rules: list[tuple[str, Callable[[], Iterator[Span]]]] = [
            ("token", lambda: _find_tokens(text)),
            ("docs", lambda: _find_docs(text)),
            ("email", lambda: _find_emails(text)),
            ("ticket", lambda: _find_tickets(text)),
            ("card", lambda: _find_cards(text)),
            ("phone", lambda: _find_phones(text)),
            ("name", lambda: _find_names(text)),
            ("pnr", lambda: _find_pnrs(text, protected)),
        ]
        for kind, pattern in self._extra:
            rules.append((kind, lambda p=pattern: (m.span() for m in p.finditer(text))))
        for kind, finder in rules:
            for span in finder():
                if span[1] <= span[0] or _overlaps(taken, span):
                    continue
                taken.append(span)
                found.append((kind, span[0], span[1]))
        return sorted(found, key=lambda f: f[1])

    def redact(self, text: str) -> tuple[str, Counter]:
        matches = self.find(text)
        if not matches:
            return text, Counter()
        out, pos, counts = [], 0, Counter()
        for kind, start, end in matches:
            out.append(text[pos:start])
            out.append(f"[REDACTED:{kind}]")
            counts[kind] += 1
            pos = end
        out.append(text[pos:])
        return "".join(out), counts

    def redact_obj(self, obj: Any, skip_keys: frozenset[str] = STRUCTURAL_KEYS) -> tuple[Any, Counter]:
        counts: Counter = Counter()

        def walk(node: Any, key: str | None) -> Any:
            if isinstance(node, dict):
                return {k: walk(v, k) for k, v in node.items()}
            if isinstance(node, list):
                return [walk(v, key) for v in node]
            if isinstance(node, str) and not _structural(key, skip_keys):
                text, c = self.redact(node)
                counts.update(c)
                return text
            return node

        return walk(obj, None), counts

    def find_obj(self, obj: Any, skip_keys: frozenset[str] = STRUCTURAL_KEYS) -> list[str]:
        """Kinds found anywhere in obj's free-text strings (used by the second pass in apply)."""
        found: list[str] = []

        def walk(node: Any, key: str | None) -> None:
            if isinstance(node, dict):
                for k, v in node.items():
                    walk(v, k)
            elif isinstance(node, list):
                for v in node:
                    walk(v, key)
            elif isinstance(node, str) and not _structural(key, skip_keys):
                found.extend(kind for kind, _, _ in self.find(node))

        walk(obj, None)
        return found


def make_redactor(profile) -> Redactor:
    return Redactor(allow=profile.redaction.allow, extra=profile.redaction.extra,
                    id_prefixes=profile.id_prefixes())


def format_summary(counts: Counter | dict) -> str:
    items = [(k, v) for k, v in counts.items() if v]
    if not items:
        return "none"
    order = {k: i for i, k in enumerate(KIND_ORDER)}
    items.sort(key=lambda kv: (order.get(kv[0], len(order)), kv[0]))
    return ", ".join(f"{KIND_LABELS.get(k, k)}×{v}" for k, v in items)

import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import parse_qs, urlsplit


@dataclass(frozen=True, slots=True)
class ScholarIntent:
    triggered: bool
    name_hint: str | None = None
    reason: Literal["url", "text"] | None = None
    other_scholars: tuple[str, ...] = ()


_MAX_URLS = 10
_MAX_NAME_LENGTH = 60
_URL = re.compile(r"https?://[^\s<>\"\uff0c\u3002\uff1b\uff01\uff1f\u3001\uff08\uff09\u300a\u300b]+", re.IGNORECASE)
_CLAUSE = re.compile(r"[^,;!?\n\uff0c\u3002\uff1b\uff01\uff1f\u3001]+")
_RG_PROFILE = re.compile(r"/profile/([A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)(?:/publications)?/?")
_ORCID_PATH = re.compile(r"/([0-9]{4}-[0-9]{4}-[0-9]{4}-[0-9]{3}[0-9Xx])/?")
_ACTION = r"analy[sz]e|look up|find|search for|summarize|review"
_ENGLISH = re.compile(
    rf"(?:(?i:(?:can you |could you |please )?(?:{_ACTION}))\s+)?"
    r"(?:(?i:(papers|publications) by)\s+(.+)|(.+?)[\u2019']s\s+(?i:papers|publications))"
)
_ENGLISH_ROLE = re.compile(
    rf"(?i:(?:can you |could you |please )?(?:{_ACTION})\s+"
    r"(?:scholar|researcher|author|professor))\s+(.+)"
)
_NAME_WORD = re.compile(r"[A-Z][A-Za-z]*(?:[-'\u2019][A-Za-z]+)*")
_CONNECTOR = re.compile(r"\b(about|on|in|from|at|and|with|for|of)\b", re.IGNORECASE)

_ZH_ACTION = r"(?:\u5e2e\u6211|\u8bf7)?(?:\u5206\u6790|\u67e5\u8be2|\u67e5\u627e|\u68c0\u7d22|\u603b\u7ed3|\u68b3\u7406)"
_ZH_REQUEST = re.compile(
    rf"{_ZH_ACTION}(?:([\u4e00-\u9fff]{{2,4}})\u7684(?:\u8bba\u6587|\u53d1\u8868\u8bb0\u5f55|\u7814\u7a76\u6210\u679c|\u7814\u7a76\u65b9\u5411)"
    r"|(?:\u5b66\u8005|\u7814\u7a76\u8005|\u4f5c\u8005|\u6559\u6388)([\u4e00-\u9fff]{2,4}))"
)
_ZH_SINGLE_SURNAMES = frozenset(
    "\u8d75\u94b1\u5b59\u674e\u5468\u5434\u90d1\u738b\u51af\u9648\u891a\u536b\u848b\u6c88\u97e9\u6768\u6731\u79e6\u5c24\u8bb8\u4f55\u5415\u65bd\u5f20\u5b54\u66f9\u4e25\u534e\u91d1\u9b4f\u9676\u59dc"
    "\u621a\u8c22\u90b9\u55bb\u67cf\u6c34\u7aa6\u7ae0\u4e91\u82cf\u6f58\u845b\u595a\u8303\u5f6d\u90ce\u9c81\u97e6\u660c\u9a6c\u82d7\u51e4\u82b1\u65b9\u4fde\u4efb\u8881\u67f3\u9c8d\u53f2\u5510"
    "\u8d39\u859b\u96f7\u8d3a\u502a\u6c64\u6ed5\u6bb7\u7f57\u6bd5\u90dd\u90ac\u5b89\u5e38\u5085\u9f50\u5eb7\u4f0d\u4f59\u987e\u5b5f\u9ec4\u7a46\u8427\u5c39\u59da\u90b5\u6c6a\u7941\u6bdb"
    "\u6234\u5b8b\u675c\u962e\u6881\u8463\u84dd\u95f5\u5e2d\u5b63\u9ebb\u5f3a\u8d3e\u8def\u5a04\u6c5f\u7ae5\u989c\u90ed\u6885\u76db\u6797\u949f\u5f90\u90b1\u9a86\u9ad8\u590f\u8521\u7530"
    "\u6a0a\u80e1\u51cc\u970d\u4e07\u67ef\u5362\u83ab\u623f\u89e3\u4e01\u9093\u6d2a\u5305\u5d14\u7a0b\u90a2\u88f4\u9646\u7fc1\u8340\u60e0\u7504\u66f2\u5c01\u50a8\u9773\u6c72\u6bb5"
    "\u5bcc\u7126\u4faf\u5168\u73ed\u79cb\u4ef2\u4f0a\u5bab\u5b81\u4ec7\u683e\u7518\u5389\u7956\u6b66\u5218\u666f\u8a79\u675f\u9f99\u53f6\u53f8\u9ece\u767d\u84b2\u725b\u6e29\u5e84\u8c2d"
    "\u77f3\u718a\u9f9a\u6587\u5411\u6613\u8d56\u4e54\u535c\u5c1a\u8042\u8f9b\u960e\u4f0d\u8096\u8212\u6c60\u5ed6\u67f4"
)
_ZH_COMPOUND_SURNAMES = frozenset(
    ["欧阳", "司马", "上官", "诸葛", "东方", "皇甫", "尉迟", "公孙", "慕容", "令狐", "司徒", "司空", "夏侯", "长孙", "端木"]
)
_ZH_NON_NAMES = re.compile(r"\u6559\u6388|\u8001\u5e08|\u535a\u58eb|\u540c\u5b66|\u5148\u751f|\u5973\u58eb|\u533b\u751f|\u7814\u7a76\u5458|\u4f5c\u8005|\u5b66\u8005|\u8bfe\u9898\u7ec4|\u56e2\u961f|\u6211\u4eec|\u4f60\u4eec|\u4ed6\u4eec")


def _orcid_is_valid(identifier: str) -> bool:
    digits = identifier.replace("-", "")
    total = 0
    for digit in digits[:-1]:
        total = (total + int(digit)) * 2
    check = (12 - total % 11) % 11
    return digits[-1].upper() == ("X" if check == 10 else str(check))


def _profile(url: str) -> tuple[str | None, str] | None:
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or parsed.username is not None or parsed.port is not None:
            return None
        host = parsed.hostname
    except ValueError:
        return None
    if host in {"researchgate.net", "www.researchgate.net"}:
        match = _RG_PROFILE.fullmatch(parsed.path)
        if match:
            words = match[1].split("-")
            if words[-1].isdigit():
                words.pop()
            name = " ".join(words)
            if len(words) < 2 or len(name) > _MAX_NAME_LENGTH or not any(char.isalpha() for char in name):
                return None, url
            return name, url
    if (
        host == "scholar.google.com"
        and parsed.path.rstrip("/") == "/citations"
        and any(value.strip() for value in parse_qs(parsed.query).get("user", ()))
    ):
        return None, url
    if host in {"orcid.org", "www.orcid.org"}:
        match = _ORCID_PATH.fullmatch(parsed.path)
        if match and _orcid_is_valid(match[1]):
            return None, url
    return None


def _english_name(value: str, *, has_action: bool) -> str | None:
    words = value.split()
    name = " ".join(words)
    if (
        2 <= len(words) <= 4
        and len(name) <= _MAX_NAME_LENGTH
        and (has_action or not name.isupper())
        and all(_NAME_WORD.fullmatch(word) for word in words)
    ):
        return name
    return None


def _english_names(clause: str) -> list[str]:
    role = _ENGLISH_ROLE.fullmatch(clause)
    if role:
        value = role[1]
        has_action = True
    else:
        match = _ENGLISH.fullmatch(clause)
        if not match:
            return []
        has_action = re.match(rf"(?i:(?:can you |could you |please )?(?:{_ACTION}))\b", clause) is not None
        if match[3]:
            name = _english_name(match[3], has_action=has_action)
            return [name] if name else []
        value = match[2]

    names = []
    while value:
        connector = _CONNECTOR.search(value)
        name = _english_name(value[:connector.start()] if connector else value, has_action=has_action)
        if not name:
            break
        names.append(name)
        if not connector or connector[1].lower() != "and":
            break
        value = value[connector.end():]
    return names


def _chinese_name(clause: str) -> str | None:
    match = _ZH_REQUEST.fullmatch(clause)
    if not match:
        return None
    name = match[1] or match[2]
    if _ZH_NON_NAMES.search(name):
        return None
    surname_length = 2 if name[:2] in _ZH_COMPOUND_SURNAMES else 1
    if 1 <= len(name) - surname_length <= 2 and (surname_length == 2 or name[0] in _ZH_SINGLE_SURNAMES):
        return name
    return None


def detect_scholar_intent(message: str) -> ScholarIntent:
    """Find explicit scholar requests without fetching or resolving identities."""
    matches: list[tuple[int, str | None, Literal["url", "text"], str]] = []
    sections = []
    start = 0
    for index, match in enumerate(_URL.finditer(message)):
        sections.append((start, message[start:match.start()]))
        start = match.end()
        if index >= _MAX_URLS:
            continue
        profile = _profile(match[0].rstrip(".,;:!?)]}"))
        if profile:
            name, url = profile
            matches.append((match.start(), name, "url", name or url))
    sections.append((start, message[start:]))

    for offset, section in sections:
        for match in _CLAUSE.finditer(section):
            clause = match[0].strip().rstrip(".").rstrip()
            if clause.startswith("\u518d"):
                clause = clause[1:].lstrip()
            chinese = _chinese_name(clause)
            names = [chinese] if chinese else _english_names(clause)
            for name in names:
                matches.append((offset + match.start(), name, "text", name))

    if not matches:
        return ScholarIntent(False)
    matches.sort(key=lambda item: item[0])
    _, name, reason, first = matches[0]
    seen = {first.casefold()}
    others = []
    for _, _, _, label in matches[1:]:
        key = label.casefold()
        if key not in seen:
            seen.add(key)
            others.append(label)
    return ScholarIntent(True, name, reason, tuple(others))

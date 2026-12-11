import re
from dataclasses import FrozenInstanceError
from time import perf_counter

import pytest

from app.services.scholar_intent import detect_scholar_intent


def _orcid_with_checksum(stem: str) -> str:
    # ISO 7064 MOD 11-2 weights for the 15 digits before the check digit.
    weighted_sum = sum(int(digit) * 2**power for power, digit in enumerate(reversed(stem), 1))
    check_digit = (1 - weighted_sum) % 11
    digits = stem + ("X" if check_digit == 10 else str(check_digit))
    return "-".join(digits[index:index + 4] for index in range(0, 16, 4))


_ORCID = _orcid_with_checksum("000000021694233")
_ORCID_INVALID = _ORCID[:-1] + str((int(_ORCID[-1], 36) + 1) % 10)
_PROFILE = "https://www.researchgate.net/profile/Xu-Sun-12"
_SINGLE_WORD_PROFILE = "https://www.researchgate.net/profile/Sun-12"
_NUMERIC_PROFILE = "https://www.researchgate.net/profile/12345"
_OTHER_URL = "https://example.org/paper "
_NAME_AT_LIMIT = "A" + "a" * 29 + " B" + "b" * 28


@pytest.mark.parametrize(("message", "triggered", "name", "reason", "others"), [
    pytest.param("https://www.researchgate.net/profile/Xu-Sun-12", True, "Xu Sun", "url", (), id="researchgate-slug"),
    pytest.param("https://scholar.google.com/citations?user=abc123", True, None, "url", (), id="scholar-id-only"),
    pytest.param("\u5206\u6790\u738b\u5c0f\u660e\u7684\u8bba\u6587", True, "\u738b\u5c0f\u660e", "text", (), id="chinese-name"),
    pytest.param("papers by Jane Smith", True, "Jane Smith", "text", (), id="papers-by"),
    pytest.param("Jane Smith's publications", True, "Jane Smith", "text", (), id="possessive"),
    pytest.param("\u5206\u6790\u738b\u5c0f\u660e\u7684\u8bba\u6587\uff0c\u518d\u67e5\u8be2\u674e\u534e\u7684\u53d1\u8868\u8bb0\u5f55", True, "\u738b\u5c0f\u660e", "text", ("\u674e\u534e",), id="two-chinese-scholars"),
    pytest.param("papers by Jane Smith; https://www.researchgate.net/profile/Xu-Sun-12", True, "Jane Smith", "text", ("Xu Sun",), id="text-before-url"),
    pytest.param("https://www.researchgate.net/profile/Xu-Sun-12\uff1b\u5206\u6790\u738b\u5c0f\u660e\u7684\u8bba\u6587", True, "Xu Sun", "url", ("\u738b\u5c0f\u660e",), id="url-before-text"),
    pytest.param("summarize papers by Maeve O'Brien", True, "Maeve O'Brien", "text", (), id="apostrophe"),
    pytest.param("publications by Jean-Luc Martin", True, "Jean-Luc Martin", "text", (), id="hyphen"),
    pytest.param("\u5206\u6790\u6b27\u9633\u4fee\u7684\u7814\u7a76\u6210\u679c", True, "\u6b27\u9633\u4fee", "text", (), id="compound-ouyang"),
    pytest.param("\u67e5\u8be2\u53f8\u9a6c\u4f1f\u660e\u7684\u53d1\u8868\u8bb0\u5f55", True, "\u53f8\u9a6c\u4f1f\u660e", "text", (), id="compound-sima"),
    pytest.param("LOOK UP AUTHOR JANE SMITH", True, "JANE SMITH", "text", (), id="uppercase-with-action"),
    pytest.param("\u5e2e\u6211\u5206\u6790\u738b\u5c0f\u660e\u7684\u8bba\u6587", True, "\u738b\u5c0f\u660e", "text", (), id="help-prefix"),
    pytest.param("Can you look up papers by Jane Smith?", True, "Jane Smith", "text", (), id="polite-question"),
    pytest.param("papers by Jane Smith about robotics", True, "Jane Smith", "text", (), id="about-connector"),
    pytest.param("find papers by Jane Smith and John Doe", True, "Jane Smith", "text", ("John Doe",), id="and-connector"),
    pytest.param("papers by Jane Smith on Robotics", True, "Jane Smith", "text", (), id="on-connector"),
    pytest.param("https://www.researchgate.net/profile/Xu-Sun-12\u3002", True, "Xu Sun", "url", (), id="fullwidth-url-punctuation"),
    pytest.param("https://www.researchgate.net/profile/Xu-Sun-12/publications", True, "Xu Sun", "url", (), id="publications-subpath"),
    pytest.param("https://WWW.RESEARCHGATE.NET/profile/Xu-Sun-12/?source=share", True, "Xu Sun", "url", (), id="uppercase-host-slash-query"),
    # Known limitation: an organization suffix is treated as an incomplete second name.
    pytest.param("papers by Jane Smith and Associates", True, "Jane Smith", "text", (), id="associates-limitation"),
    pytest.param("review Smith's paper draft", False, None, None, (), id="draft"),
    pytest.param("\u7ed9\u738b\u5c0f\u660e\u5199\u90ae\u4ef6", False, None, None, (), id="email"),
    pytest.param("\u5206\u6790\u8fd9\u7bc7 DOI \u8bba\u6587", False, None, None, (), id="doi-request"),
    pytest.param("https://doi.org/10.1000/182", False, None, None, (), id="doi-link"),
    pytest.param("https://www.researchgate.net/publication/123_Example_Paper", False, None, None, (), id="rg-publication"),
    pytest.param("\u738b\u5c0f\u660e", False, None, None, (), id="chinese-name-only"),
    pytest.param("We cited papers by Jane Smith in the introduction.", False, None, None, (), id="citation-sentence"),
    pytest.param("\u5206\u6790\u6211\u4eec\u8bfe\u9898\u7ec4\u7684\u8bba\u6587", False, None, None, (), id="research-group"),
    pytest.param("analyze Jane Smith's research", False, None, None, (), id="research-only"),
    pytest.param("review a paper by Jane Smith", False, None, None, (), id="singular-paper"),
    pytest.param("https://scholar.google.com/scholar?q=Jane+Smith", False, None, None, (), id="scholar-search"),
    pytest.param("https://scholar.google.com/citations?user=", False, None, None, (), id="empty-scholar-user"),
    pytest.param("Jane Smith", False, None, None, (), id="english-name-only"),
    pytest.param("https://www.researchgate.net.example.org/profile/Xu-Sun-12", False, None, None, (), id="host-suffix-spoof"),
    pytest.param("https://scholar.google.co.uk/citations?user=abc123", False, None, None, (), id="regional-scholar"),
    pytest.param("Smith's publications", False, None, None, (), id="single-surname"),
    pytest.param("papers by jane smith", False, None, None, (), id="lowercase-name"),
    pytest.param("\u5206\u6790\u738b\u6559\u6388\u7684\u8bba\u6587", False, None, None, (), id="chinese-title"),
    pytest.param("\u603b\u7ed3\u4f5c\u8005\u7684\u8bba\u6587", False, None, None, (), id="generic-author"),
    pytest.param("https://www.researchgate.net@evil.com/profile/Xu-Sun-12", False, None, None, (), id="userinfo-spoof"),
    pytest.param("", False, None, None, (), id="empty"),
    pytest.param(" \t\n", False, None, None, (), id="whitespace"),
    pytest.param("papers by Jane Sm1th", False, None, None, (), id="invalid-name-characters"),
    pytest.param(f"https://orcid.org/{_ORCID}", True, None, "url", (), id="valid-orcid-x"),
    pytest.param(f"https://orcid.org/{_ORCID_INVALID}", False, None, None, (), id="invalid-orcid-checksum"),
    pytest.param(_OTHER_URL * 9 + _PROFILE, True, "Xu Sun", "url", (), id="tenth-url-is-scanned"),
    pytest.param(_OTHER_URL * 10 + _PROFILE, False, None, None, (), id="eleventh-url-is-ignored"),
    pytest.param(f"papers by {_NAME_AT_LIMIT}", True, _NAME_AT_LIMIT, "text", (), id="name-at-60-characters"),
    pytest.param(f"papers by {_NAME_AT_LIMIT}B", False, None, None, (), id="name-over-60-characters"),
    pytest.param(_SINGLE_WORD_PROFILE, True, None, "url", (), id="single-word-slug"),
    pytest.param(_NUMERIC_PROFILE, True, None, "url", (), id="numeric-slug"),
    pytest.param(
        f"papers by Jane Smith; {_SINGLE_WORD_PROFILE}; {_NUMERIC_PROFILE}",
        True,
        "Jane Smith",
        "text",
        (_SINGLE_WORD_PROFILE, _NUMERIC_PROFILE),
        id="unnamed-other-scholars-use-profile-urls",
    ),
])
def test_scholar_intent(message, triggered, name, reason, others):
    result = detect_scholar_intent(message)

    assert result.triggered is triggered
    assert result.name_hint == name
    assert result.reason == reason
    assert result.other_scholars == others
    if result.name_hint is not None:
        assert len(result.name_hint) <= 60
        assert re.fullmatch(r"[A-Za-z\u4e00-\u9fff '\u2019-]+", result.name_hint)


def test_lowercase_orcid_matches_uppercase_checksum():
    assert _ORCID.endswith("X")
    lowercase_orcid = _ORCID[:-1] + "x"
    assert lowercase_orcid.upper() == _ORCID

    result = detect_scholar_intent(f"https://orcid.org/{lowercase_orcid}")

    assert result.triggered is True
    assert result.name_hint is None
    assert result.reason == "url"
    assert result.other_scholars == ()


def test_scholar_intent_is_immutable():
    result = detect_scholar_intent("papers by Jane Smith")
    with pytest.raises(FrozenInstanceError):
        result.name_hint = "John Doe"


@pytest.mark.parametrize("message", [
    pytest.param(42, id="integer"),
    pytest.param(b"papers by Jane Smith", id="bytes"),
    pytest.param(["papers by Jane Smith"], id="list"),
])
def test_non_string_input_raises_type_error(message):
    with pytest.raises(TypeError):
        detect_scholar_intent(message)


@pytest.mark.parametrize("message", [
    pytest.param("ordinary text. " * 6_666 + "x" * 10, id="long-prose"),
    pytest.param("A" * 100_000, id="repeated-letter"),
])
def test_long_input_returns_within_one_second(message):
    assert len(message) == 100_000

    started = perf_counter()
    result = detect_scholar_intent(message)

    assert perf_counter() - started < 1
    assert result.triggered is False
    assert result.name_hint is None
    assert result.reason is None
    assert result.other_scholars == ()

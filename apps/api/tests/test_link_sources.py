import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pymupdf
import pytest

from app.services import link_sources


def test_extract_links_deduplicates_and_limits():
    urls = link_sources.extract_links(
        "See [one](HTTPS://example.com/a_(b)#intro), https://example.com/a_(b), "
        "http://[2606:4700::1111]/, https://user:password@example.com/ "
        "https://example.org; https://example.net.", 3,
    )
    assert [str(url) for url in urls] == [
        "https://example.com/a_(b)", "http://[2606:4700::1111]/", "https://example.org",
    ]


@pytest.mark.parametrize("address", [
    "127.0.0.1", "10.0.0.1", "172.16.0.1", "192.168.0.1", "169.254.169.254", "168.63.129.16",
    "100.100.100.200", "0.0.0.0", "224.0.0.1", "::1", "fc00::1", "fe80::1", "::ffff:127.0.0.1",
    "64:ff9b::a00:1",
])
def test_nonpublic_addresses_are_blocked(address):
    assert not link_sources.public_address(address)


@pytest.fixture
def mock_fetch(monkeypatch):
    def install(hosts, handle):
        async def resolve(self, host, port, **kwargs):
            return [(None, None, None, "", (address, port)) for address in hosts[host]]

        monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", resolve)
        client = httpx.AsyncClient
        monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client(
            transport=httpx.MockTransport(handle), **kwargs,
        ))
    return install


def test_fetch_revalidates_redirects_and_pins_hostname(mock_fetch):
    seen = []

    def handle(request):
        seen.append((request.url.host, request.headers["host"], request.extensions["sni_hostname"]))
        return httpx.Response(302, headers={"Location": "https://blocked.test/hidden"})

    mock_fetch({"public.test": ["8.8.8.8"], "blocked.test": ["1.1.1.1", "127.0.0.1"]}, handle)
    assert asyncio.run(link_sources.retrieve_link(httpx.URL("https://public.test/")))["outcome"] == "failed"
    assert seen == [("8.8.8.8", "public.test", "public.test")]


def test_fetch_extracts_title_and_excludes_page_noise(mock_fetch):
    def handle(request):
        if request.url.path == "/":
            return httpx.Response(301, headers={"Location": "/article"})
        return httpx.Response(
            200, headers={"Content-Type": "text/html; charset=utf-8"},
            stream=httpx.ByteStream(
                b"<head><title>Daily &amp; Local</title></head><nav>Menu</nav>"
                b"<main><h1>Headline</h1><p>Story <b>text</b>.</p><script>bad()</script></main>"
                b"<aside>Related</aside><footer>Copyright</footer>"
            ),
        )

    mock_fetch({"public.test": ["2606:4700::1111"]}, handle)
    result = asyncio.run(link_sources.retrieve_link(httpx.URL("https://public.test/")))
    assert result["final_url"] == "https://public.test/article"
    assert result["title"] == "Daily & Local"
    assert result["text"] == "Headline Story text."
    assert result["outcome"] == "success"


def test_fetch_keeps_readable_prefix_of_oversized_response(mock_fetch, monkeypatch):
    monkeypatch.setattr(link_sources, "MAX_RESPONSE_BYTES", 15)
    mock_fetch({"public.test": ["1.1.1.1"]}, lambda request: httpx.Response(
        200, headers={"Content-Type": "text/html"}, stream=httpx.ByteStream(b"<p>Article</p> Discarded"),
    ))
    result = asyncio.run(link_sources.retrieve_link(httpx.URL("http://public.test/")))
    assert result["text"] == "Article"
    assert result["outcome"] == "partial"


def test_fetch_reports_when_response_prefix_has_no_readable_text(mock_fetch, monkeypatch, caplog):
    monkeypatch.setattr(link_sources, "MAX_RESPONSE_BYTES", 15)
    mock_fetch({"public.test": ["1.1.1.1"]}, lambda request: httpx.Response(
        200, headers={"Content-Type": "text/html"}, stream=httpx.ByteStream(b"<script>blocked</script><p>Article</p>"),
    ))
    caplog.set_level("INFO")
    assert asyncio.run(link_sources.retrieve_link(httpx.URL("http://public.test/")))["outcome"] == "failed"
    assert "no readable text within the response limit" in caplog.text


@pytest.mark.parametrize("status", [403, 429, 503])
def test_fetch_logs_http_denial_without_url(mock_fetch, caplog, status):
    caplog.set_level("INFO")
    mock_fetch({"public.test": ["1.1.1.1"]}, lambda request: httpx.Response(status))
    _, context = asyncio.run(link_sources.link_context("https://public.test/?token=redacted-example", 1))
    result = json.loads(context.split("\n", 1)[1])[0]
    assert result["http_status"] == status
    assert result["outcome"] == "failed"
    assert result["text"] == ""
    assert f"HTTP {status}" in caplog.text
    assert "redacted-example" not in caplog.text


def test_fetch_times_out_during_resolution(monkeypatch):
    async def resolve(url):
        await asyncio.Event().wait()

    monkeypatch.setattr(link_sources, "resolve_public", resolve)
    monkeypatch.setattr(link_sources, "FETCH_TIMEOUT", 0.01)
    assert asyncio.run(link_sources.retrieve_link(httpx.URL("https://public.test/")))["outcome"] == "failed"


def test_page_images_include_source_context_and_copy_only_when_needed(mock_fetch):
    pixels = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 96, 96), False)
    pixels.clear_with(127)
    png = pixels.tobytes("png")
    calls = []

    def handle(request):
        path = request.url.path
        referer = request.headers.get("referer")
        calls.append((path, referer))
        if path == "/article":
            return httpx.Response(200, headers={"Content-Type": "text/html"}, stream=httpx.ByteStream(
                b"<p>Nearby mountain text</p><img src='/logo.png' width='32'>"
                b"<figure><img src='data:image/png;base64,x' data-lazy-src='/protected.png' alt='Summit'>"
                b"<figcaption>A <b>snowy</b> summit</figcaption></figure>"
                b"<picture><source data-srcset='/low.png 1x, /large.png 2x'>"
                b"<img src='/fallback.png' alt='Valley'></picture>",
            ))
        if path == "/protected.png" and referer is None:
            return httpx.Response(403)
        return httpx.Response(200, headers={"Content-Type": "image/png"}, stream=httpx.ByteStream(png))

    copies = []

    async def save(data, mime, extension):
        copies.append((data, mime, extension))
        return "/api/v1/files/copy/content"

    mock_fetch({"example.test": ["8.8.8.8"]}, handle)
    instructions, context = asyncio.run(link_sources.link_context("https://example.test/article", 1, save))
    images = json.loads(context.split("\n", 1)[1])[0]["images"]
    assert images[0] == {
        "url": "https://example.test/protected.png", "render_url": "/api/v1/files/copy/content",
        "source_url": "https://example.test/article", "alt": "Summit", "caption": "A snowy summit",
        "context": "Nearby mountain text A snowy summit",
    }
    assert images[1]["render_url"] == "https://example.test/large.png"
    assert calls == [
        ("/article", None), ("/protected.png", None), ("/protected.png", "https://example.test/"),
        ("/large.png", None),
    ]
    assert copies == [(png, "image/png", "png")]
    assert '![descriptive alt](<render_url> "source_url")' in instructions


def test_rejects_non_image_content_with_image_mime(mock_fetch):
    mock_fetch({"example.test": ["1.1.1.1"]}, lambda request: httpx.Response(
        200, headers={"Content-Type": "image/png"}, stream=httpx.ByteStream(b"<html>Access denied</html>"),
    ))
    assert asyncio.run(link_sources.fetch_image(httpx.URL("https://example.test/example.png"))) is None


def test_plain_text_with_legacy_charset(mock_fetch):
    mock_fetch({"public.test": ["1.1.1.1"]}, lambda request: httpx.Response(
        200, headers={"Content-Type": "text/plain; charset=windows-1252"},
        stream=httpx.ByteStream(b"Caf\xe9 report"),
    ))
    result = asyncio.run(link_sources.retrieve_link(httpx.URL("https://public.test/")))
    assert result["text"] == "Caf\u00e9 report"
    assert result["outcome"] == "success"


@pytest.mark.parametrize("enabled,available,expected", [
    (False, True, "failed"), (True, False, "failed"), (True, True, "success"),
])
def test_javascript_page_browser_fallback(mock_fetch, monkeypatch, enabled, available, expected):
    import sys

    from app.services import link_browser

    mock_fetch({"public.test": ["1.1.1.1"]}, lambda request: httpx.Response(
        200, headers={"Content-Type": "text/html"},
        stream=httpx.ByteStream(b"<main></main><script>loadArticle()</script>"),
    ))
    calls = []
    if available:
        async def render(url, html, options):
            calls.append(url)
            return ("Rendered article", "Main article content. " * 15), None

        monkeypatch.setattr(link_browser, "render_page", render)
    else:
        monkeypatch.setitem(sys.modules, "playwright", None)
        monkeypatch.setitem(sys.modules, "playwright.async_api", None)

    url = httpx.URL("https://public.test/")
    result = asyncio.run(link_sources.retrieve_link(url, options=link_sources.RetrievalOptions(browser_enabled=enabled)))
    assert result["outcome"] == expected
    assert calls == ([url] if enabled and available else [])
    if expected == "success":
        assert result["method"] == "playwright"
    elif enabled:
        assert "Playwright is unavailable." in result["warnings"]


def test_empty_html_is_failed(mock_fetch):
    mock_fetch({"public.test": ["1.1.1.1"]}, lambda request: httpx.Response(
        200, headers={"Content-Type": "text/html"}, stream=httpx.ByteStream(b"<nav>Menu</nav><main></main>"),
    ))
    result = asyncio.run(link_sources.retrieve_link(httpx.URL("https://public.test/")))
    assert result["outcome"] == "failed"
    assert result["http_status"] == 200


def test_invalid_url_is_rejected():
    result = asyncio.run(link_sources.retrieve_link(httpx.URL("file:///tmp/sample")))
    assert result["outcome"] == "failed"
    assert result["http_status"] is None


def test_browser_routes_only_allowed_resources_through_pinned_fetch(mock_fetch):
    from app.services.link_browser import render_in_browser

    url = httpx.URL("https://public.test/")
    called = []

    def handle(request):
        called.append((request.url.host, request.url.path))
        if request.url.path == "/redirect.js":
            return httpx.Response(302, headers={"Location": "http://169.254.169.254/metadata"})
        return httpx.Response(200, headers={"Content-Type": "text/javascript"}, stream=httpx.ByteStream(b"1;"))

    mock_fetch({"public.test": ["1.1.1.1"]}, handle)

    async def exercise():
        page = SimpleNamespace(main_frame=object(), wait_for_function=AsyncMock(),
                               evaluate=AsyncMock(return_value=("Title", "Text")))
        context = SimpleNamespace(new_page=AsyncMock(return_value=page), route=AsyncMock(), close=AsyncMock())
        browser = SimpleNamespace(new_context=AsyncMock(return_value=context))

        async def navigate(*args, **kwargs):
            route = context.route.await_args.args[1]
            for target, kind, navigation, allowed in [
                (str(url), "document", True, True),
                ("https://public.test/main.js", "script", False, True),
                ("https://public.test/redirect.js", "script", False, False),
                ("https://127.0.0.1/data", "fetch", False, False),
                ("https://public.test/font.woff2", "font", False, False),
                ("https://public.test/other", "document", True, False),
            ]:
                request = SimpleNamespace(method="GET", url=target, resource_type=kind, frame=page.main_frame,
                                          is_navigation_request=lambda navigation=navigation: navigation)
                entry = SimpleNamespace(request=request, fulfill=AsyncMock(), abort=AsyncMock())
                await route(entry)
                assert entry.fulfill.await_count == int(allowed)
                assert entry.abort.await_count == int(not allowed)

        page.goto = navigate
        assert await render_in_browser(browser, url, "<main>Text</main>", link_sources.RetrievalOptions(),
                                       TimeoutError) == ("Title", "Text")
        context.close.assert_awaited_once()

    asyncio.run(exercise())
    assert called == [("1.1.1.1", "/main.js"), ("1.1.1.1", "/redirect.js")]


@pytest.mark.parametrize(
    ("path", "html", "page_type", "title", "body"),
    [
        (
            "/publication/123_Public_study",
            (b'<head><meta name="citation_title" content="Public study">'
            b'<meta name="citation_author" content="Ada Example">'
            b'<meta name="citation_author" content="Grace Example">'
            b'<meta name="citation_abstract" content="A study of open data."></head>'
            b'<main><p>Public manuscript excerpt.</p></main>'),
            "publication", "Public study", "Public manuscript excerpt.",
        ),
        (
            "/profile/Ada-Example",
            (b'<head><meta property="og:title" content="Ada Example"></head>'
            b'<main><p>Research interests include open data.</p></main>'),
            "author_profile", "Ada Example", "Research interests include open data.",
        ),
        (
            "/institution/Example",
            b"<head><title>Example Institute</title></head><main>Public institute profile.</main>",
            "other", "Example Institute", "Public institute profile.",
        ),
    ],
)
def test_researchgate_content_reaches_link_context(mock_fetch, path, html, page_type, title, body):
    mock_fetch({"www.researchgate.net": ["1.1.1.1"]}, lambda request: httpx.Response(
        200, headers={"Content-Type": "text/html"}, stream=httpx.ByteStream(html),
    ))
    _, context = asyncio.run(link_sources.link_context(f"https://www.researchgate.net{path}", 1))
    result, = json.loads(context.split("\n", 1)[1])
    assert (result["page_type"], result["title"], result["text"]) == (page_type, title, body)
    assert result["outcome"] == "success"
    if page_type == "publication":
        assert result["authors"] == ["Ada Example", "Grace Example"]
        assert result["abstract"] == "A study of open data."
    else:
        assert "authors" not in result and "abstract" not in result


def test_researchgate_challenge_reports_failure(mock_fetch):
    mock_fetch({"www.researchgate.net": ["1.1.1.1"]}, lambda request: httpx.Response(
        403, headers={"cf-mitigated": "challenge"},
    ))
    result = asyncio.run(link_sources.retrieve_link(
        httpx.URL("https://www.researchgate.net/publication/123"),
        options=link_sources.RetrievalOptions(browser_enabled=True),
    ))
    assert result["outcome"] == "failed"
    assert result["warnings"] == [
        "HTTP 403", "The server returned an access verification challenge.",
        "No verified matching publication was found in public scholarly sources.",
    ]
    assert result["text"] == "" and "abstract" not in result and "authors" not in result


def test_researchgate_browser_fallback_preserves_citation_metadata(mock_fetch, monkeypatch):
    from app.services import link_browser

    url = httpx.URL("https://www.researchgate.net/publication/123")
    html = (
        '<head><meta name="citation_title" content="Public study">'
        '<meta name="citation_author" content="Ada Example"></head><main></main><script>loadArticle()</script>'
    )
    mock_fetch({url.host: ["1.1.1.1"]}, lambda request: httpx.Response(
        200, headers={"Content-Type": "text/html"}, stream=httpx.ByteStream(html.encode()),
    ))

    async def render(page_url, source, options):
        assert (page_url, source) == (url, html)
        return ("Browser title", "Rendered manuscript text. " * 10), None

    monkeypatch.setattr(link_browser, "render_page", render)
    result = asyncio.run(link_sources.retrieve_link(url, options=link_sources.RetrievalOptions(browser_enabled=True)))
    assert result["outcome"] == "success" and result["method"] == "playwright"
    assert result["title"] == "Public study" and result["authors"] == ["Ada Example"]
    assert result["text"].startswith("Rendered manuscript text.")


@pytest.mark.parametrize("doi_hint", ["url", "page", "title", "ambiguous_title"])
def test_researchgate_scholarly_fallback(mock_fetch, doi_hint):
    doi = "10.4321/example"
    title = "A Study of Open Data"
    episode = []

    def json_response(payload):
        return httpx.Response(
            200, headers={"Content-Type": "application/json"},
            stream=httpx.ByteStream(json.dumps(payload).encode()),
        )

    def handle(request):
        host = request.headers["host"]
        episode.append((host, request.url.path))
        if host == "www.researchgate.net":
            if doi_hint == "page":
                return httpx.Response(
                    200, headers={"Content-Type": "text/html"},
                    stream=httpx.ByteStream(f'<head><meta name="citation_doi" content="{doi}"></head>'.encode()),
                )
            return httpx.Response(403)
        if host == "api.crossref.org":
            item = {
                "title": [title], "DOI": doi, "author": [{"given": "Ada", "family": "Example"}],
                "published": {"date-parts": [[2021]]}, "container-title": ["Journal of Open Data"],
            }
            if doi_hint in {"title", "ambiguous_title"}:
                assert request.url.params["query.bibliographic"] == title
                if doi_hint == "ambiguous_title":
                    chapter = {"title": ["A Study of Open-Data"], "DOI": "10.4321/chapter"}
                    return json_response({"message": {"items": [item, chapter]}})
                return json_response({"message": {"items": [{"title": ["Different study"], "DOI": "10.4321/other"}, item]}})
            assert request.url.path == f"/works/{doi}"
            return json_response({"message": item})
        if host == "api.openalex.org":
            work = {
                "title": title, "doi": f"https://doi.org/{doi}", "abstract_inverted_index": {"Abstract": [0], "text.": [1]},
                "open_access": {"is_oa": True},
                "best_oa_location": {"is_oa": True, "landing_page_url": "https://repository.test/article"},
            }
            if doi_hint == "ambiguous_title":
                assert request.url.params["search"] == title
                work.update(
                    authorships=[{"author": {"display_name": "Ada Example"}}], publication_year=2021,
                    primary_location={"source": {"display_name": "Journal of Open Data"}},
                )
                return json_response({"results": [work]})
            assert request.url.path == f"/works/https://doi.org/{doi}"
            return json_response(work)
        assert host == "repository.test"
        return httpx.Response(
            200, headers={"Content-Type": "text/html"},
            stream=httpx.ByteStream(
                f'<head><meta name="citation_doi" content="{doi}"></head>'
                '<main><p>Abstract section</p><section itemprop="articleBody"><section>Paper methods.</section>'
                'Paper results.</section><p>Related links</p></main>'.encode(),
            ),
        )

    hosts = ("www.researchgate.net", "api.crossref.org", "api.openalex.org", "repository.test")
    mock_fetch({host: ["1.1.1.1"] for host in hosts}, handle)
    suffix = f"?doi={doi}" if doi_hint == "url" else ""
    instructions, context = asyncio.run(link_sources.link_context(
        f"https://www.researchgate.net/publication/123_A_Study_of_Open_Data{suffix}", 1,
    ))
    result, = json.loads(context.split("\n", 1)[1])
    assert result["method"] == "academic" and result["outcome"] == "partial"
    assert result["http_status"] == (200 if doi_hint == "page" else 403)
    assert result["title"] == title and result["doi"] == doi
    assert result["authors"] == ["Ada Example"] and result["year"] == 2021 and result["venue"] == "Journal of Open Data"
    assert result["abstract"] == "Abstract text." and not result["text"]
    assert result["full_text_excerpt"] == "Paper methods. Paper results."
    assert [source["kind"] for source in result["academic_sources"]] == ["metadata", "abstract", "full_text_excerpt"]
    assert "An abstract is not full text" in instructions
    assert [host for host, _ in episode] == [
        "www.researchgate.net", "api.crossref.org", "api.openalex.org", "repository.test",
    ]


@pytest.mark.parametrize("linked_slug", ["Ada-Example-12", "Ada-Example-13"])
def test_researchgate_author_fallback_requires_exact_profile(mock_fetch, linked_slug):
    profile = "https://www.researchgate.net/profile/Ada-Example-12"
    identifier = "0000-0001-2345-678X"
    paths = []

    def handle(request):
        if request.headers["host"] == "www.researchgate.net":
            return httpx.Response(403)
        path = request.url.path
        paths.append(path)
        if path == "/v3.0/search/":
            assert request.url.params["q"] == 'given-names:"Ada" AND family-name:"Example"'
            payload = {"result": [{"orcid-identifier": {"path": identifier}}]}
        elif path.endswith("/researcher-urls"):
            payload = {"researcher-url": [{"url": {"value": f"https://researchgate.net/profile/{linked_slug}/"}}]}
        else:
            assert path == f"/v3.0/{identifier}/works"
            payload = {"group": [{"work-summary": [{"title": {"title": {"value": "Research on open data"}}}]}]}
        return httpx.Response(
            200, headers={"Content-Type": "application/json"},
            stream=httpx.ByteStream(json.dumps(payload).encode()),
        )

    mock_fetch({"www.researchgate.net": ["1.1.1.1"], "pub.orcid.org": ["1.1.1.1"]}, handle)
    result = asyncio.run(link_sources.retrieve_link(httpx.URL(profile)))
    assert result["http_status"] == 403
    if linked_slug == "Ada-Example-12":
        assert result["method"] == "academic" and result["outcome"] == "partial"
        assert "Research on open data" in result["text"]
        assert paths[-1].endswith("/works")
    else:
        assert result["outcome"] == "failed" and not result["text"]
        assert len(paths) == 2


def test_researchgate_fallback_rejects_ambiguous_titles(mock_fetch):
    calls = []

    def handle(request):
        calls.append(request.headers["host"])
        if len(calls) == 1:
            return httpx.Response(403)
        items = [
            {"title": ["Shared Title"], "DOI": doi} for doi in ("10.4321/first", "10.4321/second")
        ]
        return httpx.Response(
            200, headers={"Content-Type": "application/json"},
            stream=httpx.ByteStream(json.dumps({"message": {"items": items}}).encode()),
        )

    mock_fetch({"www.researchgate.net": ["1.1.1.1"], "api.crossref.org": ["1.1.1.1"]}, handle)
    result = asyncio.run(link_sources.retrieve_link(httpx.URL("https://www.researchgate.net/publication/123_Shared_Title")))
    assert result["outcome"] == "failed" and "academic_sources" not in result
    assert calls == ["www.researchgate.net", "api.crossref.org"]


def test_open_access_redirect_cannot_connect_to_private_address(mock_fetch):
    from app.services.link_scholar import fetch_open_text

    seen = []

    def handle(request):
        seen.append(request.headers["host"])
        return httpx.Response(302, headers={"Location": "https://private.test/article.pdf"})

    mock_fetch({"repository.test": ["1.1.1.1"], "private.test": ["127.0.0.1"]}, handle)
    assert asyncio.run(fetch_open_text(
        "https://repository.test/article", "Public study", "10.4321/example", link_sources.RetrievalOptions(),
    )) is None
    assert seen == ["repository.test"]


@pytest.mark.parametrize(("status", "cause", "kind"), [
    (401, "", "blocked"),
    (403, "", "blocked"),
    (429, "", "rate_limited"),
    (404, "", "not_found"),
    (410, "", "not_found"),
    (500, "", "server_error"),
    (502, "", "server_error"),
    (503, "", "server_error"),
    (None, "timeout", "timeout"),
    (None, "policy", "policy_denied"),
    (None, "dns", "not_found"),
    (200, "", "empty_content"),
])
def test_classify_retrieval_error_without_network(status, cause, kind):
    failure = link_sources.classify_retrieval_error(status, cause=cause)
    assert failure["error_type"] == kind
    assert failure["reason"]
    if cause == "dns":
        assert "domain could not be resolved" in failure["reason"]
    advice = failure["suggested_next_step"]
    assert "paste" in advice.lower() and ("screenshot" in advice or "PDF" in advice)
    if status == 403:
        assert failure["reason"] == "The site restricts automated access."
        assert advice == "Paste the page text or upload a PDF or screenshot."


@pytest.mark.parametrize(("status", "headers", "title", "enabled", "kind"), [
    (403, {"Server": "cloudflare", "CF-Mitigated": "challenge"}, "", True, "blocked"),
    (429, {}, "", True, "rate_limited"),
    (200, {}, "Just a moment...", True, "blocked"),
    (200, {"CF-Mitigated": "challenge"}, "", True, "blocked"),
    (200, {}, "", False, "empty_content"),
    (200, {}, "", True, None),
])
def test_browser_rendering_respects_access_denials_and_opt_in(
    mock_fetch, monkeypatch, status, headers, title, enabled, kind,
):
    from app.services import link_browser

    render = AsyncMock(return_value=(("Rendered article", "Usable article body. " * 15), None))
    monkeypatch.setattr(link_browser, "render_page", render)
    mock_fetch({"public.test": ["1.1.1.1"]}, lambda request: httpx.Response(
        status, headers={"Content-Type": "text/html", **headers},
        stream=httpx.ByteStream(f"<title>{title}</title><main></main><script>loadArticle()</script>".encode()),
    ))
    options = link_sources.RetrievalOptions(browser_enabled=True) if enabled else None
    result = asyncio.run(link_sources.retrieve_link(httpx.URL("https://public.test/"), options=options))
    assert result["status_code"] == result["http_status"] == status
    if kind is None:
        render.assert_awaited_once()
        assert result["content_retrieved"] is True
        assert result["outcome"] == "success"
        assert result["warnings"] == []
    else:
        render.assert_not_called()
        assert result["content_retrieved"] is False
        assert result["error_type"] == kind
        assert result["outcome"] == "failed"
        assert result["warnings"]
        assert "paste" in result["suggested_next_step"].lower()
        assert all(item in result["suggested_next_step"] for item in ("screenshot", "PDF"))


def test_successful_page_source_has_body_and_no_failure_instruction(mock_fetch):
    mock_fetch({"public.test": ["1.1.1.1"]}, lambda request: httpx.Response(
        200, headers={"Content-Type": "text/plain"}, stream=httpx.ByteStream(b"Readable article body."),
    ))
    instructions, block = asyncio.run(link_sources.link_context("https://public.test/", 1))
    source, = json.loads(block.split("\n", 1)[1])
    assert source["content_retrieved"] is True
    assert source["text"] == "Readable article body."
    assert source["outcome"] == "success"
    assert source["http_status"] == 200
    assert source["warnings"] == []
    assert "error_type" not in source
    assert "content could not be retrieved" not in instructions


def test_blocked_author_source_separates_unconfirmed_public_record(mock_fetch, monkeypatch):
    from app.services import link_scholar

    async def supplement(url, result, options):
        result.update(
            method="academic", outcome="partial", text="Third-party work title",
            academic_sources=[{"provider": "ORCID", "url": "https://orcid.org/example", "kind": "metadata"}],
        )

    monkeypatch.setattr(link_scholar, "supplement_author_profile", supplement)
    mock_fetch({"www.researchgate.net": ["1.1.1.1"]}, lambda request: httpx.Response(403))
    instructions, block = asyncio.run(link_sources.link_context(
        "https://www.researchgate.net/profile/Ada-Example-12", 1,
    ))
    source, = json.loads(block.split("\n", 1)[1])
    assert source["content_retrieved"] is False
    assert source["error_type"] == "blocked"
    assert source["outcome"] == "partial"
    assert source["http_status"] == 403
    assert "HTTP 403" in source["warnings"]
    assert not source["text"]
    supplement_result = source["supplementary_sources"]
    assert supplement_result["identity_confirmed"] is False
    assert supplement_result["text"] == "Third-party work title"
    assert "content could not be retrieved" in instructions
    assert "do not infer or invent its contents or claim to have read that original URL" in instructions
    assert source["public_search_keywords"] == "Ada Example"
    assert "public web search tool (web_search_preview) automatically" in instructions
    assert "institutional pages, and publications" in instructions
    assert "original URL was not read directly, including HTTP 403" in instructions
    assert "identity link comes from public records and has not been confirmed by the user" in instructions


@pytest.mark.parametrize(("status", "cause", "kind"), [
    (401, "", "blocked"), (410, "", "not_found"), (503, "", "server_error"),
    (None, "timeout", "timeout"), (None, "policy", "policy_denied"), (None, "dns", "not_found"),
])
def test_retrieval_exposes_failure_fields(mock_fetch, monkeypatch, status, cause, kind):
    import socket

    def handle(request):
        if cause == "timeout":
            raise httpx.ReadTimeout("Simulated timeout")
        return httpx.Response(status)

    mock_fetch({"public.test": ["127.0.0.1" if cause == "policy" else "1.1.1.1"]}, handle)
    if cause == "dns":
        async def resolve(*args, **kwargs):
            raise socket.gaierror(socket.EAI_NONAME, "Simulated DNS failure")

        monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", resolve)
    result = asyncio.run(link_sources.retrieve_link(httpx.URL("https://public.test/")))
    assert result["status_code"] == result["http_status"] == status
    assert result["content_retrieved"] is False
    assert result["error_type"] == kind
    assert "paste" in result["suggested_next_step"].lower()
    assert all(item in result["suggested_next_step"] for item in ("screenshot", "PDF"))


def test_link_context_appends_the_same_sources_it_serializes(monkeypatch):
    calls = []

    async def retrieve(url, save_image, options):
        calls.append(str(url))
        return {"url": str(url), "outcome": "failed", "http_status": 403}

    monkeypatch.setattr(link_sources, "retrieve_link", retrieve)
    first = "https://public.test/first"
    second = "https://public.test/second"
    text = f"{first} {second} {first}"
    existing = {"url": "https://public.test/existing"}
    sources = [existing]

    async def collect():
        before = await link_sources.link_context(text, 3)
        after = await link_sources.link_context(text, 3, sources_out=sources)
        return before, after

    before, after = asyncio.run(collect())
    assert before == after
    assert sources[0] is existing
    assert sources[1:] == json.loads(after[1].split("\n", 1)[1])
    assert [source["url"] for source in sources[1:]] == [first, second]
    assert all(source["content_retrieved"] is False for source in sources[1:])
    assert calls == [first, second, first, second]

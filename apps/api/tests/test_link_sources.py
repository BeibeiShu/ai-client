import asyncio
import json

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
    assert asyncio.run(link_sources.fetch_link(httpx.URL("https://public.test/"))) is None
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
    assert asyncio.run(link_sources.fetch_link(httpx.URL("https://public.test/"))) == {
        "url": "https://public.test/article", "title": "Daily & Local", "text": "Headline Story text.",
    }


def test_fetch_keeps_readable_prefix_of_oversized_response(mock_fetch, monkeypatch):
    monkeypatch.setattr(link_sources, "MAX_RESPONSE_BYTES", 15)
    mock_fetch({"public.test": ["1.1.1.1"]}, lambda request: httpx.Response(
        200, headers={"Content-Type": "text/html"}, stream=httpx.ByteStream(b"<p>Article</p> Discarded"),
    ))
    assert asyncio.run(link_sources.fetch_link(httpx.URL("http://public.test/"))) == {
        "url": "http://public.test/", "title": "public.test", "text": "Article",
    }


def test_fetch_reports_when_response_prefix_has_no_readable_text(mock_fetch, monkeypatch, caplog):
    monkeypatch.setattr(link_sources, "MAX_RESPONSE_BYTES", 15)
    mock_fetch({"public.test": ["1.1.1.1"]}, lambda request: httpx.Response(
        200, headers={"Content-Type": "text/html"}, stream=httpx.ByteStream(b"<script>blocked</script><p>Article</p>"),
    ))
    assert asyncio.run(link_sources.fetch_link(httpx.URL("http://public.test/"))) is None
    assert "no readable text within the response limit" in caplog.text


def test_fetch_logs_http_denial_without_url(mock_fetch, caplog):
    mock_fetch({"public.test": ["1.1.1.1"]}, lambda request: httpx.Response(403))
    assert asyncio.run(link_sources.fetch_link(httpx.URL("https://public.test/?token=redacted-example"))) is None
    assert "HTTP 403" in caplog.text
    assert "redacted-example" not in caplog.text


def test_fetch_times_out_during_resolution(monkeypatch):
    async def resolve(url):
        await asyncio.Event().wait()

    monkeypatch.setattr(link_sources, "resolve_public", resolve)
    monkeypatch.setattr(link_sources, "FETCH_TIMEOUT", 0.01)
    assert asyncio.run(link_sources.fetch_link(httpx.URL("https://public.test/"))) is None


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

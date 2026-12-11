import asyncio
import shutil
from contextlib import suppress
from pathlib import Path
from shlex import quote
from tempfile import TemporaryDirectory

import httpx

from app.services.link_sources import (
    FETCH_ERRORS,
    RetrievalOptions,
    checked_response,
    read_prefix,
)

_browser_slot = asyncio.Semaphore(1)


async def render_page(
    url: httpx.URL, html: str, options: RetrievalOptions,
) -> tuple[tuple[str, str] | None, str | None]:
    try:
        from playwright.async_api import Error, async_playwright
        from playwright.async_api import TimeoutError as BrowserTimeout
    except ImportError:
        return None, "Playwright is unavailable."
    bwrap = shutil.which("bwrap")
    if not bwrap:
        return None, "Browser network isolation is unavailable."
    try:
        async with asyncio.timeout(options.timeout), _browser_slot, async_playwright() as playwright:
            executable = Path(playwright.chromium.executable_path)
            if not executable.is_file():
                return None, "Playwright Chromium is unavailable."
            with TemporaryDirectory(prefix="aiclient-web-") as directory:
                launcher = Path(directory) / "chromium"
                launcher.write_text(
                    f'#!/bin/sh\nexec {quote(bwrap)} --unshare-net --die-with-parent '
                    f'--ro-bind / / --bind /tmp /tmp --setenv XDG_CONFIG_HOME {quote(directory)} '
                    f'-- {quote(str(executable))} "$@"\n',
                    encoding="utf-8",
                )
                launcher.chmod(0o700)
                browser = await playwright.chromium.launch(executable_path=str(launcher), chromium_sandbox=True)
                try:
                    return await render_in_browser(browser, url, html, options, BrowserTimeout), None
                finally:
                    await browser.close()
    except Error as error:
        if "No usable sandbox" in str(error):
            return None, "Chromium sandbox is unavailable under the host security policy."
        return None, "Browser rendering failed or timed out."
    except (OSError, TimeoutError):
        return None, "Browser rendering failed or timed out."


async def render_in_browser(
    browser, url: httpx.URL, html: str, options: RetrievalOptions, browser_timeout: type[Exception],
) -> tuple[str, str]:
    context = await browser.new_context(service_workers="block", accept_downloads=False)
    remaining = 8
    document_served = False
    try:
        page = await context.new_page()

        async def route_request(route):
            nonlocal remaining, document_served
            request = route.request
            if (
                request.method == "GET" and request.is_navigation_request() and not document_served
                and request.url == str(url) and request.frame == page.main_frame
            ):
                document_served = True
                await route.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)
                return
            if request.method == "GET" and request.resource_type in {"script", "xhr", "fetch"} and remaining > 0:
                try:
                    target = httpx.URL(request.url)
                    if (target.scheme, target.host, target.port) == (url.scheme, url.host, url.port):
                        remaining -= 1
                        async with checked_response(target, "*/*", options=options, same_origin=True) as (_, response, mime):
                            if response.is_success and response.headers.get("content-encoding", "identity") == "identity":
                                content, truncated = await read_prefix(response, options.max_bytes)
                                if not truncated:
                                    await route.fulfill(status=200, content_type=mime or "text/plain", body=content)
                                    return
                except FETCH_ERRORS:
                    pass
            await route.abort()

        await context.route("**/*", route_request)
        await page.goto(str(url), wait_until="domcontentloaded", timeout=options.timeout * 1000)
        with suppress(browser_timeout):
            await page.wait_for_function(
                """() => (document.querySelector('main, article, [role=main]') ?? document.body)
                    ?.innerText.trim().length >= 180""",
                timeout=min(1200, options.timeout * 250),
            )
        title, text = await page.evaluate(
            """limit => {
                const root = document.querySelector('main, article, [role=main]') ?? document.body;
                const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
                const chunks = [];
                let size = 0;
                let node;
                while (size < limit && (node = walker.nextNode())) {
                    const element = node.parentElement;
                    if (!element || element.closest('nav, footer, aside, form, script, style, noscript, '
                        + '[hidden], [aria-hidden=true], [role=navigation], .advertisement, .cookie-banner')
                        || !element.getClientRects().length || getComputedStyle(element).visibility === 'hidden')
                        continue;
                    const chunk = node.textContent.trim().slice(0, limit - size);
                    if (chunk) { chunks.push(chunk); size += chunk.length + 1; }
                }
                return [document.title.slice(0, 200), chunks.join(' ')];
            }""",
            options.max_chars + 1,
        )
        return " ".join(title.split()), " ".join(text.split())
    finally:
        await context.close()

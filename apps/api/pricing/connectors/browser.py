"""Render successful public responses only. All browser I/O goes through SafeHTTPClient."""

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from .base import AccessLimited, ConnectorError, NetworkUnavailable, RequestTimeout
from .http import MAX_RESPONSE_BYTES

_slot = threading.BoundedSemaphore(1)
_browser_state = threading.local()
_browser_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="public-browser")


def navigate_public(client, url):
    """Read a public page in a normal browser, restricted to the connector's hosts."""
    # Playwright's synchronous API keeps an event loop on its thread. Keep it
    # separate from Django's synchronous database connections.
    return _browser_executor.submit(_navigate_public, client, url).result()


def _navigate_public(client, url):
    from playwright.sync_api import Error, TimeoutError, sync_playwright

    client.validate_url(url)
    client._validate_public_dns(urlsplit(url).hostname or "")
    client._wait_for_host(urlsplit(url).hostname or "")
    state = getattr(_browser_state, "state", None)
    try:
        if state is None:
            playwright = sync_playwright().start()
            browser = playwright.chromium.launch(headless=True)
            context = browser.new_context(service_workers="block", locale="pt-BR")

            def restrict(route):
                request = route.request
                if request.method not in {"GET", "HEAD"} or request.resource_type in {
                    "image",
                    "media",
                    "font",
                }:
                    return route.abort()
                try:
                    client.validate_url(request.url)
                except ConnectorError:
                    return route.abort()
                return route.continue_()

            context.route("**/*", restrict)
            context.route_web_socket("**/*", lambda ws: ws.close())
            state = (playwright, browser, context)
            _browser_state.state = state
        page = state[2].new_page()
        try:
            response = page.goto(url, wait_until="domcontentloaded", timeout=30000)
            client.validate_url(page.url)
            if response and response.status in {403, 405, 429}:
                raise AccessLimited(response.status, "O mercado limitou o acesso pelo navegador.")
            if not response or response.status >= 500:
                raise NetworkUnavailable("O mercado não retornou uma página válida.")
            body = page.content().encode()
            if len(body) > MAX_RESPONSE_BYTES:
                raise ConnectorError("A página excedeu o tamanho permitido.")
            return body, page.url, response.status
        finally:
            page.close()
    except TimeoutError as error:
        raise RequestTimeout("O navegador excedeu o tempo de resposta.") from error
    except Error as error:
        if state:
            try:
                state[1].close()
                state[0].stop()
            except Error:
                pass
        _browser_state.state = None
        raise NetworkUnavailable("O navegador não conseguiu acessar a página pública.") from error


def render(client, url, html, selector):
    if os.getenv("BUSCA_PLAYWRIGHT") != "1":
        return html
    client.validate_url(url)
    from playwright.sync_api import Error, sync_playwright

    with _slot:
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(headless=True)
                try:
                    context = browser.new_context(service_workers="block", locale="pt-BR")
                    context.route_web_socket("**/*", lambda ws: ws.close())
                    page = context.new_page()
                    limited = []
                    remaining = 8

                    def respond(route):
                        nonlocal remaining
                        request = route.request
                        if request.method != "GET" or limited:
                            return route.abort()
                        if (
                            request.resource_type == "document"
                            and request.url == url
                            and request.frame == page.main_frame
                        ):
                            return route.fulfill(body=html, content_type="text/html; charset=utf-8")
                        parts = urlsplit(request.url)
                        if (
                            remaining <= 0
                            or parts.hostname != urlsplit(url).hostname
                            or request.resource_type != "script"
                            or not parts.path.startswith("/_next/static/")
                            or not parts.path.endswith(".js")
                        ):
                            return route.abort()
                        remaining -= 1
                        try:
                            payload, _, _ = client.get(request.url, max_bytes=2 * 1024 * 1024)
                        except AccessLimited as exc:
                            limited.append(exc)
                            return route.abort()
                        except ConnectorError:
                            return route.abort()
                        return route.fulfill(body=payload, content_type="application/javascript")

                    context.route("**/*", respond)
                    page.goto(url, wait_until="commit", timeout=8000)
                    try:
                        page.wait_for_selector(selector, state="attached", timeout=4500)
                    except Error:
                        if limited:
                            raise limited[0] from None
                        return html
                    if limited:
                        raise limited[0]
                    if page.url != url:
                        return html
                    body = page.content().encode()
                    return body if len(body) <= MAX_RESPONSE_BYTES else html
                finally:
                    browser.close()
        except Error as error:
            raise ConnectorError("O navegador não conseguiu renderizar a página.") from error

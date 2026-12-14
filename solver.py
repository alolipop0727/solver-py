"""Core Cloudflare Turnstile solving logic.

Technique (same one used by the public implementations this is modelled
on, e.g. Theyka/Turnstile-Solver): navigate the browser to the *real*
target URL, but answer that navigation with request interception and a
minimal page that hosts the Turnstile widget for `sitekey`. The document
origin is still the target hostname, so Cloudflare accepts the widget and
issues a token bound to that hostname. The token is read back from the
hidden `cf-turnstile-response` field or from the widget callback.

No browser is injected into the target site; the real site is never
loaded (only its origin is used as the document base).

`patchright` is imported lazily so this module can be imported and its
pure helpers unit-tested without the browser stack installed.
"""
from __future__ import annotations

import asyncio
import contextlib
import html
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit, urlunsplit

from config import Config

TURNSTILE_SCRIPT = "https://challenges.cloudflare.com/turnstile/v0/api.js"

_WIDGET_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>turnstile</title>
<script>
window.__tsToken = "";
window.__tsError = null;
function __tsCb(token) { window.__tsToken = token; }
function __tsErr(code) { window.__tsError = String(code); }
</script>
<script src="__SCRIPT__" async defer></script>
</head>
<body style="margin:0;padding:8px">
<div class="cf-turnstile" data-sitekey="__SITEKEY__" data-callback="__tsCb" data-error-callback="__tsErr"__EXTRA__></div>
</body>
</html>
"""


# --------------------------------------------------------------------------
# Pure helpers (no browser, unit-testable)
# --------------------------------------------------------------------------

def normalise_url(url: str) -> str:
    """Return an absolute http(s) URL with a non-empty path.

    The same string is later used both for `page.route(...)` and
    `page.goto(...)`, so interception always matches the navigation.
    """
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(f"url must be an absolute http(s) URL, got {url!r}")
    path = parts.path or "/"
    return urlunsplit((parts.scheme, parts.netloc, path, parts.query, parts.fragment))


def _attr(value: str) -> str:
    return html.escape(str(value), quote=True)


def build_widget_html(sitekey: str, action: Optional[str] = None,
                      cdata: Optional[str] = None) -> str:
    """Render the interception page that mounts the widget for `sitekey`."""
    if not sitekey:
        raise ValueError("sitekey must be a non-empty string")
    extra = ""
    if action:
        extra += f' data-action="{_attr(action)}"'
    if cdata:
        extra += f' data-cdata="{_attr(cdata)}"'
    return (
        _WIDGET_HTML
        .replace("__SCRIPT__", TURNSTILE_SCRIPT)
        .replace("__SITEKEY__", _attr(sitekey))
        .replace("__EXTRA__", extra)
    )


def is_plausible_token(token: Any) -> bool:
    """Reject empty/whitespace junk. Real tokens are long opaque strings."""
    if not isinstance(token, str):
        return False
    token = token.strip()
    return len(token) >= 20 and not any(ch.isspace() for ch in token)


def parse_proxy(line: str) -> Optional[Dict[str, str]]:
    """Parse one proxy line into a Playwright proxy dict.

    Accepted forms:
        host:port
        host:port:user:pass
        scheme://host:port
        scheme://user:pass@host:port
        scheme://host:port:user:pass
    """
    line = (line or "").strip()
    if not line or line.startswith("#"):
        return None

    if "://" in line:
        scheme, rest = line.split("://", 1)
    else:
        scheme, rest = "http", line

    if "@" in rest:
        creds, hostport = rest.rsplit("@", 1)
        user, _, password = creds.partition(":")
        proxy = {"server": f"{scheme}://{hostport}"}
        if user:
            proxy["username"] = user
        if password:
            proxy["password"] = password
        return proxy

    parts = rest.split(":")
    if len(parts) == 2:
        return {"server": f"{scheme}://{parts[0]}:{parts[1]}"}
    if len(parts) == 4:
        return {
            "server": f"{scheme}://{parts[0]}:{parts[1]}",
            "username": parts[2],
            "password": parts[3],
        }
    if len(parts) == 3:
        return {
            "server": f"{scheme}://{parts[0]}:{parts[1]}",
            "username": parts[2],
        }
    raise ValueError(f"unsupported proxy format: {line!r}")


def load_proxies(path: Optional[str]) -> List[Dict[str, str]]:
    if not path:
        return []
    proxies: List[Dict[str, str]] = []
    with open(path, "r", encoding="utf-8") as fh:
        for raw in fh:
            proxy = parse_proxy(raw)
            if proxy:
                proxies.append(proxy)
    return proxies


# --------------------------------------------------------------------------
# Result / solver
# --------------------------------------------------------------------------

@dataclass
class TurnstileResult:
    token: Optional[str]
    elapsed_time: float
    status: str                  # "ok" | "fail"
    error: Optional[str] = None


async def launch_browser(playwright: Any, cfg: Config) -> Any:
    """Launch a browser, falling back to bundled chromium if the channel is absent."""
    kwargs: Dict[str, Any] = {
        "headless": cfg.headless,
        "args": list(cfg.extra_args),
    }
    if cfg.browser_channel:
        try:
            return await playwright.chromium.launch(channel=cfg.browser_channel, **kwargs)
        except Exception as exc:  # channel not installed -> bundled chromium
            if cfg.debug:
                print(f"[solver] channel {cfg.browser_channel!r} unavailable "
                      f"({exc}); using bundled chromium")
    return await playwright.chromium.launch(**kwargs)


class TurnstileSolver:
    def __init__(self, cfg: Config, proxy: Optional[Dict[str, str]] = None,
                 debug: Optional[bool] = None):
        self.cfg = cfg
        self.proxy = proxy
        self.debug = cfg.debug if debug is None else debug

    def _log(self, message: str) -> None:
        if self.debug:
            print(f"[solver] {message}")

    async def new_context(self, browser: Any) -> Any:
        kwargs: Dict[str, Any] = {}
        if self.cfg.user_agent:
            kwargs["user_agent"] = self.cfg.user_agent
        if self.proxy:
            kwargs["proxy"] = self.proxy
        return await browser.new_context(**kwargs)

    async def solve(self, url: str, sitekey: str,
                    action: Optional[str] = None,
                    cdata: Optional[str] = None) -> TurnstileResult:
        """Standalone solve: owns the browser lifecycle."""
        from patchright.async_api import async_playwright

        start = time.time()
        playwright = await async_playwright().start()
        browser = None
        context = None
        try:
            browser = await launch_browser(playwright, self.cfg)
            context = await self.new_context(browser)
            return await self.solve_in_context(context, url, sitekey, action, cdata)
        except Exception as exc:
            return TurnstileResult(None, round(time.time() - start, 3), "fail", repr(exc))
        finally:
            if context is not None:
                with contextlib.suppress(Exception):
                    await context.close()
            if browser is not None:
                with contextlib.suppress(Exception):
                    await browser.close()
            with contextlib.suppress(Exception):
                await playwright.stop()

    async def solve_in_context(self, context: Any, url: str, sitekey: str,
                               action: Optional[str] = None,
                               cdata: Optional[str] = None) -> TurnstileResult:
        start = time.time()
        page = await context.new_page()
        try:
            return await self._solve_on_page(page, url, sitekey, action, cdata, start)
        finally:
            with contextlib.suppress(Exception):
                await page.close()

    async def _solve_on_page(self, page: Any, url: str, sitekey: str,
                             action: Optional[str], cdata: Optional[str],
                             start: float) -> TurnstileResult:
        target = normalise_url(url)
        body = build_widget_html(sitekey, action, cdata)

        async def fulfil(route: Any) -> None:
            await route.fulfill(
                status=200,
                content_type="text/html; charset=utf-8",
                body=body,
            )

        self._log(f"navigate {target} sitekey={sitekey} action={action} cdata={cdata}")
        await page.route(target, fulfil)
        try:
            await page.goto(target, wait_until="domcontentloaded",
                            timeout=self.cfg.nav_timeout_ms)
        except Exception as exc:
            return TurnstileResult(None, round(time.time() - start, 3), "fail",
                                   f"navigation failed: {exc}")

        # Wait for the widget iframe; a timeout here is not fatal, the poll
        # loop below still reads whatever the widget produces.
        with contextlib.suppress(Exception):
            await page.wait_for_selector(
                'iframe[src*="challenges.cloudflare.com"]',
                timeout=self.cfg.widget_timeout_ms,
            )

        token, error = await self._poll_token(page)
        elapsed = round(time.time() - start, 3)
        if token:
            self._log(f"token {token[:24]}... in {elapsed}s")
            return TurnstileResult(token, elapsed, "ok")
        return TurnstileResult(None, elapsed, "fail", error or "no token produced")

    async def _read_token(self, page: Any) -> str:
        try:
            value = await page.evaluate(
                "() => window.__tsToken"
                " || (document.querySelector('[name=cf-turnstile-response]') || {}).value"
                " || (window.turnstile && window.turnstile.getResponse"
                "     ? window.turnstile.getResponse() : '')"
                " || ''"
            )
            return value if isinstance(value, str) else ""
        except Exception:
            return ""

    async def _read_error(self, page: Any) -> str:
        try:
            value = await page.evaluate("() => window.__tsError || ''")
            return value if isinstance(value, str) else ""
        except Exception:
            return ""

    async def _click_widget(self, page: Any, attempt: int) -> None:
        # Primary: click the widget box. Its centre lands on the nested
        # cross-origin iframe that holds the checkbox.
        with contextlib.suppress(Exception):
            await page.locator(".cf-turnstile").click(timeout=1_000)

        # Every third attempt also try the checkbox inside any Turnstile
        # frame directly (covers nested / shadow layouts).
        if attempt % 3 == 2:
            for frame in page.frames:
                if "challenges.cloudflare.com" not in (frame.url or ""):
                    continue
                with contextlib.suppress(Exception):
                    await frame.locator("input[type=checkbox]").click(timeout=500)

    async def _poll_token(self, page: Any) -> tuple[Optional[str], Optional[str]]:
        last_error: Optional[str] = None
        for attempt in range(self.cfg.max_attempts):
            token = await self._read_token(page)
            if is_plausible_token(token):
                return token.strip(), None

            error = await self._read_error(page)
            if error:
                last_error = error
                self._log(f"widget error {error!r} on attempt {attempt + 1}")

            self._log(f"attempt {attempt + 1}/{self.cfg.max_attempts}: no token yet")
            await self._click_widget(page, attempt)
            await asyncio.sleep(self.cfg.poll_delay)

        return None, last_error


async def solve_once(url: str, sitekey: str, cfg: Config,
                     action: Optional[str] = None,
                     cdata: Optional[str] = None,
                     proxy: Optional[Dict[str, str]] = None) -> TurnstileResult:
    """Convenience wrapper used by the CLI."""
    solver = TurnstileSolver(cfg, proxy=proxy)
    return await solver.solve(url, sitekey, action, cdata)

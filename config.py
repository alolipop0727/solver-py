"""Central configuration for the Turnstile solver.

Every environment/build dependent knob lives here and nowhere else.
Override with environment variables or CLI flags; the rest of the code
reads only from a Config instance.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, replace
from typing import Optional, Tuple


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return int(raw)


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return float(raw)


def _env_str(name: str, default: Optional[str]) -> Optional[str]:
    raw = os.environ.get(name)
    if raw is None:
        return default
    raw = raw.strip()
    return raw or None


@dataclass(frozen=True)
class Config:
    # --- HTTP API ---
    host: str = "127.0.0.1"
    port: int = 8191
    pool_size: int = 1                 # concurrent solve slots (browser instances)
    task_ttl: float = 600.0            # seconds a finished task stays in memory

    # --- Browser ---
    # "chrome" / "msedge" use an installed system browser (recommended by
    # patchright); None uses the chromium bundled with `patchright install`.
    browser_channel: Optional[str] = "chrome"
    headless: bool = True
    user_agent: Optional[str] = None   # None = let the browser report its own UA
    # --no-sandbox is required inside most containers. Drop it on a desktop
    # if you care about the browser sandbox.
    extra_args: Tuple[str, ...] = ("--no-sandbox",)

    # --- Solve loop ---
    max_attempts: int = 15             # poll iterations before declaring failure
    poll_delay: float = 0.5            # seconds between poll iterations
    nav_timeout_ms: int = 30_000       # page.goto timeout
    widget_timeout_ms: int = 10_000    # time allowed for the widget iframe to appear

    # --- Proxy (optional) ---
    proxies_file: Optional[str] = None  # one proxy per line

    # --- Misc ---
    debug: bool = False

    @classmethod
    def from_env(cls) -> "Config":
        base = cls()
        return replace(
            base,
            host=_env_str("TS_HOST", base.host) or base.host,
            port=_env_int("TS_PORT", base.port),
            pool_size=max(1, _env_int("TS_POOL_SIZE", base.pool_size)),
            task_ttl=_env_float("TS_TASK_TTL", base.task_ttl),
            browser_channel=_env_str("TS_BROWSER_CHANNEL", base.browser_channel),
            headless=_env_bool("TS_HEADLESS", base.headless),
            user_agent=_env_str("TS_USER_AGENT", base.user_agent),
            max_attempts=max(1, _env_int("TS_MAX_ATTEMPTS", base.max_attempts)),
            poll_delay=_env_float("TS_POLL_DELAY", base.poll_delay),
            nav_timeout_ms=_env_int("TS_NAV_TIMEOUT_MS", base.nav_timeout_ms),
            widget_timeout_ms=_env_int("TS_WIDGET_TIMEOUT_MS", base.widget_timeout_ms),
            proxies_file=_env_str("TS_PROXIES_FILE", base.proxies_file),
            debug=_env_bool("TS_DEBUG", base.debug),
        )


def load() -> Config:
    return Config.from_env()

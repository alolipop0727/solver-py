"""Offline checks for the pure parts of the solver (no browser required).

Run: python verify.py
Exits non-zero on the first failed assertion.
"""
from __future__ import annotations

import sys

import solver
from config import Config


def check_normalise_url() -> None:
    assert solver.normalise_url("https://example.com") == "https://example.com/"
    assert solver.normalise_url("https://example.com/") == "https://example.com/"
    assert (solver.normalise_url("https://a.test/login?next=/x")
            == "https://a.test/login?next=/x")
    for bad in ("example.com", "ftp://x.test", "https://", ""):
        try:
            solver.normalise_url(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"expected ValueError for {bad!r}")


def check_widget_html() -> None:
    body = solver.build_widget_html("0xABC", action="login", cdata="c1")
    assert 'data-sitekey="0xABC"' in body
    assert 'data-action="login"' in body
    assert 'data-cdata="c1"' in body
    assert "challenges.cloudflare.com/turnstile/v0/api.js" in body
    assert "data-callback=\"__tsCb\"" in body
    # injection attempt must be escaped, not break the attribute
    escaped = solver.build_widget_html('a"b')
    assert 'data-sitekey="a&quot;b"' in escaped
    for bad in ("",):
        try:
            solver.build_widget_html(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"expected ValueError for sitekey {bad!r}")


def check_plausible_token() -> None:
    assert solver.is_plausible_token("0." + "a" * 100)
    assert not solver.is_plausible_token("")
    assert not solver.is_plausible_token("short")
    assert not solver.is_plausible_token("has space " + "a" * 40)
    assert not solver.is_plausible_token(None)


def check_proxy_parsing() -> None:
    assert solver.parse_proxy("1.2.3.4:8080") == {"server": "http://1.2.3.4:8080"}
    assert solver.parse_proxy("1.2.3.4:8080:u:p") == {
        "server": "http://1.2.3.4:8080", "username": "u", "password": "p",
    }
    assert solver.parse_proxy("socks5://1.2.3.4:1080") == {
        "server": "socks5://1.2.3.4:1080",
    }
    assert solver.parse_proxy("http://u:p@1.2.3.4:8080") == {
        "server": "http://1.2.3.4:8080", "username": "u", "password": "p",
    }
    assert solver.parse_proxy("# comment") is None
    assert solver.parse_proxy("") is None


def check_config_defaults() -> None:
    cfg = Config()
    assert cfg.port == 8191
    assert cfg.pool_size >= 1
    assert cfg.max_attempts >= 1
    assert "--no-sandbox" in cfg.extra_args


def main() -> int:
    checks = [
        check_normalise_url,
        check_widget_html,
        check_plausible_token,
        check_proxy_parsing,
        check_config_defaults,
    ]
    for check in checks:
        check()
        print(f"ok  {check.__name__}")
    print(f"all {len(checks)} checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())

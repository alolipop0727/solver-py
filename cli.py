"""One-shot CLI: solve a single Turnstile widget and print the token.

Example:
    python cli.py --sitekey 0x4AAAAAAA... --url https://example.com/login
    python cli.py --sitekey 1x00000000000000000000AA \
                  --url https://example.com --headed --debug
"""
from __future__ import annotations

import argparse
import asyncio
import dataclasses
import sys
from typing import List, Optional

import solver
from config import Config


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Solve one Turnstile widget")
    parser.add_argument("--sitekey", required=True, help="Turnstile sitekey")
    parser.add_argument("--url", required=True, help="URL whose origin is used")
    parser.add_argument("--action", help="optional data-action")
    parser.add_argument("--cdata", help="optional data-cdata")
    parser.add_argument("--headed", action="store_true",
                        help="show the browser window")
    parser.add_argument("--browser-channel",
                        help="chrome|msedge|'' (empty = bundled chromium)")
    parser.add_argument("--proxy", help="proxy: host:port[:user:pass] or scheme://...")
    parser.add_argument("--attempts", type=int, help="override max poll attempts")
    parser.add_argument("--debug", action="store_true")
    return parser.parse_args(argv)


def build_config(args: argparse.Namespace) -> Config:
    cfg = Config.from_env()
    overrides = {}
    if args.headed:
        overrides["headless"] = False
    if args.browser_channel is not None:
        overrides["browser_channel"] = args.browser_channel or None
    if args.attempts is not None:
        overrides["max_attempts"] = max(1, args.attempts)
    if args.debug:
        overrides["debug"] = True
    return dataclasses.replace(cfg, **overrides)


async def amain(args: argparse.Namespace) -> int:
    cfg = build_config(args)
    proxy = solver.parse_proxy(args.proxy) if args.proxy else None
    result = await solver.solve_once(
        args.url, args.sitekey, cfg,
        action=args.action, cdata=args.cdata, proxy=proxy,
    )
    if result.token:
        print(result.token)
        return 0
    print(f"solve failed in {result.elapsed_time}s: {result.error}", file=sys.stderr)
    return 1


def main(argv: Optional[List[str]] = None) -> int:
    return asyncio.run(amain(parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())

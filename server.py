"""Async HTTP API around the Turnstile solver.

Endpoints
    GET  /turnstile?url=&sitekey=&action=&cdata=   -> 202 {"task_id": ...}
    GET  /result?id=<task_id>                       -> pending / ok / fail
    GET  /health                                    -> pool status

The server keeps a pool of `pool_size` browser instances. Each solve task
borrows one, opens a fresh context (optionally with a random proxy), runs
the solve and returns the context. Tasks are kept in memory for
`task_ttl` seconds.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import dataclasses
import random
import time
import uuid
from typing import Any, Dict, List, Optional

from aiohttp import web

import solver
from config import Config


class Service:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.playwright: Any = None
        self.browsers: List[Any] = []
        self.pool: asyncio.Queue = asyncio.Queue()
        self.proxies: List[Dict[str, str]] = solver.load_proxies(cfg.proxies_file)
        self.tasks: Dict[str, Dict[str, Any]] = {}
        self._running: set = set()
        self._janitor: Optional[asyncio.Task] = None

    async def start(self, _app: web.Application) -> None:
        from patchright.async_api import async_playwright

        self.playwright = await async_playwright().start()
        for _ in range(self.cfg.pool_size):
            browser = await solver.launch_browser(self.playwright, self.cfg)
            self.browsers.append(browser)
            self.pool.put_nowait(browser)
        if self.cfg.debug:
            print(f"[server] pool ready: {self.pool.qsize()} browser(s), "
                  f"proxies={len(self.proxies)}")
        self._janitor = asyncio.create_task(self._expire_loop())

    async def cleanup(self, _app: web.Application) -> None:
        if self._janitor:
            self._janitor.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._janitor
        for task in list(self._running):
            task.cancel()
        if self._running:
            await asyncio.gather(*self._running, return_exceptions=True)
        for browser in self.browsers:
            with contextlib.suppress(Exception):
                await browser.close()
        if self.playwright is not None:
            with contextlib.suppress(Exception):
                await self.playwright.stop()

    async def _expire_loop(self) -> None:
        while True:
            await asyncio.sleep(30)
            cutoff = time.time() - self.cfg.task_ttl
            for task_id in [k for k, v in self.tasks.items()
                            if v["status"] != "pending"
                            and v.get("created", 0) < cutoff]:
                self.tasks.pop(task_id, None)

    async def submit(self, url: str, sitekey: str, action: Optional[str],
                     cdata: Optional[str]) -> str:
        task_id = uuid.uuid4().hex
        self.tasks[task_id] = {"status": "pending", "created": time.time()}
        task = asyncio.create_task(self._run(task_id, url, sitekey, action, cdata))
        self._running.add(task)
        task.add_done_callback(self._running.discard)
        return task_id

    async def _run(self, task_id: str, url: str, sitekey: str,
                   action: Optional[str], cdata: Optional[str]) -> None:
        created = self.tasks[task_id]["created"]
        browser = await self.pool.get()
        proxy = random.choice(self.proxies) if self.proxies else None
        context = None
        try:
            engine = solver.TurnstileSolver(self.cfg, proxy=proxy)
            context = await engine.new_context(browser)
            result = await engine.solve_in_context(context, url, sitekey, action, cdata)
            if result.token:
                self.tasks[task_id] = {
                    "status": "ok",
                    "value": result.token,
                    "elapsed_time": result.elapsed_time,
                    "created": created,
                }
            else:
                self.tasks[task_id] = {
                    "status": "fail",
                    "error": result.error,
                    "elapsed_time": result.elapsed_time,
                    "created": created,
                }
        except Exception as exc:
            self.tasks[task_id] = {
                "status": "fail",
                "error": repr(exc),
                "elapsed_time": round(time.time() - created, 3),
                "created": created,
            }
        finally:
            if context is not None:
                with contextlib.suppress(Exception):
                    await context.close()
            self.pool.put_nowait(browser)


# --------------------------------------------------------------------------
# HTTP handlers
# --------------------------------------------------------------------------

async def handle_turnstile(request: web.Request) -> web.Response:
    service: Service = request.app["service"]
    url = request.query.get("url")
    sitekey = request.query.get("sitekey")
    if not url or not sitekey:
        return web.json_response(
            {"status": "error", "error": "both 'url' and 'sitekey' are required"},
            status=400,
        )
    task_id = await service.submit(
        url, sitekey, request.query.get("action"), request.query.get("cdata"),
    )
    return web.json_response({"status": "pending", "task_id": task_id}, status=202)


async def handle_result(request: web.Request) -> web.Response:
    service: Service = request.app["service"]
    task_id = request.query.get("id")
    if not task_id or task_id not in service.tasks:
        return web.json_response(
            {"status": "error", "error": "unknown task id"}, status=400,
        )
    task = service.tasks[task_id]
    status = task["status"]
    if status == "pending":
        return web.json_response({
            "status": "pending",
            "elapsed_time": round(time.time() - task["created"], 3),
        })
    if status == "ok":
        return web.json_response({
            "status": "ok",
            "value": task["value"],
            "elapsed_time": task["elapsed_time"],
        })
    return web.json_response({
        "status": "fail",
        "error": task.get("error"),
        "elapsed_time": task.get("elapsed_time"),
    }, status=422)


async def handle_health(request: web.Request) -> web.Response:
    service: Service = request.app["service"]
    return web.json_response({
        "status": "ok",
        "idle_browsers": service.pool.qsize(),
        "pool_size": service.cfg.pool_size,
        "pending_tasks": sum(1 for t in service.tasks.values()
                             if t["status"] == "pending"),
    })


async def handle_index(_request: web.Request) -> web.Response:
    text = (
        "Turnstile solver API\n\n"
        "GET /turnstile?url=<target>&sitekey=<key>[&action=..][&cdata=..]\n"
        "    -> 202 {\"status\":\"pending\",\"task_id\":\"...\"}\n"
        "GET /result?id=<task_id>\n"
        "    -> {\"status\":\"pending\"} | "
        "{\"status\":\"ok\",\"value\":\"<token>\"} | "
        "422 {\"status\":\"fail\",\"error\":\"...\"}\n"
        "GET /health\n"
    )
    return web.Response(text=text, content_type="text/plain")


def build_app(cfg: Config) -> web.Application:
    service = Service(cfg)
    app = web.Application()
    app["service"] = service
    app.on_startup.append(service.start)
    app.on_cleanup.append(service.cleanup)
    app.router.add_get("/", handle_index)
    app.router.add_get("/turnstile", handle_turnstile)
    app.router.add_get("/result", handle_result)
    app.router.add_get("/health", handle_health)
    return app


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Turnstile solver HTTP API")
    parser.add_argument("--host", help="bind address (default 127.0.0.1)")
    parser.add_argument("--port", type=int, help="bind port (default 8191)")
    parser.add_argument("--pool-size", type=int, help="concurrent solves")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--headless", action="store_true", default=None,
                      help="force headless")
    mode.add_argument("--headed", action="store_true", default=None,
                      help="run with a visible browser")
    parser.add_argument("--browser-channel",
                        help="chrome|msedge|'' (empty = bundled chromium)")
    parser.add_argument("--proxies", help="path to proxies file")
    parser.add_argument("--debug", action="store_true", default=None)
    return parser.parse_args(argv)


def config_from_args(args: argparse.Namespace) -> Config:
    cfg = Config.from_env()
    overrides: Dict[str, Any] = {}
    if args.host is not None:
        overrides["host"] = args.host
    if args.port is not None:
        overrides["port"] = args.port
    if args.pool_size is not None:
        overrides["pool_size"] = max(1, args.pool_size)
    if args.headless:
        overrides["headless"] = True
    if args.headed:
        overrides["headless"] = False
    if args.browser_channel is not None:
        overrides["browser_channel"] = args.browser_channel or None
    if args.proxies is not None:
        overrides["proxies_file"] = args.proxies
    if args.debug is not None:
        overrides["debug"] = args.debug
    return dataclasses.replace(cfg, **overrides)


def main(argv: Optional[List[str]] = None) -> None:
    args = parse_args(argv)
    cfg = config_from_args(args)
    app = build_app(cfg)
    print(f"[server] listening on http://{cfg.host}:{cfg.port} "
          f"(pool={cfg.pool_size}, headless={cfg.headless})")
    web.run_app(app, host=cfg.host, port=cfg.port, print=lambda *a, **k: None)


if __name__ == "__main__":
    main()

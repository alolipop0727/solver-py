# Turnstile solver

Local Cloudflare Turnstile token solver. Launches a real (stealth) Chromium
through [patchright](https://github.com/Kaliiiiiiiiii-Vinyzu/patchright-python),
loads the widget for a given sitekey under the real target origin, clicks the
checkbox if needed, and returns the token. No paid solving API, no cookie
database, no injection into the target page.

The technique is the same one used by the public community projects this is
modelled on:

- [Theyka/Turnstile-Solver](https://github.com/Theyka/Turnstile-Solver) — route
  interception + minimal widget page + click + poll `cf-turnstile-response`
- [odell0111/turnstile_solver](https://github.com/odell0111/turnstile_solver) —
  patchright based server with the same two-phase API
- [ismoiloffS/EzSolver](https://github.com/ismoiloffS/EzSolver) — persistent
  service browser

## Why it works

`sitekey` is bound to the domains allowed by the Turnstile configuration. The
solver never loads the target page body. It intercepts the navigation to the
target URL (`page.route`) and answers with a tiny HTML page that mounts the
widget. Because the document origin is still the target hostname, Cloudflare
renders the widget and returns a token for that hostname. The token is read
from the hidden `cf-turnstile-response` input or the `data-callback` handler.

Requirement: the `sitekey` must allow the hostname of `url`. Otherwise the
widget reports an invalid-domain error (`400020`) and no token is produced.

## Install

```bash
python3 -m venv .venv && . ./.venv/bin/activate
pip install -r requirements.txt
python -m patchright install chrome      # or: python -m patchright install chromium
```

`chrome`/`msedge` are recommended because patchright is tuned for real Chrome.
If no system browser is present, the solver falls back to bundled chromium
(set `--browser-channel ''` to force it).

Headless works with patchright. On a machine without a display and without
headless, run under `xvfb-run`.

## Run the API

```bash
python server.py --pool-size 2 --port 8191
# or force a visible browser:
python server.py --headed --debug
```

Two-phase endpoints (same shape as the community projects):

```bash
# 1) submit
curl -s "http://127.0.0.1:8191/turnstile?url=https://example.com/login&sitekey=0x4AAAAAAA..."
#    -> {"status":"pending","task_id":"<id>"}

# 2) poll
curl -s "http://127.0.0.1:8191/result?id=<id>"
#    -> {"status":"pending","elapsed_time":1.2}
#    -> {"status":"ok","value":"0.abc...","elapsed_time":3.4}
#    -> HTTP 422 {"status":"fail","error":"...","elapsed_time":8.0}
```

`GET /health` reports idle browsers and pending tasks.

## Run once from the CLI

```bash
python cli.py --sitekey 0x4AAAAAAA... --url https://example.com/login
python cli.py --sitekey 1x00000000000000000000AA --url https://example.com --headed --debug
```

Prints the token on stdout, exit code 0. On failure prints the error on stderr,
exit code 1.

## Configuration

All knobs live in `config.py` and can be overridden with `TS_*` environment
variables or CLI flags:

| Config | Env | Default | Meaning |
|---|---|---|---|
| host | `TS_HOST` | `127.0.0.1` | API bind address |
| port | `TS_PORT` | `8191` | API bind port |
| pool_size | `TS_POOL_SIZE` | `1` | concurrent browser instances |
| browser_channel | `TS_BROWSER_CHANNEL` | `chrome` | `chrome` / `msedge` / empty = bundled |
| headless | `TS_HEADLESS` | `true` | headless browser |
| user_agent | `TS_USER_AGENT` | browser default | override User-Agent |
| max_attempts | `TS_MAX_ATTEMPTS` | `15` | poll iterations |
| poll_delay | `TS_POLL_DELAY` | `0.5` | seconds between polls |
| nav_timeout_ms | `TS_NAV_TIMEOUT_MS` | `30000` | page.goto timeout |
| widget_timeout_ms | `TS_WIDGET_TIMEOUT_MS` | `10000` | widget iframe wait |
| proxies_file | `TS_PROXIES_FILE` | none | one proxy per line |
| task_ttl | `TS_TASK_TTL` | `600` | seconds results stay in memory |
| debug | `TS_DEBUG` | `false` | verbose logs |

Proxy formats accepted per line: `host:port`, `host:port:user:pass`,
`scheme://host:port`, `scheme://user:pass@host:port`.

## Offline checks

`verify.py` exercises the pure helpers (URL normalisation, widget HTML
escaping, token validation, proxy parsing) without a browser:

```bash
python verify.py
```

## Known limits

- Only solves widgets whose sitekey is valid for the given URL hostname.
- Blocked datacenter IPs yield challenge loops; use `--proxies` with a clean
  residential proxy.
- Test sitekey `1x00000000000000000000AA` always passes and is handy for a
  smoke test.
- Turnstile tokens are single-use and short-lived; use immediately.
- This is for your own automation/research. Rotating IPs and volumes may get
  the source IP flagged by Cloudflare.

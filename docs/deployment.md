# Deployment

QUANTLOB has two parts with very different needs, so they are deployed separately.

```
                    ┌───────────────────────────────────────────────┐
 visitor ─────────► │ PUBLIC WEB UI: static files                   │   GitHub Pages
                    │ landing page, documentation, terminal with    │   (or any file host)
                    │ synthetic market and published statistics     │
                    └───────────────────────────────────────────────┘
                    ┌───────────────────────────────────────────────┐
 visitor ─────────► │ APPLICATION BACKEND: one long-running process │   any container host
                    │ the same site, plus the C++ engine, live      │   (Docker, Render, Fly.io,
                    │ feeds, paper strategies, server-sent events   │    a small server)
                    └───────────────────────────────────────────────┘
                    ┌───────────────────────────────────────────────┐
 researcher ──────► │ RESEARCH WORKER: command line                 │   own computer
                    │ studies, sweeps, Monte Carlo, licensed data   │
                    └───────────────────────────────────────────────┘
```

**Why not one serverless deployment?** The backend keeps WebSocket connections to exchanges open, holds order books in memory and streams them to browsers ten times a second. A function that is started per request can do none of that. Studies need minutes of CPU, gigabytes of memory and data that may not leave the researcher's computer, so they are never reachable from the web.

## Static site

```bash
python scripts/build_site.py --static --out build/site
```

The folder can be put on any file host. `.github/workflows/pages.yml` builds it after every push to `main` and puts it on the branch `gh-pages`, from which GitHub Pages serves it. The build holds the synthetic market and published statistics, whatever is installed on the computer that builds it. The terminal then says LIVE DATA: AVAILABLE LOCALLY and shows no imitation of a live market.

## Backend

```bash
docker compose up --build
```

serves the site and the terminal with the engine at http://localhost:8080. The image compiles the engine, runs the tests that need no exchange data, makes the synthetic market and builds the site. The process runs as an unprivileged user.

The same without Docker:

```bash
python scripts/build_site.py --out build/site
```

```bash
python -m quantlob serve --public --host 0.0.0.0 --port 8080 --site build/site
```

`render.yaml` describes the service for [Render](https://render.com/deploy?repo=https://github.com/Jaskaraniit/quantlob), free plan. This has been prepared, not tried: it needs an account. The container itself is built, started, asked and stopped on every push. Other hosts need the Dockerfile, the port in `PORT` and the health check `/health`.

### Settings

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | 8080 | Port to listen on |
| `DEMO_MODE` | true | true: the read-only public server. false: the full server for its own user, on 127.0.0.1 inside the container only |
| `LIVE_ENABLED` | false | Follow Bitstamp BTCUSD and ETHUSD and show them to visitors |
| `PAPER_ENABLED` | false | With live data: run three paper strategies per market, with fixed limits |

They are read by `docker/entrypoint.sh`, which turns them into command-line options. The Python program itself reads no setting that could hold a secret, and a test makes sure of it. `.env.example` also lists `MARKET_DATA_*` names, reserved for a licensed provider. **Nothing reads them today.**

Before you switch on `LIVE_ENABLED` on a public address, check the exchange's terms: showing its data to others can need an agreement.

### What the public server refuses

Everything that changes something. Visitors cannot open markets, start or stop strategies, place paper orders, record, delete, run studies or read files outside the site. One kind of request computes: a simulation on the synthetic market, one at a time, at most 30 per minute for all visitors together, every number inside fixed bounds. Requests are limited in size, streams in number, and errors do not show internals. `tests/test_public.py` tries all of this.

There is no route for a real order, here or anywhere else.

### Health

```bash
curl http://localhost:8080/health
```

```json
{"status": "ok", "engine": {"available": true, "version": "378cc1541d6d"}, "data": {"synthetic_market": true, "published_results": "df6b9bfdd4de"},
 "version": "1.0.0", "commit": "…", "execution": "PAPER ONLY", "mode": "public, read-only", "uptime_s": 7,
 "live": {"enabled": false, "markets": {}}, "paper": {"enabled": false}}
```

## Data policy of a public copy

| Label | What it is | Public |
|---|---|---|
| DEMO DATA | Synthetic order flow, made from a seed | Complete |
| PUBLISHED STATISTICS | Results of studies on exchange data | Yes, without any series of prices |
| LIVE PUBLIC DATA | Feed of an exchange, now | Only where the operator switched it on |
| LICENSED OR LOCAL DATA | Recorded days of Nasdaq, LOBSTER, Bitstamp | Never |

`tests/test_public.py` searches the published files for anything that looks like a series of prices.

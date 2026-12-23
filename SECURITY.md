# Security

## Reporting a problem

Please report it privately through [GitHub's form for private reports](https://github.com/Jaskaraniit/quantlob/security/advisories/new), not in a public issue. If the form is not available, open an issue that only says that you have found a security problem, without details, and you will be contacted. Describe what can happen, how to reproduce it and which version you used (the footer of the terminal or `/health` names it).

The latest release is maintained.

## What this software can and cannot do

- **It cannot trade.** There is no order gateway, no order-entry address, no signature and no key handling. `python -m quantlob safety` searches the complete source for all of them, and the result is part of every build. Live trading is not disabled by a switch; it does not exist.
- **Paper trading is not real execution.** Paper orders live in the memory of one process.
- **Market data are public feeds without a key.** The program reads no secret from its environment.

## Credentials

- Never commit credentials. `.env` and key files are ignored, and every push is scanned.
- `.env.example` reserves names for a licensed data provider. Nothing reads them. If a later version does, the values must stay on the server: never in the browser, in logs, in an experiment record or in the repository.
- If a secret was ever committed, revoke it first. Removing it from the history is not enough.

## Running a public copy

Use `serve --public` or the container. It answers no request that changes anything, serves no file outside the site, bounds the only computation it offers, and sends a content security policy. Do not expose the normal `serve` command: it listens on 127.0.0.1 for the person at the computer, who may start, stop, record and delete. Details are in [docs/deployment.md](docs/deployment.md).

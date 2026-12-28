# Investment Analysis Studio

[Italiano](README.it.md) · Author [Panta95](https://github.com/Panta95)

Self-hosted portfolio analysis with a Python and FastAPI backend, a React and
TypeScript interface in Italian, and a local SQLite database. Track purchases,
sales, dividends and fees, compare actual positions with a model portfolio, and
inspect the companies held by more than one fund.

## How much do two ETFs overlap?

In the demo, both funds invest 85% of their assets in the same two companies.
Their weights differ. Taking the smaller weight for each company (40% and 35%)
gives a portfolio overlap of 75%.

![Overlapping holdings in the fictional Levante and Aurora funds](docs/screenshots/overlap.png)

## Try it locally

On Linux x86_64 with Python 3.14, uv and Node.js 24, run from the project root
in a fresh checkout.

```sh
UV_PROJECT_ENVIRONMENT=backend/.venv uv sync --frozen
backend/.venv/bin/python tools/checks/synthetic_fixture.py backend/sandbox-data/demo
./run-sandbox.sh --port 8002 --data-dir backend/sandbox-data/demo --build
```

Open [the local app](http://127.0.0.1:8002) and sign in with `invarianti` and
`invarianti-2026`. These are public test credentials. Keep this demo on
localhost. The generator creates a fresh database with two fictional funds,
six transactions and a 60/40 model. Compare your positions with the model,
then open the two funds in the analysis view to see their shared holdings.

To start with an empty database, skip the `synthetic_fixture.py` command, use a
new data directory and create the first administrator. Select a free port.
Market data refreshes may send instrument identifiers to external
providers. Check each provider's terms before downloading or sharing data.

## How it works

The browser connects to FastAPI, which also serves the frontend build.
The backend stores transactions and prices in SQLite and keeps attachments
separate. See the [API guide](docs/technical/api.md) and the
[endpoint catalog in Italian](docs/technical/api-catalogo.md).

## Contributing

Read the [contribution and testing guide](CONTRIBUTING.md).

Issues and pull requests in English or Italian are welcome. Explain the problem,
include a reproducible example using fictional data and describe your checks.
Keep statements, credentials, wallets and database files out of public reports.
Use [private vulnerability reporting](SECURITY.md) for security issues.

## License

The project's own code is licensed under [AGPL-3.0-only](LICENSE).
To get the exact source for a build, open the commit used to build it and
download its archive from GitHub. If you run a modified version over a network,
display a prominent link in the app to the complete corresponding source of
that version, including local changes, available free of charge.

[Test vectors](backend/tests/TEST_VECTORS.txt) have separate licenses.
Bundled IBM Plex fonts have their [own license](frontend/public/fonts/OFL.txt).
The software license grants no rights to third-party market data.

[Frontend library notices](frontend/public/THIRD_PARTY_NOTICES.txt)

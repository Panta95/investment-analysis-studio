# Contributing · Contribuire

English and Italian are welcome. Use fictional data in reports and tests.
Please include reproducible steps, expected and actual results, and the checks
you ran. For a bug fix, include a regression test when possible. Keep each pull
request focused and retain attribution when adapting someone else's work.
Submit only material you can share under the [project license](LICENSE).

Segnalazioni e contributi sono benvenuti in italiano e inglese. Descrivi come
riprodurre il problema con dati inventati, cosa ti aspettavi, cosa è successo
e quali controlli hai eseguito. Se possibile accompagna la correzione con un
test. Mantieni ogni pull request circoscritta e conserva le attribuzioni.
Invia solo materiale che puoi condividere con la [licenza del progetto](LICENSE).

## Checks · Verifiche

Linux x86_64, Python 3.14, uv and Node.js 24.

```sh
UV_PROJECT_ENVIRONMENT=backend/.venv uv sync --frozen
npm ci --prefix frontend
npm ci --prefix tools/screenshots
(cd tools/screenshots && npx playwright install --with-deps chromium)
SYNTHETIC_FIXTURE=1 ./tools/checks/check.sh
```

The first four commands install dependencies. The last runs static checks,
backend and frontend tests, build, deployment checks, backup and restore,
invariants and browser tests on isolated temporary data. Pick three consecutive
free ports with `CHECK_PORT` if 8003–8005 are busy. Use `--quick` to skip browser
tests during development and `--from backend` to resume from that phase.

I primi quattro comandi installano le dipendenze. L'ultimo esegue controlli
statici, test backend e frontend, build, verifiche del deploy, ripristino,
invarianti e test nel browser con dati temporanei isolati. Se le porte 8003–8005
sono occupate, imposta `CHECK_PORT` sulla prima di tre porte consecutive libere.
Durante lo sviluppo puoi escludere i test nel browser con `--quick` e ripartire
da una fase con `--from backend`.

## Privacy

Never attach account statements, real transaction exports, wallets, cookies,
credentials or database files. Follow the [private reporting instructions](SECURITY.md).
Do not post details in a public issue.

Non allegare estratti conto, esportazioni reali, wallet, cookie, credenziali
o database. Usa il [canale riservato](SECURITY.md) per le vulnerabilità.
Evita di pubblicarne i dettagli nelle issue.

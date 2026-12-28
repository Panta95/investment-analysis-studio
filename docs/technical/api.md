# API

See the [generated API catalog](api-catalogo.md) for request fields, response
models and required access. The running server exposes its schema at
`/openapi.json`. Use a sandbox with synthetic data for development.

## API in italiano

Il [catalogo delle API](api-catalogo.md) descrive i campi delle richieste,
i modelli di risposta e le autorizzazioni necessarie. Lo schema completo si
trova in `/openapi.json`. Per i test usa una sandbox con dati sintetici.

## Regenerate / Rigenerazione

```sh
backend/.venv/bin/python tools/docs/api_catalog.py
```

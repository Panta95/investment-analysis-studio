# Investment Analysis Studio

[English](README.md) · Autore [Panta95](https://github.com/Panta95)

Applicazione per analizzare portafogli sul proprio server o computer. Il backend
usa Python e FastAPI, l'interfaccia in italiano usa React e TypeScript e i dati
risiedono in un database SQLite locale. Puoi registrare acquisti, vendite,
dividendi e commissioni, confrontare le posizioni con un modello e verificare
quali società compaiono in più fondi.

## Quanto hanno in comune due ETF?

Nella demo ciascun fondo investe l’85% del patrimonio nelle stesse due
società, ma con pesi diversi. La sovrapposizione è del 75% perché si
sommano i pesi più bassi di ciascuna società (40% e 35%).

![Confronto fra i fondi di esempio Levante e Aurora](docs/screenshots/overlap.png)

## Prova locale

Su Linux x86_64 con Python 3.14, uv e Node.js 24, esegui questi comandi dalla
radice di una copia nuova del progetto.

```sh
UV_PROJECT_ENVIRONMENT=backend/.venv uv sync --frozen
backend/.venv/bin/python tools/checks/synthetic_fixture.py backend/sandbox-data/demo
./run-sandbox.sh --port 8002 --data-dir backend/sandbox-data/demo --build
```

Apri [l'app locale](http://127.0.0.1:8002) ed entra con `invarianti` e
`invarianti-2026`. Sono credenziali pubbliche di prova. Tieni la demo su
localhost. Il generatore crea un archivio nuovo con due fondi inventati,
sei operazioni e un modello 60/40. Nella pagina del portafoglio confronta
le posizioni con il modello, poi apri l'analisi dei due fondi per vedere
quali società hanno in comune.

Per partire da zero salta il comando `synthetic_fixture.py`, usa una nuova
directory dati e crea il primo amministratore. Scegli una porta libera.
Gli aggiornamenti delle quotazioni possono inviare
identificativi degli strumenti a fornitori esterni. Verifica le condizioni di
ogni fonte prima di scaricare o condividere dati.

## Come funziona

Il browser comunica con FastAPI, che serve anche la build del frontend.
Il backend registra operazioni e quotazioni in SQLite. Gli allegati rimangono
separati dal database. Vedi la [guida API](docs/technical/api.md) e il
[catalogo delle operazioni](docs/technical/api-catalogo.md).

## Contributi

Leggi la [guida ai contributi e ai test](CONTRIBUTING.md).

Accettiamo segnalazioni e pull request in italiano e inglese. Descrivi il
problema, aggiungi un esempio riproducibile con dati inventati e indica le
verifiche svolte. Evita di pubblicare estratti conto, credenziali, indirizzi di
wallet e database. Per le vulnerabilità usa il
[canale riservato su GitHub](SECURITY.md).

## Licenza

Il codice del progetto adotta la [AGPL-3.0-only](LICENSE).
Per ottenere il sorgente esatto di una build, apri il commit usato per
compilarla e scarica il relativo archivio da GitHub. Se offri una versione
modificata via rete, metti in evidenza nell’app un link gratuito al sorgente
completo di quella versione, comprese le modifiche locali.

I [vettori di prova](backend/tests/TEST_VECTORS.txt) hanno licenze distinte.
I font IBM Plex hanno una [licenza propria](frontend/public/fonts/OFL.txt).
La licenza del software non concede diritti sui dati finanziari di terzi.

[Avvisi delle librerie frontend](frontend/public/THIRD_PARTY_NOTICES.txt)

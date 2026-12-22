# Playground

Una piccola GUI web locale per **chiamare a mano le API GitHub usate dal motore 1** e vedere,
risultato per risultato, come le giudicano i nostri filtri. Serve a capire e a tarare la
pipeline, non a costruire il corpus: non scrive nulla in `data/` né in `results/`.

Il playground non ha logica propria: costruisce la query, applica le regole sui titoli e i
filtri sulle repo con **lo stesso codice** di `stage-corpus` (`packages/corpus`). Quello che vedi
qui è quello che fa la pipeline.

## Avvio

Dalla root del repo:

```bash
uv sync
uv run stage-playground            # http://127.0.0.1:8765
uv run stage-playground --port 9000
```

Serve un token GitHub: la variabile `GITHUB_TOKEN`, oppure il login della GitHub CLI
(`gh auth login`). Il token resta sul server e non arriva mai al browser; il server ascolta solo
su `127.0.0.1`. Se sei loggato con `gh`, non ti viene chiesto nulla: il server usa il token
della CLI (`gh auth token`). L'ordine è: `GITHUB_TOKEN` se impostata, altrimenti `gh`.

Le chiamate a GitHub sono **reali** (consumano il tuo budget API). Solo i test automatici usano
un client finto.

## Lingua e tema

Interfaccia in inglese (default), italiano o francese: selettore in alto a destra. Tema chiaro o
scuro con il pulsante ☾/☀; al primo avvio segue il tema del sistema operativo. Entrambe le
scelte restano salvate nel browser. Si possono anche impostare dall'URL, utile per condividere
una vista: `http://127.0.0.1:8765/?lang=fr&theme=dark#search` (tab: `#how`, `#search`, `#repos`,
`#snapshot`).

Sono tradotti solo i testi dell'interfaccia: ID di query e filtri, regex e codici di esito
(`include_missing:0`, `excluded:1`) sono dati della pipeline e restano in inglese. Le stringhe
sono in `src/stage_playground/static/i18n.js`; un test verifica che le tre lingue abbiano le
stesse chiavi.

## Cosa trovi

| Tab | API GitHub | Cosa mostra |
|---|---|---|
| **Come funziona** | — | La pipeline passo per passo, con i file di configurazione coinvolti. |
| **1 · Ricerca PR** | `GET /search/issues` (Search API, 30 richieste/minuto) | La query esatta inviata (`is:pr in:title … created:…`), i risultati totali per GitHub, e per ogni PR l'esito della regola sul titolo con la regex che l'ha decisa. Le regex si possono modificare al volo per provare una regola prima di scriverla in `configs/filters.yaml`. Con un clic, le repo che passano vanno al tab 2. |
| **2 · Metadati repo** | `POST /graphql` (GraphQL API, max 25 repo) | Stelle, quota TS/JS, ultimo push, licenza, SHA di HEAD; l'esito di **ogni** filtro dello stadio B (non solo il primo che fallisce) e il filtro che escluderebbe la repo. Segnala le repo rinominate. |
| **3 · Snapshot** | nessuna (legge `results/`) | Funnel, tabella per query, repo eleggibili con link alla PR che le ha fatte entrare, esclusioni per filtro. |

Il badge in alto a destra mostra il budget residuo delle API (clic per aggiornarlo). La
chiamata che lo legge (`GET /rate_limit`) non consuma budget.

Le risposte grezze (JSON) e la query GraphQL inviata sono sempre disponibili in fondo ai
risultati, sotto «Risposta grezza».

## Flusso tipico per tarare una regola

1. Tab 1: scegli una query (es. `pr_plan_gating`), una finestra di date breve, «Cerca».
2. Guarda le PR **scartate**: se ne vedi di pertinenti, la regola è troppo stretta; se tra
   quelle che **passano** ci sono falsi positivi, è troppo larga.
3. Modifica le regex nelle due caselle e ripeti la ricerca (stessa pagina) finché il risultato
   ti convince.
4. Copia le regex in `configs/filters.yaml`. Il prossimo `stage-corpus build` le userà, e
   l'hash del file finirà nello snapshot.

## API del server

Documentazione interattiva su `http://127.0.0.1:8765/api/docs`. Endpoint: `GET /api/config`,
`GET /api/rate`, `POST /api/search`, `POST /api/repos`, `GET /api/snapshots`,
`GET /api/snapshots/{id}`.

## Test

```bash
uv run pytest playground
```

I test usano un client GitHub finto: non fanno chiamate di rete.

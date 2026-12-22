# Workplan — Rilevazione statica di vulnerabilità BAC di entitlement in software open source

> **Obiettivo.** Costruire uno strumento di analisi statica che trovi vulnerabilità di
> broken access control (BAC) legate al feature gating / entitlement in applicazioni
> open source, in modo da poterle segnalare responsabilmente ai maintainer, migliorare
> la qualità del software e, quando il maintainer lo riconosce, ottenere l'assegnazione
> di nuove CVE.
>
> **Scope iniziale.** JavaScript/TypeScript, framework Express e Next.js (route handler). Da valutare portabilita futura a Python.
> Modello language-agnostic, implementazione su un solo ecosistema; altri framework
> (NestJS, Fastify, tRPC, GraphQL, job asincroni) e un secondo linguaggio arrivano dopo,
> come studio di trasferibilità.
>
> **Ordine di lavoro** Si parte dalle repository, non dal codice dell'analyzer: prima la ricerca e quantificazione del corpus (Fase 1, con
> stime di tempo di calcolo basate sulle LoC), poi l'esplorazione pilot di un campione
> con un LLM (sempre Fase 1), e solo dopo tassonomia definitiva (Fase 2) e
> implementazione. Per l'analisi si usa un motore esistente — CodeQL in prima battuta —
> come livello di estrazione, invece di riscrivere da zero parser, CFG e dataflow
> (Fase 3); il ragionamento specifico sull'entitlement resta nostro.

---

## 0. Il modello in una pagina

Il bug cercato non è un dato pericoloso che fluisce da una source a un sink (come in SQL
injection). È una **capability eseguita senza una guard valida**. I concetti, ridefiniti
in termini di autorizzazione:

- **Entry point**: dove un attore può iniziare l'azione (route HTTP, route handler,
  server action, resolver, job, webhook, worker).
- **Capability sink**: l'operazione che la matrice dei piani riserva a un tier
  (export massivo, SSO, audit log, inviti oltre i seat, API key, generazione AI,
  superamento di una quota, accesso a risorse destinate ad utenti premium, utilizzo funzionalita destinate ad utenti premium).
- **Entitlement source**: da dove arriva la decisione (record subscription nel DB, piano del tenant, claim JWT, cache, webhook del billing provider, contatore d'uso). Deve essere autorevole, fresca e legata al principal giusto.
- **Guard**: il controllo che deve dominare il sink su ogni path: controlla un
  entitlement e, se fallisce, blocca davvero il flusso prima della capability.

La proprietà da verificare, per ogni path da un entry point a un sink relativo alla feature *f*:

> Esiste una guard che domina il sink, il cui predicato implica che il principal è
> entitled a *f*, usando una source autorevole e sufficientemente fresca.

La domanda operativa dell'analyzer è controfattuale:

> Fissando un principal astratto **free** (o con subscription cancellata, o quota
> esaurita), esiste un path fattibile da un entry point a un sink riservato a **Pro**,
> senza una guard valida che lo blocchi?

Se sì, c'è un finding candidato. La conferma dinamica locale (account free vs pro su
un'istanza eseguita da noi) lo trasforma in una segnalazione credibile.

### Esempio coerente usato in tutto il documento

Tutte le fasi usano lo stesso esempio illustrativo: **Reportly**, un SaaS fittizio di
reportistica con tre piani (`free`, `pro`, `enterprise`), una feature `export` riservata
a Pro, SSO riservata a Enterprise e un limite di seat per piano. Reportly non è un
progetto reale: serve a mostrare, fase per fase, che cosa lo strumento deve produrre.
Il difetto piantato nell'esempio è un path alternativo non gated:

```ts
// config/plans.ts
export const PLAN_LIMITS = {
  free:       { features: [],            seats: 3 },
  pro:        { features: ["export"],    seats: 25 },
  enterprise: { features: ["export", "sso"], seats: Infinity },
} as const;

// lib/guards.ts
export async function requireFeature(orgId: string, feature: string) {
  const sub = await db.subscription.findUnique({ where: { orgId } });
  if (!sub || sub.status !== "active") throw new Error("Upgrade required");
  if (!PLAN_LIMITS[sub.plan].features.includes(feature)) {
    throw new Error("Upgrade required");
  }
}

// routes/export.ts — path corretto
app.post("/export", auth, async (req, res) => {
  await requireFeature(req.user.orgId, "export");
  res.send(await exportAll(req.user.orgId));       // sink
});

// routes/jobs.ts — path vulnerabile: stesso sink, nessuna guard
app.post("/jobs/export", auth, async (req, res) => {
  const job = await queue.add("export", { orgId: req.user.orgId });
  res.json({ jobId: job.id });
});
// worker: processa il job e chiama exportAll(orgId) senza ricontrollare il piano
```

---

## 1. Macro fasi

| Fase | Nome | Risultato principale |
|---|---|---|
| 1 | Repository: ricerca, quantificazione e pilot LLM | Corpus candidato con funnel, LoC e stime di calcolo; campione esplorato da un LLM per idoneità e applicabilità |
| 2 | Scope, tassonomia e modello di minaccia | Definizione formale del bug, classi di vulnerabilità, eccezioni legittime (affinata dal pilot) |
| 3 | Motore di analisi (CodeQL) e rappresentazione intermedia | Fatti estratti da CodeQL (AST, CFG, dataflow, call graph) in un IR nostro; spike comparativo documentato |
| 4 | Scoperta del vocabolario entitlement | Candidati (piani, feature key, predicati, limiti) con confidence e provenance |
| 5 | Entry point, sink e guard candidate | Grafo entry point → sink, summary per funzione |
| 6 | Propagazione e conferma controfattuale | Candidati promossi o scartati in base all'effetto sul flusso |
| 7 | Rilevamento delle inconsistenze | Finding con path, feature, guard assente/debole, source usata |
| 8 | Validazione dinamica e triage | Conferma free/pro in locale, classificazione, severità |
| 9 | Disclosure responsabile e CVE | Segnalazione al maintainer, fix, eventuale CVE |
| 10 | Valutazione e iterazione | Precision/recall oneste, baseline, nuovi framework/linguaggi |

La Fase 1 viene prima di tutto il resto, deliberatamente: sapere quante repository
esistono davvero, quanto sono grandi e quanto costerà analizzarle trasforma il piano da
elenco di intenzioni a lavoro dimensionato — e il pilot LLM verifica che i passi
successivi siano applicabili a codice reale prima di costruirli. Le fasi 3–7 sono il
cuore tecnico. Le fasi 1–2 decidono se i risultati saranno credibili. Le fasi 8–9
decidono se diventeranno miglioramenti reali (e CVE) o solo rumore. La fase 10 chiude
il cerchio scientifico.

---

## 2. Dettaglio delle fasi

### Fase 1 — Repository: ricerca, quantificazione e pilot LLM

**Obiettivo.** Prima di scrivere una riga di analyzer, sapere su che cosa lo si
eseguirà: quante repository candidate esistono, quante sono davvero eleggibili, quanto
sono grandi e quanto tempo di calcolo richiederà analizzarle. In parallelo, verificare
con un'esplorazione pilot assistita da LLM che (a) l'euristica con cui abbiamo trovato
le candidate — titoli di PR con lessico feature-gating — selezioni davvero progetti con
entitlement server-side, e (b) i passi successivi del piano siano applicabili al codice
reale di quelle repository.

**Perché per prima.** Il corpus dimensiona tutto il resto: se le repo eleggibili sono
50 o 500, se la mediana è 5k o 200k LoC server-side, se domina Express o Next.js,
cambiano priorità tecniche, tempi e perfino i claim difendibili nel paper. Scoprirlo
dopo aver costruito l'analyzer è il modo più costoso per scoprirlo.

**Input.** Snapshot GitHub del 19 dicembre 2026: 1.287 repository uniche campionate da
titoli PR, 1.039 qualificate, 116 attive con più di 100 stelle, TypeScript/JavaScript
blocco dominante. Valutazione già fatta: le 116 bastano per un pilota, non come
denominatore finale; target 300–500 candidate attive >100 stelle per 150–250
analizzabili. Bitbucket e piattaforme minori sono un canale di allargamento possibile,
deprioritizzato.

**Attività.**

1. **Allargare e consolidare il pool**: più pagine delle query PR e sinonimi (paywall,
   plan limits, upgrade required, billing gate); ricerca repository/codice per pattern
   forti (`requireFeature`, `hasEntitlement`, `PLAN_LIMITS`, subscription status
   Stripe, webhook di cancellazione/downgrade). Filtri a monte: stelle, linguaggio,
   attività recente, non fork. Deduplica per template/fork/organizzazione. Ogni query
   e ogni filtro registrati: il funnel candidate → eleggibili → analizzabili è parte
   del risultato scientifico, non un dettaglio operativo.
2. **Quantificazione per repository**: per ogni candidata raccogliere metadati e misure
   riproducibili da script — LoC totali e LoC server-side (escludendo test, vendor,
   codice generato, fixture), numero di file, framework rilevato (dipendenze in
   `package.json`: Express, Next.js, NestJS, Fastify, tRPC…), segnali billing
   (Stripe e simili), presenza di schema DB, monorepo o singolo package. Output:
   distribuzioni (mediana, quartili, coda) di LoC e framework, non solo totali.
3. **Stima del tempo di calcolo**: su un sottoinsieme stratificato per dimensione
   (piccole/medie/grandi), misurare i tempi reali delle operazioni costose previste —
   clone, creazione del database CodeQL (Fase 3), esecuzione di query rappresentative,
   eventuale esplorazione LLM — e regredirli sulle LoC server-side. Da lì estrapolare
   il costo totale del corpus (tempo macchina, spazio disco per i database CodeQL,
   costo LLM) con intervalli, non numeri puntuali. Se la coda di repo enormi domina il
   budget, si decide ora un tetto (es. esclusione o analisi parziale sopra una soglia
   di LoC), dichiarandolo nel funnel.
4. **Campione pilot per esplorazione LLM**: estrarre un campione stratificato dal pool
   (per stelle, dimensione, framework; indicativamente 30–50 repository) e farlo
   esplorare da un LLM con una scheda strutturata e identica per tutte: è un'app
   SaaS/open-core reale o libreria/boilerplate/demo? Esiste entitlement server-side?
   Quali piani, feature key, limiti? Dove sono entry point, guard e sink candidati?
   Quale framework e quali pattern di guard usa? Ogni affermazione della scheda deve
   citare file e riga; le citazioni si verificano programmaticamente (il file esiste,
   la riga contiene quanto dichiarato) prima di accettare la scheda. Modello, prompt e
   versione registrati: l'esplorazione deve essere riproducibile e il suo costo per
   repo misurato.
5. **Convergenza come validazione dell'euristica PR**: confrontare il giudizio di
   idoneità del pilot LLM con la selezione via titoli PR. Se due metodi indipendenti —
   lessico nelle PR ed esplorazione del codice — convergono sulle stesse repository
   come "progetti con feature gating reale", l'euristica PR è validata come strumento
   di reclutamento del corpus. Caveat da scrivere ovunque: l'LLM non è ground truth.
   La convergenza va ancorata a un sottoinsieme validato a mano (doppia annotazione su
   una parte del campione, accordo riportato, es. kappa di Cohen), altrimenti si
   rischia di validare un'euristica con un'altra euristica che condivide gli stessi
   bias lessicali.
6. **Applicabilità dei passi successivi**: le schede pilot sono anche il primo test
   delle Fasi 4–7 su codice reale: il vocabolario entitlement è scopribile con i match
   previsti? Entry point e sink sono enumerabili con gli adapter pianificati? Le guard
   seguono i pattern attesi (middleware, decorator, helper) o forme non previste?
   Ogni sorpresa del pilot aggiorna tassonomia (Fase 2) e design (Fasi 3–5) prima che
   costino codice.
7. **Ground truth e hard negatives** (costruiti a partire dal pilot, non prima):
   subset annotato a mano con piani, feature key, limiti, entry point, sink, guard
   attese, eccezioni legittime — annotazione precedente all'esecuzione dell'analyzer,
   per non inquinare la misura; CVE note compatibili come test di regressione (caveat:
   recall su CVE note ≠ recall su vulnerabilità ignote); hard negatives (path gated
   correttamente, feature gratuite, grandfathering, override enterprise). I dati del
   pilot LLM restano separati dal set di valutazione finale, per non contaminare il
   confronto con la baseline LLM auditor (Fase 10).
8. **Regole etiche e legali**, non negoziabili:
   - analizzare codice open source pubblicato; rispettare licenze e termini delle
     piattaforme (rate limit inclusi);
   - conferma dinamica solo su istanze locali o ambienti propri, mai contro servizi
     hosted di terzi senza autorizzazione esplicita;
   - nessun dato di utenti reali coinvolto in nessun test;
   - disclosure responsabile (Fase 9) prima di qualsiasi pubblicazione di dettagli.

**Output.** `corpus/` con elenco candidate e funnel riproducibile, misure per repo
(LoC, framework, segnali), stime di calcolo con intervalli, schede pilot LLM verificate
nelle citazioni, rapporto di convergenza euristica PR ↔ pilot con ancoraggio manuale,
annotazioni di ground truth, CVE di regressione, hard negatives; `docs/etica.md`.

**Criteri di accettazione.** Il funnel è riproducibile da script; ogni repo del subset
annotato ha matrice piani/feature con provenance (file e riga); le stime di calcolo
dichiarano su quante repo sono state misurate e con quale dispersione; ogni scheda
pilot accettata ha citazioni verificate; il rapporto di convergenza riporta accordo
con il sottoinsieme manuale, non solo accordo PR↔LLM.

**Esempio (Reportly).** Se Reportly fosse una repo reale del pool, la sua riga nel
dataset di quantificazione direbbe: ~18k LoC server-side, Express, Stripe presente,
schema Prisma con `plan`/`subscriptionStatus`; tempo stimato di creazione database
CodeQL + query: minuti, non ore. La scheda pilot LLM la classificherebbe eleggibile
citando `config/plans.ts` (matrice free/pro/enterprise, `export` → pro+, `sso` →
enterprise), `lib/guards.ts` (`requireFeature`), entry point `POST /export` e
`POST /jobs/export`, sink `exportAll` — e segnalerebbe che il secondo path non mostra
guard, anticipando esattamente il finding atteso in Fase 7. La convergenza con
l'euristica PR (la repo era entrata nel pool per una PR "Add plan gating for export")
sarebbe un punto a favore dell'euristica; la scheda di ground truth, validata a mano,
registrerebbe `POST /export` come atteso corretto e `POST /jobs/export` come atteso
vulnerabile.

**Consegna a Claude.** "Costruisci gli script di raccolta e quantificazione (metadati,
LoC server-side, framework, segnali billing) e la scheda di esplorazione pilot con
verifica programmatica delle citazioni. Non annotare al posto mio la ground truth:
l'LLM propone, io valido il sottoinsieme di ancoraggio."

---

### Fase 2 — Scope, tassonomia e modello di minaccia

**Obiettivo.** Fissare per iscritto che cosa conta come vulnerabilità, prima di scrivere
l'analyzer — ma dopo il pilot della Fase 1, così la tassonomia nasce dai pattern reali
osservati nel campione e non solo da ipotesi. Senza questa fase, ogni finding sarà
contestabile ("è una scelta di prodotto", "quel piano è in grandfathering", "nel
modello self-hosted non è un bug").

**Input.** Le note di progetto: formulazione "static detection of entitlement
inconsistencies across entry points", classi di bug già individuate, rischi noti
(percezione di severità, intent ambiguo, corpus closed-source, scope billing); le
schede pilot della Fase 1, con i pattern di guard e le eccezioni incontrati sul campo.

**Attività.**

1. Definire il principal astratto: utente autenticato, membro legittimo del tenant,
   con piano/stato/quota variabili. L'attaccante non è anonimo e non ruba oggetti
   altrui: è un cliente free che ottiene una capability Pro.
2. Elencare le classi di bug in scope, in ordine di priorità:
   - guard assente su un entry point;
   - path alternativo non gated verso lo stesso sink (REST protetto, job/GraphQL/v1 no);
   - guard solo client-side (UI nasconde, API esegue);
   - guard sbagliata (predicato più debole della matrice, es. "non free" per una
     feature Enterprise-only; default-allow su feature sconosciuta);
   - guard dopo il sink;
   - source non fidata (piano letto da body/header/cookie/claim non verificato);
   - source stale / revoca mancante (cache o JWT non invalidati a downgrade/cancel);
   - limite quantitativo non atomico (read-check-increment separati, race su quota).
3. Elencare le **eccezioni legittime** da non segnalare: feature gratuita o in trial
   aperto, grandfathering, override enterprise/contrattuali, A/B test, piani legacy,
   feature in beta pubblica, controlli delegati a gateway/IdP/RLS documentati.
4. Decidere i confini: niente billing fraud, niente trial abuse con identità multiple,
   niente bypass di licenze in codice self-hosted dove l'operatore controlla la
   macchina. Il target è il modello hosted/SaaS e open-core dove l'entitlement è una
   decisione server-side.
5. Scrivere il formato del finding (vedi Fase 7) e la scala di severità: una feature
   che espone dati, SSO, audit log o export massivo pesa più di un tema premium.

**Output.** `docs/modello.md` con definizioni, tassonomia, eccezioni, confini, formato
del finding. Questo documento è il contratto per tutte le fasi successive.

**Criteri di accettazione.** Per ogni classe di bug esiste un esempio minimo vulnerabile
e uno corretto; per ogni eccezione legittima esiste un criterio osservabile nel codice
o nella documentazione del progetto target; ogni pattern osservato nel pilot è o in
tassonomia o esplicitamente fuori scope.

**Esempio (Reportly).** `POST /jobs/export` ricade nella classe "path alternativo non
gated": lo stesso sink `exportAll` è protetto su `POST /export` e scoperto sul job.
Non è un'eccezione legittima: nessun documento di Reportly dichiara l'export gratuito
via job, e la matrice `PLAN_LIMITS` riserva `export` a Pro.

**Consegna a Claude.** "Scrivi `docs/modello.md` seguendo questa fase e le schede pilot
della Fase 1. Per ogni classe di bug produci una coppia di snippet TypeScript
(vulnerabile/corretto) che diventeranno fixture di test nelle fasi successive."

---

### Fase 3 — Motore di analisi (CodeQL) e rappresentazione intermedia

**Obiettivo.** Ottenere, per ogni repository, le strutture su cui ragionare — AST, CFG,
dataflow, call graph, risoluzione dei moduli — **senza riscriverle da zero**. La scelta
di default è CodeQL come livello di estrazione; il ragionamento specifico
sull'entitlement (matrice dei piani, dominanza delle guard, test controfattuale
free/pro) resta codice nostro, sopra i fatti estratti.

**Perché CodeQL, e dove si ferma.** CodeQL per JavaScript/TypeScript offre già un
estrattore maturo (TS, JSX, decoratori, posizioni precise), librerie di dataflow e
taint tracking inter-procedurale, modelli di framework (Express, e in parte Next.js) e
output standard (SARIF). Riscrivere parser + CFG + dataflow + call graph con ts-morph o
tree-sitter è mesi di lavoro che non è il contributo scientifico del progetto. Però
CodeQL da solo non risolve il problema: il suo modello nativo è source→sink taint,
mentre il nostro bug è una capability raggiunta *senza* guard valida — dominanza,
implicazione tra predicati e controfattuale free/pro non sono query QL naturali, e
forzarle in QL renderebbe il modello illeggibile e difficile da valutare. Architettura
quindi a due livelli:

```text
repository ──► CodeQL (estrazione: AST, CFG, dataflow, call graph, posizioni)
           ──► query QL di esportazione fatti ──► IR nostro (JSON versionato)
           ──► ragionamento entitlement (Fasi 4–7, codice nostro)
```

**Input.** Repository eleggibili e schede pilot della Fase 1; scope Express + Next.js
route handler.

**Attività.**

1. **Spike comparativo breve e documentato** (giorni, non settimane) su 2–3 repository
   del pilot, prima di impegnarsi: CodeQL vs Joern (Code Property Graph, open source,
   DSL Scala) vs costruzione propria su ts-morph. Criteri: copertura di parsing su repo
   reali, qualità di call graph e dataflow inter-procedurale, facilità di esportare
   fatti (non solo alert), tempo di creazione database per LoC (alimenta le stime di
   Fase 1), curva di apprendimento QL, licenza. Sulla licenza CodeQL va verificato
   esplicitamente che l'uso previsto — analisi di repository open source, pubblicazione
   di query e risultati in un paper — sia consentito dai termini vigenti; se emergesse
   un vincolo, Joern è il ripiego già valutato nello spike, non un piano improvvisato.
2. **Pipeline di estrazione**: creazione del database CodeQL per repo (per JS/TS è
   in genere build-less, ma monorepo, alias di path e codice generato vanno gestiti e i
   fallimenti registrati nel funnel), con tempi e dimensioni misurati e confrontati con
   le stime di Fase 1.
3. **Query QL di esportazione fatti**: non alert, ma fatti grezzi per il nostro IR —
   funzioni e chiamate (call graph approssimato, chiamate non risolte conteggiate),
   definizioni/usi di proprietà e literal rilevanti, branch con effetto bloccante
   (throw, return, risposta d'errore), registrazioni di route e middleware, flussi
   dataflow dai campi request. Ogni fatto con posizione (file, riga, colonna).
4. **Schema IR nostro** in JSON versionato: nodi (funzioni, entry point, sink
   candidati, guard candidate), archi (chiama, domina, fluisce-in), metadati
   (posizione, confidence, provenance). Le fasi 4–7 leggono e scrivono IR, non AST
   grezzi né database CodeQL: se domani si cambia motore, il ragionamento sopravvive.
5. **Gestione degli errori**: file non parsabili, sintassi esotica, codice generato,
   database che fallisce. Una repo reale non deve far crashare la pipeline: si registra
   il fallimento nel funnel e si continua.

**Output.** Modulo `extract/` (pipeline CodeQL + query di esportazione) e `ir/` (schema
versionato); nota dello spike con la scelta motivata; comando che, data una repo,
emette l'IR in JSON; test su fixture della Fase 2.

**Criteri di accettazione.** Su una repo pilota reale, almeno il 95% dei file sorgente
server-side entra nel database; ogni nodo IR ha posizione e provenance; le chiamate non
risolte sono conteggiate e riportate; tempi di creazione database misurati e coerenti
con le stime di Fase 1 (o stime aggiornate).

**Esempio (Reportly).** Il database CodeQL contiene `requireFeature` (lib/guards.ts),
`exportAll` (lib/export.ts), gli handler di `/export` e `/jobs/export`, il worker della
coda. Le query di esportazione producono nell'IR gli archi: handler `/export` →
`requireFeature`, handler `/export` → `exportAll`, handler `/jobs/export` →
`queue.add`, worker → `exportAll`. Già a questo livello si vede che `requireFeature`
non è un antenato del secondo path — ma è il ragionamento delle Fasi 6–7, non CodeQL,
a trasformarlo in un finding.

**Consegna a Claude.** "Esegui lo spike CodeQL/Joern/ts-morph sulle repo pilot con i
criteri indicati e scrivi la nota di scelta. Poi implementa pipeline di estrazione,
query di esportazione fatti e schema IR versionato. Prima i test sulle fixture, poi il
codice. Riporta copertura, chiamate non risolte e tempi per LoC."

---

### Fase 4 — Scoperta del vocabolario entitlement

**Obiettivo.** Scoprire dalla repository stessa — senza conoscerla a priori — quali
valori rappresentano piani, feature, stati di subscription e limiti. È il problema
centrale: non si può cercare `plan === "free"` se non si sa che `plan` esiste.

**Input.** IR della Fase 3; seed lessicale iniziale.

**Attività.**

1. **Seed lessicale** (solo bootstrap, mai verdetto): `plan, tier, package,
   subscription, entitlement, feature, quota, limit, seat, trial, upgrade, premium,
   pro, enterprise`. Normalizzare gli identificatori: `requireFeature` → require +
   feature; `subscription_status` → subscription + status; `PLAN_LIMITS` → plan +
   limits.
2. **Match su fatti estratti (IR/CodeQL) con contesto**, cinque tipi:
   - nomi di funzioni/metodi: `requireFeature(...)`, `canUse(...)`,
     `hasEntitlement(...)`, `assertSubscriptionActive(...)`;
   - proprietà di oggetti: `user.plan`, `org.tier`, `subscription.status`,
     `workspace.seatLimit`, `account.isPro`;
   - string literal in confronti o argomenti: `plan === "pro"`, `tier !== "free"`,
     `requireFeature("export")`;
   - chiavi di config/enum/tipi: `PLAN_LIMITS = { free: {...}, pro: {...} }`,
     `type Plan = "free" | "pro" | "enterprise"`;
   - schema e import: campi DB/Prisma (`plan`, `subscriptionStatus`,
     `stripeCustomerId`), import da Stripe o billing/feature-flag SDK.
3. **Punteggio per contesto**: branch che blocca con throw/return/403 e confronto con
   literal come `"pro"` = segnale forte; proprietà di user/org/workspace autenticato =
   medio-forte; vicinanza a endpoint o sink = medio; commenti, README, UI pricing =
   debole; test e fixture = utili come seed, da separare dal codice di produzione.
4. **Ricostruzione del dominio**: dai confronti e dalle config ricavare i valori
   possibili (`free | pro | enterprise`, oppure booleano `isPro`, oppure feature key) e
   il loro ordine, da enum, seed, confronti `>=`, prezzi. Ogni inferenza porta
   **confidence e provenance**: da dove è stata dedotta, con file e riga.
5. **Matrice piani/feature candidata**: combinare config, feature key usate nelle
   guard, UI pricing e documentazione. La matrice è un'ipotesi da validare nella
   Fase 6, non un fatto.

**Output.** `vocabolario.json`: candidati con tipo, dominio inferito, punteggio,
confidence, provenance; matrice piani/feature candidata.

**Criteri di accettazione.** Sul subset annotato (Fase 1), la scoperta ritrova piani e
feature key della ground truth con recall misurata e riportata; ogni candidato è
tracciabile alla sua evidenza nel codice.

**Esempio (Reportly).** Candidati forti: `PLAN_LIMITS` con chiavi free/pro/enterprise e
feature `export`/`sso`; `requireFeature(orgId, "export")`; `sub.plan`, `sub.status`
con confronto `!== "active"`. Matrice candidata: `export` → pro+, `sso` → enterprise,
seat 3/25/∞. Provenance: `config/plans.ts` righe 2–6, `lib/guards.ts` righe 3–8.

**Consegna a Claude.** "Implementa la scoperta con match contestuali sui fatti IR e
punteggio. Niente regex su stringhe libere in tutto il repo. Ogni candidato deve portare
confidence e provenance; scrivi il test che misura la recall sul subset annotato."

---

### Fase 5 — Entry point, sink e guard candidate

**Obiettivo.** Costruire il grafo su cui si ragiona: da dove si entra, quali capability
sono riservate, quali controlli le proteggono.

**Input.** IR (Fase 3), vocabolario (Fase 4).

**Attività.**

1. **Enumerare gli entry point** con adapter per framework:
   - Express/Fastify: `app.post(...)`, `router.put(...)`, catene di middleware;
   - Next.js: route handler (`export async function POST`), server action;
   - in seguito: NestJS (controller, `@UseGuards`, decorator), tRPC (procedure),
     GraphQL (resolver), job/worker/webhook.
   Non escludere GET a priori: export e dati premium possono essere sink in GET.
   POST/PUT sono prioritari perché creano risorse e consumano quota, ma il criterio
   è la capability, non il metodo.
2. **Identificare i sink**: capability che la matrice riserva a un tier. Segnali da
   combinare: feature key delle guard esistenti; confronto differenziale (stessa
   funzione chiamata da path gated e da path non gated); nomi e operazioni sensibili
   (`export`, `invite`, `createApiKey`, `configureSso`, `generate`, `bulk`); scritture
   DB o consumi su risorse limitate dal piano.
3. **Identificare le guard candidate**: predicato entitlement (Fase 4) + effetto
   bloccante. Una funzione è un gate se controlla un entitlement e, in caso di
   fallimento, impedisce la capability prima che venga esercitata: `throw`, return
   anticipato, risposta d'errore, redirect, mancata chiamata a `next()`. Il 403 è un
   indizio, non la definizione: un gate può rispondere 401/402/404 o redirect al
   pricing, e un 403 può venire da ruolo, ownership o CSRF.
4. **Summary per funzione**, propagati lungo il call graph: `richiedeFeature(f)`,
   `negaConThrow`, `esegueSink(s)`, `consumaQuota(q, quantità)`,
   `leggeEntitlementDa(source)`. È così che si gestiscono gli N endpoint senza
   analizzarli uno a uno in isolamento: grafo entry point → handler → service →
   repository/API esterne, con summary composti.
5. **Classificare i campi request** per il taint selettivo (Fase 7): principal
   selector (`userId`, `orgId`, `tenantId`), entitlement claim (`plan`, `tier`,
   `isPro`, `subscriptionStatus`), quantity (`seats`, `rows`, `credits`, lunghezza
   di array che consuma quota), feature selector (`format`, `model`, `exportType`),
   object selector (`projectId` di un tenant con piano diverso).

**Output.** Grafo annotato entry point → sink con guard candidate e summary; elenco
sink con feature/tier inferiti e confidence.

**Criteri di accettazione.** Sulle fixture e sul subset annotato, entry point e sink
della ground truth sono ritrovati; ogni guard candidata dichiara predicato, effetto
bloccante e posizione.

**Esempio (Reportly).** Entry point: `POST /export`, `POST /jobs/export` (+ worker).
Sink: `exportAll`, feature `export`, tier richiesto pro (dalla matrice). Guard
candidata: `requireFeature`, predicato `status === "active" ∧ plan include export`,
effetto bloccante `throw`. Summary: handler `/export` = {richiedeFeature(export),
esegueSink(exportAll)}; handler `/jobs/export` + worker = {esegueSink(exportAll)}.

**Consegna a Claude.** "Implementa gli adapter Express e Next.js, l'identificazione di
sink e guard candidate e i summary inter-procedurali. Il 403 è un indizio, non la
definizione di gate: classifica su controllo + blocco."

---

### Fase 6 — Propagazione e conferma controfattuale

**Obiettivo.** Promuovere i candidati a vocabolario confermato, o scartarli, in base
al loro effetto reale sul flusso. Un candidato non è rilevante perché si chiama `plan`
o compare cento volte: è rilevante se **cambiarne il valore cambia i path possibili**.

**Input.** Vocabolario candidato (Fase 4), grafo annotato (Fase 5).

**Attività.**

1. **Seguire la propagazione**: il valore raramente resta con lo stesso nome. Seguire
   catene def-use, alias, campi di oggetti, ritorni di funzione, summary — partendo
   dai flussi dataflow già calcolati da CodeQL (Fase 3) invece di ricalcolarli:
   `const isPro = org.plan !== "free"`, `const limits = PLAN_LIMITS[org.plan]`.
   Due dipendenze: **dai dati** (il valore fluisce in confronti, calcoli di quota,
   scelte di tenant/feature) e **dal controllo** (un branch che usa il valore decide
   se il sink è raggiungibile o bloccato).
2. **Test controfattuale statico**: fissare valori opposti del candidato
   (free/pro, active/canceled, quota disponibile/esaurita) e osservare se cambia la
   raggiungibilità del sink. È la simulazione free/pro senza inviare richieste: a
   ogni branch si accumulano vincoli sul path; se i vincoli richiedono `plan = "pro"`,
   l'ipotesi free è incompatibile e il path è gated; se non richiedono nulla sul
   piano, l'ipotesi free resta compatibile. Vincoli semplici si risolvono con regole
   proprie; vincoli complessi possono andare a un SMT solver (es. Z3) in una seconda
   iterazione.
3. **Classificare l'esito**:
   - cambiare il candidato non altera path o sink → irrilevante (rumore);
   - altera solo la UI → display-only (indizio sulla matrice, non enforcement);
   - valore basso blocca, valore alto permette il sink → guard;
   - altera creazione/consumo fino a un limite → quota guard;
   - valore controllato dall'utente (body/header) → source debole, guard aggirabile.
4. **Chiave differenziale**: se un path verso un sink richiede il predicato P e un
   altro path equivalente verso lo stesso sink non lo richiede, c'è un'inconsistenza
   candidata anche prima di sapere chiamare P "Pro". Questo rende il problema
   trattabile senza conoscere la repo a priori.

**Output.** Vocabolario confermato con classificazione per candidato; per ogni sink,
l'insieme dei predicati che lo proteggono su ciascun path.

**Criteri di accettazione.** Sulle fixture: un candidato display-only non viene
promosso a guard; un candidato decisivo su un path e irrilevante su un altro produce
un'inconsistenza candidata; ogni promozione cita l'evidenza controfattuale.

**Esempio (Reportly).** Fissando `plan = "free"`: su `POST /export`,
`requireFeature` nega e `exportAll` non è raggiunto; su `POST /jobs/export` nessun
predicato dipende da `plan`, quindi `exportAll` resta raggiungibile. Fissando
`plan = "pro"`, entrambi i path raggiungono il sink. Conclusione: `plan` è una guard
vera sul primo path, irrilevante sul secondo → inconsistenza differenziale confermata.

**Consegna a Claude.** "Implementa dipendenze dati/controllo e il test controfattuale
free/pro come accumulo di vincoli sul path. Niente solver finché le regole semplici
non si dimostrano insufficienti su casi reali; documenta dove si fermano."

---

### Fase 7 — Rilevamento delle inconsistenze (il possibile BAC)

**Obiettivo.** Produrre finding azionabili: non "manca un check da qualche parte", ma
un controesempio completo e verificabile.

**Input.** Grafo annotato, vocabolario confermato, matrice piani/feature.

**Attività.**

1. **Reachability con guard dominance**: per ogni coppia (entry point, sink),
   verificare se una guard valida domina il sink su ogni path. Una guard è valida se:
   domina il sink su ogni path; nega davvero; implica il tier richiesto (non uno
   inferiore); legge da source autorevole e fresca; è legata al principal/tenant
   corretto; per le quote, riserva/consuma in modo atomico.
2. **Taint selettivo verso la decisione**: i campi request classificati nella Fase 5
   non devono fluire nella guard, nell'assegnazione di entitlement o nella quota. Se
   il piano viene dal body, da un header o da un cookie non firmato, la guard è
   invalida anche se sintatticamente presente. Se `orgId` viene dal body, verificare
   membership e piano di quell'organizzazione.
3. **Controlli per classe di bug** (Fase 2): guard assente, path alternativo, solo
   client-side, predicato debole, guard dopo il sink, source non fidata, source
   stale/revoca mancante, quota non atomica. Ogni controllo è una regola separata con
   propri test, così i falsi positivi si diagnosticano per classe.
4. **Finding con confidence**: forte quando il confronto differenziale è chiaro e la
   matrice è ben supportata; debole quando tier/sink sono inferiti con bassa
   confidence, ci sono chiamate ignote, o potrebbe esistere una guard in middleware,
   gateway o database non modellata. Il finding dichiara sempre che cosa non è stato
   possibile verificare.
5. **Formato del report** per finding: principal simulato, entry point, path completo
   (file e righe), sink e feature richiesta, guard assente/debole e perché, source
   usata, eccezioni legittime considerate, confidence, passi per la conferma dinamica.

**Output.** `finding.json` + report leggibile per repo; regole per classe di bug con
test sulle fixture.

**Criteri di accettazione.** Sulle fixture della Fase 2, ogni classe produce il finding
atteso e nessun finding sulla variante corretta; sul subset annotato, precision e
recall sono misurate e riportate con i caveat della Fase 10.

**Esempio (Reportly) — il finding completo.**

```text
principal simulato: utente autenticato, org con plan = "free", status = "active"
entry point:        POST /jobs/export (routes/jobs.ts:2)
path:               handler → queue.add("export") → worker → exportAll (lib/export.ts)
sink:               exportAll, feature "export", tier richiesto pro (config/plans.ts)
guard:              assente su questo path; presente e valida su POST /export
source:             mai consultata sul path del job
eccezioni:          nessuna nota (nessun grandfathering/override documentato)
confidence:         alta (confronto differenziale con path gated equivalente)
classe:             path alternativo non gated
```

**Consegna a Claude.** "Implementa dominanza, taint selettivo e le regole per classe
di bug, una alla volta con i suoi test. Ogni finding deve contenere il controesempio
completo; un finding senza path e senza confidence non è accettabile."

---

### Fase 8 — Validazione dinamica e triage

**Obiettivo.** Trasformare finding candidati in vulnerabilità confermate, prima di
disturbare un maintainer. La prova pulita è differenziale: stessa richiesta con
account free e account pro.

**Input.** Finding della Fase 7; repository eseguibile in locale.

**Attività.**

1. **Riproduzione locale**: eseguire l'applicazione in un ambiente controllato
   (container, seed del DB, billing provider simulato o in test mode). Mai contro
   servizi hosted di terzi senza autorizzazione.
2. **Test free/pro**: creare un tenant free e uno pro; eseguire la stessa richiesta
   sull'entry point segnalato. Conferma: il free ottiene la capability Pro (o supera
   la quota), il pro la ottiene legittimamente, e sul path gated di confronto il free
   viene bloccato. Registrare richieste, risposte ed effetti (file esportato, seat
   creati, dati esposti) come evidenza.
3. **Verifica delle eccezioni**: controllare documentazione, changelog, issue e config
   per grandfathering, beta pubbliche, override. Se il comportamento è intenzionale
   e documentato, il finding si chiude come non-vulnerabilità, con nota.
4. **Triage e severità**: impatto reale (dati esposti, costi generati, limiti aggirati),
   prerequisiti (autenticazione, ruolo minimo), riproducibilità, versione interessata.
   Distinguere revenue leak puro da esposizione di dati/funzioni sensibili: la seconda
   è broken function-level authorization a tutti gli effetti.
5. **Proposta di fix** (da allegare alla segnalazione): dove inserire la guard, con
   quale predicato e quale source, riusando i pattern già presenti nel progetto.
   Una segnalazione con fix proposto viene presa più sul serio e chiusa più in fretta.

**Output.** Per ogni finding: esito (confermato / non riproducibile / intenzionale),
evidenza free/pro, severità motivata, fix proposto.

**Criteri di accettazione.** Nessuna segnalazione esce senza conferma dinamica locale
o senza dichiarare esplicitamente perché non è stata possibile.

**Esempio (Reportly).** In locale: tenant free chiama `POST /jobs/export`, il worker
genera il report completo e lo rende scaricabile; lo stesso tenant su `POST /export`
riceve l'errore "Upgrade required". Tenant pro: entrambi i path funzionano.
Conclusione: bypass confermato, severità media (export massivo di dati del proprio
tenant oltre il piano; salirebbe se l'export includesse dati di altri tenant).
Fix proposto: chiamare `requireFeature(orgId, "export")` sia nell'handler del job sia
nel worker prima di `exportAll` (il piano potrebbe cambiare tra accodamento ed
esecuzione).

**Consegna a Claude.** "Prepara l'harness di riproduzione locale e lo script free/pro
per il finding. Non eseguire nulla contro servizi esterni: solo istanze locali."

---

### Fase 9 — Disclosure responsabile e CVE

**Obiettivo.** Far correggere la vulnerabilità e, quando appropriato, ottenere una CVE
che documenti il problema a beneficio di tutti gli utenti del software.

**Input.** Finding confermato con evidenza e fix proposto (Fase 8).

**Attività.**

1. **Canale giusto**: `SECURITY.md` del progetto, GitHub Security Advisories (report
   privato), email di sicurezza del maintainer. Mai issue pubblica con dettagli
   sfruttabili prima della correzione.
2. **Segnalazione completa e sobria**: descrizione, versioni interessate, passi di
   riproduzione locali, evidenza free/pro, impatto, fix proposto, credito richiesto.
   Niente enfasi commerciale, niente minacce, niente scadenze aggressive.
3. **Tempi**: proporre una finestra ragionevole (tipicamente 90 giorni, flessibile se
   il maintainer sta lavorando alla fix); restare disponibili per chiarimenti e per
   verificare la correzione.
4. **CVE**: se il progetto usa GitHub Security Advisories, il maintainer può richiedere
   la CVE tramite GitHub come CNA; in alternativa, una CNA competente per il progetto.
   La CVE la assegna chi ha autorità sul prodotto: il nostro compito è fornire
   descrizione accurata, versioni interessate/corrette e riferimenti. Non ogni bug di
   entitlement merita una CVE: se il maintainer lo classifica come scelta di prodotto
   o bug non di sicurezza, si accetta la decisione e si registra l'esito.
5. **Pubblicazione post-fix**: solo dopo la correzione e l'eventuale advisory, si
   possono pubblicare dettagli tecnici (e usarli nel paper), citando il maintainer e
   la CVE. Prima della fix, i dettagli restano privati.
6. **Registro degli esiti**: segnalato, confermato, corretto, CVE assegnata, rifiutato
   come intenzionale, senza risposta. Il registro è un risultato del progetto quanto
   lo strumento: misura l'impatto reale.

**Output.** Segnalazioni inviate, registro esiti, eventuali advisory/CVE.

**Criteri di accettazione.** Ogni segnalazione ha canale privato, evidenza, fix
proposto e data; nessun dettaglio sfruttabile è pubblico prima della correzione.

**Esempio (Reportly).** Report privato via GitHub Security Advisory: titolo "Utenti
free possono esportare report completi tramite POST /jobs/export (feature Pro)",
riproduzione locale, confronto con `POST /export` correttamente gated, fix proposto
(guard in handler e worker). Il maintainer conferma, rilascia la fix, richiede la CVE
tramite GitHub; dopo il rilascio, il caso entra — anonimizzato se richiesto — tra gli
esempi del paper.

**Consegna a Claude.** "Redigi la bozza di segnalazione dai dati del finding confermato,
in inglese se il progetto è internazionale. La invio io, dopo averla riletta: Claude
non contatta maintainer in autonomia."

---

### Fase 10 — Valutazione e iterazione

**Obiettivo.** Sapere quanto lo strumento è bravo, in modo onesto e difendibile in
review, e decidere dove investire dopo.

**Input.** Ground truth (Fase 1), finding (Fase 7), esiti di validazione e disclosure
(Fasi 8–9).

**Attività.**

1. **Metriche con caveat dichiarati**: precision sul subset annotato e sui finding
   triagiati; recall sulle CVE note (regressione) e sul subset annotato, dichiarando
   che nessuna delle due è recall su vulnerabilità ignote; tasso di conferma dinamica;
   esiti di disclosure.
2. **Baseline di confronto**: regole Semgrep e query CodeQL generiche scritte a mano
   per lo stesso problema (pattern lessicali, taint source→sink) e un LLM auditor,
   sullo stesso corpus, escludendo le repo del pilot di Fase 1 dalla valutazione
   dell'LLM. Poiché il nostro strumento usa CodeQL come estrattore, la baseline CodeQL
   va definita con cura: query generiche senza il nostro modello, così il confronto
   misura il valore aggiunto del modello di consistenza (matrice, dominanza,
   controfattuale), non del motore. Il contributo è quel modello, non "un altro
   detector": la baseline serve a dimostrarlo.
3. **Analisi degli errori**: falsi positivi per classe (guard in middleware non
   modellata, eccezioni legittime, matrice inferita male), falsi negativi per classe
   (chiamate ignote, framework non supportato, sink non riconosciuto). Ogni errore
   ricorrente diventa un'attività di una fase precedente.
4. **Estensioni in ordine di valore**: adapter NestJS/tRPC/GraphQL e job; classi
   stale/quota complete; solver SMT per vincoli complessi; secondo linguaggio
   (Python: Django/FastAPI/Flask) come studio di trasferibilità del modello.
5. **Congelamento del corpus** per il paper solo dopo l'allargamento del pool
   (target Fase 1) e con funnel documentato.

**Output.** Rapporto di valutazione, analisi degli errori, roadmap aggiornata.

**Criteri di accettazione.** Ogni numero riportato ha denominatore, subset e caveat;
nessuna percentuale senza contesto.

**Esempio (Reportly).** Nel rapporto, Reportly (fixture) conta come un vero positivo
della classe "path alternativo" nel test sulle fixture, non nel corpus reale: le
fixture misurano la correttezza delle regole, il corpus misura il mondo. Tenere i due
piani separati è ciò che rende i numeri credibili.

**Consegna a Claude.** "Calcola le metriche dai registri esistenti e produci l'analisi
degli errori per classe. Se un numero non ha denominatore chiaro, segnalalo invece di
riportarlo."

---

## 3. Struttura di lavoro suggerita

Stack: Python 3.12 + `uv` workspace, CodeQL CLI (versione bloccata in
`configs/toolchain.yaml`), DuckDB/Parquet per il corpus, `pydantic` per manifest e IR,
`networkx` per i grafi (dominatori), Z3 solo se servirà.

```text
stage/                     # repo open source
  configs/         query di scoperta, filtri, toolchain bloccata (dati versionati, Fase 1)
  doc/             ROADMAP, modello.md, etica.md, valutazione.md, decisions/
  packages/
    common/        schemi condivisi: manifest del corpus (contratto motore 1 → motore 2), IR
    corpus/        MOTORE 1: scoperta, filtri, misure, funnel (Fase 1)
    pilot/         schede pilot LLM con verifica delle citazioni (Fase 1.4–1.6)
    analyzer/      MOTORE 2
      src/analyzer/
        extract/   pipeline CodeQL e query di esportazione fatti (Fase 3)
        ir/        schema IR versionato (Fase 3)
        vocab/     scoperta vocabolario (Fase 4)
        graph/     entry point, sink, guard, summary (Fase 5)
        flow/      propagazione e controfattuale (Fase 6)
        rules/     rilevamento per classe di bug (Fase 7)
        report/    finding.json e report leggibile (Fase 7)
      ql/          pack CodeQL di esportazione fatti
  fixtures/        coppie vulnerabile/corretto per classe di bug (Fase 2)
  results/         snapshot del manifest, funnel, CSV per le figure
  notebooks/       analisi e figure
  docker/          toolchain riproducibile
  harness/         riproduzione locale free/pro (Fase 8)
  data/            (ignorato da git) snapshot API, cloni, database CodeQL
```

Ground truth annotata e CVE di regressione vivono in `results/` solo se già pubbliche.
Il registro di disclosure (Fase 9) e ogni dettaglio di vulnerabilità non ancora corretta
vivono in un **repository privato separato**, mai in questo repo open source. Anche il
paper vive in un repo separato e privato fino alla pubblicazione.

Regole di ingaggio con Claude durante l'implementazione:

- una fase alla volta, con i suoi criteri di accettazione come definizione di "fatto";
- ogni modifica rilevante aggiorna `CHANGELOG.md` (sezione `[Unreleased]`) nello stesso
  passo, non dopo;
- test prima o insieme al codice, mai dopo "se avanza tempo";
- ogni inferenza dell'analyzer porta confidence e provenance;
- le chiamate non risolte e i file saltati si contano e si riportano, non si nascondono;
- nessuna azione verso l'esterno (contattare maintainer, testare servizi hosted)
  senza decisione esplicita di Nicolò;
- le scelte aperte si risolvono con l'opzione più semplice che soddisfa i criteri,
  motivata in una nota breve.

## 4. Definizione di successo

Il progetto ha successo se, alla fine del percorso:

1. lo strumento analizza repository TypeScript reali senza intervento manuale per-repo;
2. i finding arrivano con controesempio completo (principal free, entry point, path,
   sink Pro, guard assente/debole) e confidence motivata;
3. almeno una parte dei finding è confermata dinamicamente in locale;
4. le segnalazioni ai maintainer producono correzioni reali e, quando il maintainer
   lo riconosce, CVE assegnate;
5. la valutazione dichiara precision/recall con denominatori e caveat, inclusi i
   limiti (recall su CVE note ≠ recall su ignote; campione GitHub biased verso
   progetti recenti e lessico moderno).

Il punto non è collezionare CVE: è dimostrare che una dimensione di autorizzazione
finora ignorata dall'analisi statica — il piano, lo stato contrattuale, la quota —
può essere verificata staticamente, e che farlo migliora software reale.
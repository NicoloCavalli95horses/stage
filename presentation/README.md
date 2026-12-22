# Presentation

Script che generano **codice LaTeX per il paper** (tabelle e macro con i numeri) e **figure**
a partire da uno snapshot del corpus (`results/<snapshot_id>/`, prodotto da
`stage-corpus build`). Ogni tabella e figura ha anche un'**anteprima PNG** in `out/`.

## Uso

Dalla root del repo:

```bash
uv run stage-present list                                   # snapshot disponibili
uv run stage-present build                                  # snapshot più recente
uv run stage-present build --snapshot-id corpus-2026-12-22
uv run stage-present build --export-paper ~/Desktop/stage-paper   # copia anche nel paper
uv run stage-present build --no-png-tables                  # senza pdflatex
```

Output in `presentation/out/<snapshot_id>/` (ignorato da git: si rigenera sempre dallo
snapshot):

```text
tex/
  numbers.tex            macro \corpus... con i numeri citati nel testo
  table_funnel.tex       funnel PR -> repo eleggibili
  table_queries.tex      per query: PR, % che passano le regole, candidate, eleggibili
  table_top_repos.tex    le 15 repo eleggibili con più stelle
figures/                 PDF vettoriali, larghezza di colonna IEEE (3.5 in), font Times
  fig_funnel_repos.pdf
  fig_query_pass_rate.pdf
  fig_eligible_per_query.pdf
  fig_stars_distribution.pdf
png/                     anteprime di tutte le tabelle e figure (200 dpi)
```

Con `--export-paper <dir>` i `.tex` vengono copiati in `<dir>/tables/` e i PDF in
`<dir>/charts/`, cioè le cartelle del repo del paper.

## Nel paper

Nel preambolo:

```latex
\usepackage{booktabs}
\input{tables/numbers.tex}
```

Le tabelle sono solo `tabular`: float, didascalia e label restano nel paper.

```latex
\begin{table}[t]
  \centering
  \caption{Corpus funnel (snapshot \corpusSnapshotId).}
  \label{tab:funnel}
  \input{tables/table_funnel.tex}
\end{table}

\begin{figure}[t]
  \centering
  \includegraphics[width=\columnwidth]{charts/fig_funnel_repos.pdf}
  \caption{Repositories remaining after each filter (log scale).}
  \label{fig:funnel}
\end{figure}

Of the \corpusPrHits{} PRs returned by GitHub, \corpusPrPass{} (\corpusPrPassRate) pass the
title rules; \corpusEligibleRepos{} repositories are eligible.
```

Per `fig_eligible_per_query`, la didascalia deve dire che una repo trovata da più query conta
una volta per ciascuna.

## Scelte grafiche

Una serie e una sola unità per grafico (il funnel mostra solo le repo; il passaggio PR → repo
è nella tabella); colore unico `#257de0`; testo grigio scuro, griglia chiara; etichette con i
valori solo nel funnel. Font Times (TeX Gyre Termes) come IEEEtran; font TrueType incorporati
nei PDF (IEEE PDF eXpress rifiuta i font Type 3). Le anteprime delle tabelle sono compilate con
`pdflatex` (`standalone` + `newtx`), quindi corrispondono a come appariranno nel paper.

## Aggiungere una tabella o una figura

- Tabella: una funzione in `src/stage_presentation/tex.py` che riceve lo `Snapshot` e restituisce
  il `tabular`, registrata in `TABLES` in `render.py`.
- Figura: una funzione in `src/stage_presentation/charts.py` che restituisce una `Figure`,
  registrata in `CHARTS`.

## Requisiti e test

TeX Live (`pdflatex`, pacchetti `standalone`, `booktabs`, `newtx`) e `pdftoppm` (poppler) per le
anteprime delle tabelle; senza, usa `--no-png-tables`.

```bash
uv run pytest presentation
```

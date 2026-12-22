"""Figures for the paper: one series and one unit per chart, IEEE column width, Times-like font.

Colors follow the dataviz reference palette (series slot 1 on a white surface); text uses the
text inks, never the series color.
"""

from collections.abc import Callable
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.axes import Axes  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402
from matplotlib.ticker import FuncFormatter, MaxNLocator, PercentFormatter  # noqa: E402

from stage_presentation.data import FunnelRow, Snapshot  # noqa: E402

COLUMN_WIDTH_IN = 3.5  # IEEEtran \columnwidth
SERIES = "#257de0"
TEXT = "#191919"
TEXT_2 = "#666666"
GRID = "#e3e3df"

PLAIN_LABELS = {
    "candidate_repos": "Candidate repositories",
    "found": "Still available",
    "dedupe_renamed": "Renamed merged",
    "public": "Public",
    "has_default_branch": "Has default branch",
    "not_fork": "Not forks",
    "not_mirror": "Not mirrors",
    "not_archived": "Not archived",
    "js_ts_scope": "TS/JS ≥ 50% of bytes",
    "min_stars": "≥ 100 stars",
    "active_12m": "Pushed in last 12 months",
}

STYLE: dict[str, Any] = {
    "font.family": "serif",
    "font.serif": [
        "TeX Gyre Termes",
        "Nimbus Roman",
        "Times New Roman",
        "STIXGeneral",
        "DejaVu Serif",
    ],
    "mathtext.fontset": "stix",
    "font.size": 8,
    "axes.titlesize": 8,
    "axes.labelsize": 8,
    "xtick.labelsize": 7.5,
    "ytick.labelsize": 7.5,
    "text.color": TEXT,
    "axes.labelcolor": TEXT_2,
    "xtick.color": TEXT_2,
    "ytick.color": TEXT,
    "axes.edgecolor": GRID,
    "axes.linewidth": 0.6,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.grid": True,
    "axes.grid.axis": "x",
    "grid.color": GRID,
    "grid.linewidth": 0.5,
    "axes.axisbelow": True,
    "savefig.bbox": "tight",
    "savefig.pad_inches": 0.02,
    "pdf.fonttype": 42,  # embed TrueType: IEEE PDF eXpress rejects Type 3 fonts
}

THOUSANDS = FuncFormatter(lambda x, _: f"{x:,.0f}")


def _hbars(
    labels: list[str], values: list[float], height_per_bar: float = 0.2
) -> tuple[Figure, Axes]:
    fig, ax = plt.subplots(figsize=(COLUMN_WIDTH_IN, 0.35 + height_per_bar * len(labels)))
    y = list(range(len(labels)))[::-1]  # first item on top
    ax.barh(y, values, height=0.55, color=SERIES, linewidth=0)
    ax.set_yticks(y, labels)
    ax.tick_params(axis="y", length=0)
    ax.spines["left"].set_visible(False)
    return fig, ax


def funnel_repos(s: Snapshot) -> Figure:
    steps: list[FunnelRow] = []
    prev: int | None = None
    for f in s.repo_funnel:
        if prev is None or f.remaining != prev:
            steps.append(f)
        prev = f.remaining
    fig, ax = _hbars(
        [PLAIN_LABELS.get(f.step, f.step) for f in steps], [f.remaining for f in steps]
    )
    ax.set_xscale("log")
    ax.xaxis.set_major_formatter(THOUSANDS)
    ax.set_xlabel("Repositories remaining (log scale)")
    for y, f in zip(range(len(steps))[::-1], steps, strict=True):
        ax.annotate(f"{f.remaining:,}", (f.remaining, y), xytext=(3, 0), textcoords="offset points",
                    va="center", fontsize=7, color=TEXT)  # fmt: skip
    ax.set_xlim(right=ax.get_xlim()[1] * 2.2)  # room for the value labels
    return fig


def query_pass_rate(s: Snapshot) -> Figure:
    qs = sorted((q for q in s.queries if q.pr_hits), key=lambda q: -q.pass_rate)
    fig, ax = _hbars([q.query_id.removeprefix("pr_") for q in qs], [100 * q.pass_rate for q in qs])
    ax.set_xlim(0, 100)
    ax.xaxis.set_major_formatter(PercentFormatter(decimals=0))
    ax.set_xlabel("PRs returned by GitHub that pass the title rules")
    return fig


def eligible_per_query(s: Snapshot) -> Figure:
    qs = sorted(s.queries, key=lambda q: -q.repos_eligible)
    fig, ax = _hbars([q.query_id.removeprefix("pr_") for q in qs], [q.repos_eligible for q in qs])
    ax.xaxis.set_major_locator(MaxNLocator(integer=True))
    ax.xaxis.set_major_formatter(THOUSANDS)
    # A repository found by several queries counts once per query: say so in the caption.
    ax.set_xlabel("Eligible repositories per query")
    return fig


def stars_distribution(s: Snapshot) -> Figure:
    stars = [r["metadata"]["stars"] for r in s.manifest]
    fig, ax = plt.subplots(figsize=(COLUMN_WIDTH_IN, 1.6))
    if stars:
        lo, hi = max(min(stars), 1), max(stars)
        bins = [lo * (hi / lo) ** (i / 20) for i in range(21)] if hi > lo else [lo, lo + 1]
        ax.hist(stars, bins=bins, color=SERIES, edgecolor="white", linewidth=0.6)
        ax.set_xscale("log")
    ax.xaxis.set_major_formatter(THOUSANDS)
    ax.set_xlabel("GitHub stars (log scale)")
    ax.set_ylabel("Eligible repositories")
    ax.yaxis.set_major_locator(MaxNLocator(integer=True))
    ax.grid(axis="y")
    ax.grid(axis="x", visible=False)
    return fig


CHARTS: dict[str, Callable[[Snapshot], Figure]] = {
    "funnel_repos": funnel_repos,
    "query_pass_rate": query_pass_rate,
    "eligible_per_query": eligible_per_query,
    "stars_distribution": stars_distribution,
}

import json
import shutil
from pathlib import Path

import pytest

from stage_presentation import tex
from stage_presentation.data import load_snapshot
from stage_presentation.render import build_assets, export_to_paper, table_png

FUNNEL = """order,step,unit,remaining
0,pr_hits,pr,100
1,title_filter,pr,40
2,candidate_repos,repo,30
3,found,repo,30
4,dedupe_renamed,repo,29
5,not_fork,repo,20
6,min_stars,repo,2
"""
QUERIES = """query_id,pr_hits,pr_pass,repos_pass,repos_eligible
pr_plan_gating,60,30,22,2
pr_free_tier,40,10,9,0
"""


def _record(name: str, stars: int) -> dict:
    return {
        "ref": {"full_name": name, "url": f"https://github.com/{name}"},
        "discovered_by": [{"query_id": "pr_plan_gating", "pr_count": 1, "evidence": "u"}],
        "metadata": {"stars": stars, "license_spdx": "MIT", "owner_type": "Organization"},
    }


@pytest.fixture
def results(tmp_path: Path) -> Path:
    d = tmp_path / "results" / "corpus-2026-12-22"
    d.mkdir(parents=True)
    (d / "funnel.csv").write_text(FUNNEL)
    (d / "queries.csv").write_text(QUERIES)
    (d / "manifest.jsonl").write_text(
        "\n".join(json.dumps(_record(n, s)) for n, s in [("acme/app_x", 900), ("b/c", 150)])
    )
    (d / "snapshot.json").write_text(
        json.dumps({"snapshot_id": d.name, "reference_date": "2026-12-22"})
    )
    return tmp_path / "results"


def test_escape_and_numbers() -> None:
    assert tex.esc("a_b & 50% #1") == r"a\_b \& 50\% \#1"
    assert tex.num(12345) == "12,345"


def test_funnel_table_skips_steps_that_remove_nothing(results: Path) -> None:
    t = tex.funnel_table(load_snapshot(results, "corpus-2026-12-22"))
    assert "Still available" not in t  # found: 30 -> 30
    assert r"PRs passing the title rules & pr & 40 & 60 \\" in t
    assert r"Candidate repositories & repo & 30 &  \\" in t  # unit change: nothing removed
    assert r"$\geq$ 100 stars & repo & 2 & 18 \\" in t
    assert t.count(r"\toprule") == 1 and t.count(r"\bottomrule") == 1


def test_numbers_macros(results: Path) -> None:
    n = tex.numbers(load_snapshot(results, "corpus-2026-12-22"))
    assert r"\newcommand{\corpusEligibleRepos}{2}" in n
    assert r"\newcommand{\corpusPrPassRate}{40\%}" in n
    assert r"\newcommand{\corpusEligibleMedianStars}{900}" in n


def test_top_repos_escapes_names(results: Path) -> None:
    t = tex.top_repos_table(load_snapshot(results, "corpus-2026-12-22"))
    assert r"\texttt{acme/app\_x}" in t


def test_build_assets_and_export(results: Path, tmp_path: Path) -> None:
    s = load_snapshot(results, "corpus-2026-12-22")
    out = tmp_path / "out"
    written = build_assets(s, out, png_tables=False)
    names = {p.name for p in written}
    assert {
        "numbers.tex",
        "table_funnel.tex",
        "fig_funnel_repos.pdf",
        "fig_funnel_repos.png",
    } <= names
    paper = tmp_path / "paper"
    copied = export_to_paper(s, out, paper)
    assert (paper / "tables" / "table_funnel.tex") in copied
    assert (paper / "charts" / "fig_stars_distribution.pdf") in copied


@pytest.mark.skipif(not shutil.which("pdflatex"), reason="needs TeX Live")
def test_table_compiles_to_png(results: Path, tmp_path: Path) -> None:
    src = tmp_path / "t.tex"
    src.write_text(tex.funnel_table(load_snapshot(results, "corpus-2026-12-22")))
    png = table_png(src, tmp_path / "t.png")
    assert png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

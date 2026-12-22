"""Write assets: tables (.tex + PNG preview compiled with pdflatex) and figures (PDF + PNG)."""

import shutil
import subprocess
import tempfile
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.figure import Figure

from stage_presentation import charts, tex
from stage_presentation.data import Snapshot

PNG_DPI = 200

TABLES = {
    "funnel": tex.funnel_table,
    "queries": tex.queries_table,
    "top_repos": tex.top_repos_table,
}


class RenderError(RuntimeError):
    pass


def build_assets(s: Snapshot, out: Path, png_tables: bool = True) -> list[Path]:
    """Write everything for one snapshot under out/<snapshot_id>/ and return the paths."""
    root = out / s.snapshot_id
    tex_dir, fig_dir, png_dir = root / "tex", root / "figures", root / "png"
    for d in (tex_dir, fig_dir, png_dir):
        d.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    numbers = tex_dir / "numbers.tex"
    numbers.write_text(tex.numbers(s), encoding="utf-8")
    written.append(numbers)

    for name, make in TABLES.items():
        path = tex_dir / f"table_{name}.tex"
        path.write_text(make(s), encoding="utf-8")
        written.append(path)
        if png_tables:
            written.append(table_png(path, png_dir / f"table_{name}.png"))

    with plt.rc_context(charts.STYLE):  # pyright: ignore[reportArgumentType]
        for name, make in charts.CHARTS.items():
            fig = make(s)
            written += save_figure(fig, fig_dir / f"fig_{name}.pdf", png_dir / f"fig_{name}.png")
    return written


def save_figure(fig: Figure, pdf: Path, png: Path) -> list[Path]:
    fig.savefig(pdf)
    fig.savefig(png, dpi=PNG_DPI)
    plt.close(fig)
    return [pdf, png]


def table_png(tex_file: Path, png: Path) -> Path:
    """Compile the tabular in a standalone document and rasterise it."""
    for tool in ("pdflatex", "pdftoppm"):
        if shutil.which(tool) is None:
            raise RenderError(
                f"{tool} not found: install TeX Live / poppler, or use --no-png-tables"
            )
    with tempfile.TemporaryDirectory() as tmp:
        doc = Path(tmp) / "table.tex"
        doc.write_text(tex.standalone(tex_file.read_text(encoding="utf-8")), encoding="utf-8")
        run = subprocess.run(
            ["pdflatex", "-interaction=nonstopmode", "-halt-on-error", doc.name],
            cwd=tmp, capture_output=True, text=True, check=False,
        )  # fmt: skip
        if run.returncode != 0:
            tail = "\n".join(run.stdout.splitlines()[-15:])
            raise RenderError(f"pdflatex failed on {tex_file.name}:\n{tail}")
        subprocess.run(
            ["pdftoppm", "-png", "-r", str(PNG_DPI), "-singlefile", "table.pdf", "table"],
            cwd=tmp, check=True, capture_output=True,
        )  # fmt: skip
        shutil.copyfile(Path(tmp) / "table.png", png)
    return png


def export_to_paper(s: Snapshot, out: Path, paper: Path) -> list[Path]:
    """Copy .tex into <paper>/tables/ and figure PDFs into <paper>/charts/ (paper repo layout)."""
    root = out / s.snapshot_id
    copied = []
    for src, dest_dir in [
        *((p, paper / "tables") for p in sorted((root / "tex").glob("*.tex"))),
        *((p, paper / "charts") for p in sorted((root / "figures").glob("*.pdf"))),
    ]:
        dest_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest_dir / src.name)
        copied.append(dest_dir / src.name)
    return copied

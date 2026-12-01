# LaTeX Packages by Usage

How often is each LaTeX package actually used in practice? This repository ranks LaTeX packages across **2.78 million arXiv papers** (1990–2026), covering **27,511 distinct packages**, based on the [arXiv Complete Corpus](https://huggingface.co/datasets/secemp9/arxiv-complete) dataset on Hugging Face (published by `secemp9`).

**[Browse the data online →](https://dominikpeters.github.io/latex-packages-by-usage/)**

In the browser you can filter by arXiv category (e.g. `cs.CV` or `math`), package kind (such as [fonts](https://dominikpeters.github.io/latex-packages-by-usage/?kind=fonts) or [symbols](https://dominikpeters.github.io/latex-packages-by-usage/?kind=symbols)), year range, and bundled `.sty` files, click any package to plot its yearly trend, switch to recursive dependency mode, or download CSVs.

## Top 25 packages (2023–2025)

Direct `\usepackage` / `\RequirePackage` declarations across the 662,153 papers submitted in the last three complete years:

| # | Package | Papers | % of papers |
|---:|---|---:|---:|
| 1 | `graphicx` | 521,605 | 78.77% |
| 2 | `amsmath` | 513,454 | 77.54% |
| 3 | `amssymb` | 419,302 | 63.32% |
| 4 | `hyperref` | 404,452 | 61.08% |
| 5 | `xcolor` | 321,909 | 48.62% |
| 6 | `amsfonts` | 289,743 | 43.76% |
| 7 | `multirow` | 276,393 | 41.74% |
| 8 | `booktabs` | 274,982 | 41.53% |
| 9 | `amsthm` | 211,441 | 31.93% |
| 10 | `inputenc` | 192,227 | 29.03% |
| 11 | `url` | 188,201 | 28.42% |
| 12 | `bm` | 186,377 | 28.15% |
| 13 | `color` | 179,121 | 27.05% |
| 14 | `fontenc` | 169,801 | 25.64% |
| 15 | `subcaption` | 166,186 | 25.10% |
| 16 | `float` | 151,672 | 22.91% |
| 17 | `caption` | 149,553 | 22.59% |
| 18 | `enumitem` | 149,297 | 22.55% |
| 19 | `mathtools` | 146,419 | 22.11% |
| 20 | `algorithm` | 140,790 | 21.26% |
| 21 | `tikz` | 136,583 | 20.63% |
| 22 | `array` | 118,273 | 17.86% |
| 23 | `microtype` | 110,882 | 16.75% |
| 24 | `mathrsfs` | 104,221 | 15.74% |
| 25 | `geometry` | 101,822 | 15.38% |

## Querying the dataset locally

The full paper-level tables are available in `data/` as Parquet files (`papers.parquet` and `paper_packages.parquet`), so you can query them directly with DuckDB or use the included CLI (Python 3.11+):

```sh
python -m pip install -r requirements.txt

python query_packages.py --limit 25
python query_packages.py --all-years --category math
python query_packages.py --by-year --category cs.CV --package graphicx --package tikz
python query_packages.py --category cs --exclude-bundled
python query_packages.py --recursive --limit 25
```

By default, rankings use the last three complete years (2023–2025) and print CSV. `--category` accepts either a broad field (`cs`, `math`) or a specific primary category (`cs.CV`).

## How it works (and a few caveats)

The data is derived from a pinned snapshot of the [arXiv Complete Corpus (`secemp9/arxiv-complete`)](https://huggingface.co/datasets/secemp9/arxiv-complete/tree/cee894837962fede5612cccf2a4c7cacf49b4c3a) on Hugging Face, which makes the full arXiv LaTeX source archive convenient to scan as Parquet shards. Out of 3.15 million arXiv records in that snapshot, **2,782,301** have parseable LaTeX source (the rest are non-LaTeX submissions, PDF wrappers, withdrawal stubs, or multi-file submissions without an unambiguous main file).

For each paper, the scanner selects the main `.tex` file, follows local `\input` and `\include` calls in the preamble before `\begin{document}`, and records literal `\usepackage` and `\RequirePackage` declarations (skipping comments and `\iffalse` blocks). Macro-generated package names and most conditionals are not evaluated. Years are taken from the first submission date in arXiv metadata, while the source is from the snapshot (which may be a later revision). 2026 is a partial year through August 2026.

- **Bundled `.sty`:** Many submissions include custom `.sty` files alongside their `.tex` source (for example, conference templates such as `neurips_2024` or `icml2024`). Those are flagged with `bundled_sty`, and `--exclude-bundled` omits them while keeping the same paper denominator.
- **Recursive mode:** By default, only direct declarations are counted. `--recursive` (and the **Recursive** toggle on the site) expands each paper's direct packages and `document_class` through a static TeX Live 2026 dependency graph in [`data/package_deps.json`](data/package_deps.json), deduplicating per paper. Because this is a static scan of a single TeX Live snapshot, it only captures unconditional loads and does not include dependencies inside author-bundled `.sty` files.
- **Package kinds:** The ~1,000 most-used packages are tagged by kind (up to two tags each) in [`data/package_kinds.json`](data/package_kinds.json) so you can browse subsets such as fonts, plotting, or tables.

## Rebuilding

If you want to run the web browser locally or regenerate any of the files:

```sh
python build_site_data.py && python -m http.server -d site   # local web preview
python build_package_deps.py                                  # refresh TeX Live dependency graph
python scan_corpus.py --work-dir /tmp/checkpoints --workers 4 # re-scan the ~160 GB arXiv shards
```

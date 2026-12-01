# latex-packages-by-usage
Based on an arXiv corpus, rank latex packages by how often they are used

## Rankings and trends

Install the Python 3.11+ dependencies in a virtual environment with
`python -m pip install -r requirements.txt`. Query the Parquet tables with
DuckDB through the CLI. The default ranking is based on the last three
complete submission years (2023–2025 for this snapshot).

```sh
python query_packages.py --limit 20
python query_packages.py --all-years --category math
python query_packages.py --by-year --category cs.CV --package graphicx --package tikz
python query_packages.py --category cs --exclude-bundled
python query_packages.py --recursive --limit 20
```

The CLI produces CSV. `--category` accepts a broad field or an exact primary
category. `--exclude-bundled` counts declarations without a matching
submitted style file and retains the same eligible-paper denominator.
`--recursive` expands each paper's direct packages and `document_class` through
the static TeX Live dependency graph in `data/package_deps.json` (rebuilt via
`python build_package_deps.py`). The yearly view includes the partial 2026
cohort unless the year range is narrowed.

| File | One row per | Columns |
|---|---|---|
| `data/papers.parquet` | arXiv metadata record | `paper_id`, `first_submission_date`, `primary_category`, `document_class`, `analysis_status`, `unresolved_inputs` |
| `data/paper_packages.parquet` | paper and declared package | `paper_id`, `package`, `bundled_sty` |

### Web browser (GitHub Pages)

The static browser in `site/` supports filtering by arXiv category, package kind,
year range, direct vs. recursive mode, and bundled `.sty` exclusion, plotting yearly
package trends, and downloading CSV. `.github/workflows/pages.yml` builds the
pre-aggregated JSON files from `data/` and deploys `site/` to GitHub Pages. To
preview locally:

```sh
python build_site_data.py
python -m http.server -d site
```

**Package kind** uses the curated tags in
[`data/package_kinds.json`](data/package_kinds.json). The reviewed set covers
the 1,000 most-declared package names in 2023–2025 and eight additional names
from the original all-time shortlist. The Luna agents used CTAN descriptions
and TeX Live file ownership. Each package can have up to two tags. Unclassified
names remain visible under **All kinds**.

Select **Fonts** for packages that provide or select named typefaces, including
math typefaces. **Font tools** covers general selection, font encoding, and
typography tools. **Symbols** covers packages that supply additional glyphs
and specialist alphabets. Open either ranking directly with `?kind=fonts`
or `?kind=symbols`.

### Rebuild the tables

```sh
python -B -m unittest -v
python scan_corpus.py --work-dir /path/to/checkpoints --workers 4
```

The scan downloads the 80 `latex` shards (about 160 GB in total) from the
pinned snapshot. Each worker keeps at most one downloaded shard at a time
and deletes it after writing its checkpoint. Repeat the command with the
same work directory to resume. Use `--shards 0 19 73` to benchmark those
shards before the full pass. `data/manifest.json` records the snapshot
revision and the analysis status counts.

### What the full scan measures

The scan chooses a document entry point from submitted `.tex` and `.ltx`
files, prioritizing shallower paths and common main filenames. It drops a
paper when equally ranked candidates disagree on the class or packages.
It reads direct, literal package declarations before `\begin{document}`
and follows local `\input` and `\include` references recursively. The local
search uses the entry-point directory, submission root, then the including
file's directory. It records unresolved references, including external
files and cycles, and counts the declarations it can read.

A matching `bundled_sty` means the submission contains a `.sty` with that
name or the explicitly declared relative path. The metric covers direct
declarations. The scanner handles common lexical syntax and leaves
macro-generated names, class and package dependencies, and most conditional
execution outside the analysis. It uses first submission dates from metadata
and source from the snapshot, which may reflect later revisions.

## Prototype validation

The original sample prototype counts one declaration per paper and package. It reads literal
`\usepackage` and `\RequirePackage` declarations at the top level of the
assembled preamble. Papers with a recognizable LaTeX document and zero
declarations contribute to the denominator. The extractor skips PDF wrappers,
withdrawal stubs, sources without a recognizable LaTeX document boundary, and
papers the dataset assembled by concatenating files without reliably choosing a
main file.

The scanner handles comments, optional arguments and package lists. Its output
measures declarations. Dependencies introduced by document classes and other
packages, macro-generated names, and declarations inside brace groups fall
outside that measure. The scanner skips literal `\iffalse` branches and leaves
other conditions unevaluated.

Run from the repository with Python 3.11 or later and PyArrow installed. The
commands download about 1.7 GB from the
[pinned arXiv Complete Corpus snapshot](https://huggingface.co/datasets/secemp9/arxiv-complete/tree/cee894837962fede5612cccf2a4c7cacf49b4c3a).

```sh
python -m pip install pyarrow
python -B -m unittest -v test_validate_sample

work_dir=$(mktemp -d)
snapshot=https://huggingface.co/datasets/secemp9/arxiv-complete/resolve/cee894837962fede5612cccf2a4c7cacf49b4c3a
curl -fL "$snapshot/sample/train-00000-of-00001.parquet" -o "$work_dir/sample.parquet"
curl -fL "$snapshot/metadata/train-00000-of-00001.parquet" -o "$work_dir/metadata.parquet"
python -B validate_sample.py \
  --sample "$work_dir/sample.parquet" \
  --metadata "$work_dir/metadata.parquet" \
  --output "$work_dir/results"
ls "$work_dir/results"
```

`ranking.csv` and `yearly_packages.csv` give counts and eligible-paper
percentages. `yearly_coverage.csv` gives the sample and eligible paper totals per
year. `papers.csv` records eligibility and diagnostics, and
`paper_packages.csv` records the underlying paper–package pairs.
The `preamble_input_count` diagnostic flags surviving top-level `\input` and
`\include` commands. Some point to raw submitted files containing additional
declarations, and some point to external files. The sample prototype counts the
declarations it sees in the assembled text.

Years are based on the first submission date in arXiv metadata. Declarations
come from the source held by the snapshot, which may reflect revisions after
first submission. The 991-paper sample is for validation. Its coverage and
package percentages apply to the sample, and 2026 is a partial year.

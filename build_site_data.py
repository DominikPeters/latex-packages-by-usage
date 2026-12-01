"""Build pre-aggregated JSON data files for the static web browser."""

import argparse
from collections import defaultdict
import json
from pathlib import Path

import duckdb

from package_deps import closure_edge_rows, load_deps


def _write_agg_tree(
    rows: list[tuple],
    base_year: int,
    num_years: int,
    categories_meta: list[dict],
    out_dir: Path,
    stride: int,
) -> None:
    """Write all.json and cat/<id>.json from (primary_category, package, year, *counts) rows."""
    out_dir.mkdir(parents=True, exist_ok=True)
    cat_dir = out_dir / "cat"
    cat_dir.mkdir(parents=True, exist_ok=True)

    ncols = stride - 1  # number of count columns per year
    all_agg: dict[str, dict[int, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0] * ncols))
    field_agg: dict[str, dict[str, dict[int, list[int]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(lambda: [0] * ncols))
    )
    sub_agg: dict[str, dict[str, dict[int, list[int]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(lambda: [0] * ncols))
    )

    for row in rows:
        cat, pkg, year = row[0], row[1], row[2]
        counts = row[3:]
        yo = year - base_year
        if not (0 <= yo < num_years):
            continue

        entry = all_agg[pkg][yo]
        for k in range(ncols):
            entry[k] += counts[k]

        field = cat.split(".", 1)[0]
        f_entry = field_agg[field][pkg][yo]
        for k in range(ncols):
            f_entry[k] += counts[k]

        if "." in cat:
            s_entry = sub_agg[cat][pkg][yo]
            for k in range(ncols):
                s_entry[k] += counts[k]

    def serialize_agg(pkg_map: dict[str, dict[int, list[int]]]) -> str:
        items = []
        for pkg, year_map in pkg_map.items():
            flat: list[int] = []
            total = 0
            for yo in sorted(year_map):
                vals = year_map[yo]
                flat.append(yo)
                flat.extend(vals)
                total += vals[0]
            items.append((total, pkg, flat))
        items.sort(key=lambda t: (-t[0], t[1]))
        payload = [[pkg, flat] for _, pkg, flat in items]
        return json.dumps(payload, separators=(",", ":"))

    (out_dir / "all.json").write_text(serialize_agg(all_agg), encoding="utf-8")

    expected_cat_files = set()
    for cat_info in categories_meta:
        cid = cat_info["id"]
        expected_cat_files.add(f"{cid}.json")
        if cat_info["kind"] == "field":
            payload_str = serialize_agg(field_agg.get(cid, {}))
        else:
            payload_str = serialize_agg(sub_agg.get(cid, {}))
        (cat_dir / f"{cid}.json").write_text(payload_str, encoding="utf-8")

    for existing in cat_dir.glob("*.json"):
        if existing.name not in expected_cat_files:
            existing.unlink()


def build_site_data(data_dir: Path, output_dir: Path, deps_path: Path | None = None) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)

    manifest_path = data_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}

    kinds_path = data_dir / "package_kinds.json"
    package_kinds = None
    if kinds_path.exists():
        kind_data = json.loads(kinds_path.read_text(encoding="utf-8"))
        kinds, packages = kind_data["kinds"], kind_data["packages"]
        for package, tags in packages.items():
            if not tags or len(set(tags)) != len(tags) or any(tag not in kinds for tag in tags):
                raise ValueError(f"Invalid kind tags for {package} in {kinds_path}")
        package_kinds = {"kinds": kinds, "packages": packages}

    resolved_deps_path = deps_path if deps_path is not None else (data_dir / "package_deps.json")
    deps = load_deps(resolved_deps_path) if resolved_deps_path.exists() else None

    with duckdb.connect() as db:
        db.read_parquet(str(data_dir / "papers.parquet")).create_view("papers")
        db.read_parquet(str(data_dir / "paper_packages.parquet")).create_view("paper_packages")

        earliest_eligible, latest_date = db.execute("""
            SELECT
                (SELECT year(min(first_submission_date)) FROM papers WHERE analysis_status = 'eligible'),
                (SELECT max(first_submission_date) FROM papers)
        """).fetchone()

        if earliest_eligible is None or latest_date is None:
            raise ValueError("No eligible papers found in papers.parquet")

        latest_year = latest_date.year
        is_partial_latest = (latest_date.month, latest_date.day) != (12, 31)
        default_end_year = latest_year - int(is_partial_latest)
        default_start_year = max(earliest_eligible, default_end_year - 2)
        years = list(range(earliest_eligible, latest_year + 1))
        num_years = len(years)
        base_year = earliest_eligible

        elig_rows = db.execute("""
            SELECT primary_category, year(first_submission_date) AS year, count(*) AS n
            FROM papers
            WHERE analysis_status = 'eligible'
            GROUP BY 1, 2
        """).fetchall()

        eligible_all = [0] * num_years
        eligible_by_primary: dict[str, list[int]] = defaultdict(lambda: [0] * num_years)
        eligible_by_field: dict[str, list[int]] = defaultdict(lambda: [0] * num_years)

        for cat, year, n in elig_rows:
            yo = year - base_year
            if 0 <= yo < num_years:
                eligible_all[yo] += n
                eligible_by_primary[cat][yo] += n
                field = cat.split(".", 1)[0]
                eligible_by_field[field][yo] += n

        categories_meta = []
        for field, counts in sorted(
            eligible_by_field.items(),
            key=lambda kv: (-sum(kv[1]), kv[0]),
        ):
            categories_meta.append({
                "id": field,
                "kind": "field",
                "total_eligible": sum(counts),
                "eligible": counts,
            })

        for cat, counts in sorted(eligible_by_primary.items()):
            if "." not in cat:
                continue
            categories_meta.append({
                "id": cat,
                "kind": "sub",
                "field": cat.split(".", 1)[0],
                "total_eligible": sum(counts),
                "eligible": counts,
            })

        # Direct declarations: (primary_category, package, year, papers, bundled_papers)
        direct_rows = db.execute("""
            SELECT
                p.primary_category,
                pp.package,
                year(p.first_submission_date) AS year,
                count(*) AS papers,
                count(*) FILTER (WHERE pp.bundled_sty) AS bundled_papers
            FROM paper_packages pp
            JOIN papers p USING (paper_id)
            WHERE p.analysis_status = 'eligible'
            GROUP BY 1, 2, 3
        """).fetchall()

        rec_rows = None
        deps_meta = None
        if deps is not None:
            pkg_edges, cls_edges = closure_edge_rows(deps)
            db.execute("CREATE TEMP TABLE pkg_deps (src_pkg VARCHAR, dep_pkg VARCHAR)")
            if pkg_edges:
                db.executemany("INSERT INTO pkg_deps VALUES (?, ?)", pkg_edges)
            db.execute("CREATE TEMP TABLE cls_deps (document_class VARCHAR, dep_pkg VARCHAR)")
            if cls_edges:
                db.executemany("INSERT INTO cls_deps VALUES (?, ?)", cls_edges)

            # Compute per-paper transitive closure one year at a time to keep memory bounded
            rec_rows = []
            for y in years:
                year_rows = db.execute("""
                    WITH elig AS (
                        SELECT paper_id, primary_category, document_class
                        FROM papers
                        WHERE analysis_status = 'eligible'
                          AND year(first_submission_date) = ?
                    ),
                    direct AS (
                        SELECT pp.paper_id, pp.package, pp.bundled_sty, e.primary_category
                        FROM paper_packages pp
                        JOIN elig e USING (paper_id)
                    ),
                    expanded AS (
                        SELECT paper_id, primary_category, package, bundled_sty, (NOT bundled_sty) AS in_excl
                        FROM direct
                        UNION ALL
                        SELECT d.paper_id, d.primary_category, pd.dep_pkg AS package,
                               FALSE AS bundled_sty, (NOT d.bundled_sty) AS in_excl
                        FROM direct d
                        JOIN pkg_deps pd ON d.package = pd.src_pkg
                        UNION ALL
                        SELECT e.paper_id, e.primary_category, cd.dep_pkg AS package,
                               FALSE AS bundled_sty, TRUE AS in_excl
                        FROM elig e
                        JOIN cls_deps cd ON e.document_class = cd.document_class
                    ),
                    per_paper AS (
                        SELECT paper_id, primary_category, package,
                               bool_or(bundled_sty) AS bundled_sty,
                               bool_or(in_excl) AS in_excl
                        FROM expanded
                        GROUP BY paper_id, primary_category, package
                    )
                    SELECT
                        primary_category,
                        package,
                        ? AS year,
                        count(*) AS papers,
                        count(*) FILTER (WHERE bundled_sty) AS bundled_papers,
                        count(*) FILTER (WHERE in_excl) AS papers_excl
                    FROM per_paper
                    GROUP BY 1, 2
                """, [y, y]).fetchall()
                rec_rows.extend(year_rows)

            deps_meta = {
                "texlive_release": deps.get("texlive_release", ""),
                "texlive_revision": deps.get("texlive_revision", ""),
                "packages_with_deps": len(deps.get("packages", {})),
                "classes_with_deps": len(deps.get("classes", {})),
            }

    meta = {
        "base_year": base_year,
        "years": years,
        "default_start_year": default_start_year,
        "default_end_year": default_end_year,
        "latest_submission_date": latest_date.isoformat(),
        "partial_year": latest_year if is_partial_latest else None,
        "manifest": manifest,
        "deps": deps_meta,
        "package_years": deps.get("package_years", {}) if deps else {},
        "package_kinds": package_kinds,
        "eligible_all": eligible_all,
        "categories": categories_meta,
    }
    (output_dir / "meta.json").write_text(
        json.dumps(meta, separators=(",", ":")),
        encoding="utf-8",
    )

    _write_agg_tree(direct_rows, base_year, num_years, categories_meta, output_dir, stride=3)
    if rec_rows is not None:
        _write_agg_tree(rec_rows, base_year, num_years, categories_meta, output_dir / "rec", stride=4)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data",
        type=Path,
        default=Path("data"),
        help="Directory holding the Parquet tables, manifest, and optional package dependency and kind data",
    )
    parser.add_argument(
        "--deps",
        type=Path,
        help="Optional path to package_deps.json (defaults to DATA/package_deps.json)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("site/data"),
        help="Output directory for generated JSON files",
    )
    args = parser.parse_args()
    build_site_data(args.data, args.output, deps_path=args.deps)


if __name__ == "__main__":
    main()

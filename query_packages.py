"""Print package rankings or yearly declaration rates from the Parquet tables."""

import argparse
import csv
from pathlib import Path
import sys

import duckdb

from package_deps import closure_edge_rows, load_deps


RANKING = """
    WITH totals AS (
        SELECT package, count(*) AS papers, count(*) FILTER (WHERE bundled_sty) AS bundled_papers
        FROM declarations
        GROUP BY package
    ), coverage AS (SELECT count(*) AS eligible_papers FROM eligible)
    SELECT package, papers, bundled_papers, eligible_papers,
           round(100.0 * papers / nullif(eligible_papers, 0), 4) AS percent
    FROM totals CROSS JOIN coverage
    ORDER BY papers DESC, package
    LIMIT ?
"""

TREND = """
    WITH selected AS (SELECT unnest(?) AS package),
    years AS (SELECT year, count(*) AS eligible_papers FROM eligible GROUP BY year),
    totals AS (
        SELECT package, year, count(*) AS papers,
               count(*) FILTER (WHERE bundled_sty) AS bundled_papers
        FROM declarations
        GROUP BY package, year
    )
    SELECT selected.package, years.year, coalesce(totals.papers, 0) AS papers,
           coalesce(totals.bundled_papers, 0) AS bundled_papers, years.eligible_papers,
           round(100.0 * coalesce(totals.papers, 0) / years.eligible_papers, 4) AS percent
    FROM selected CROSS JOIN years LEFT JOIN totals USING (package, year)
    ORDER BY package, year
"""


def query(args, output):
    recursive = getattr(args, "recursive", False)
    with duckdb.connect() as db:
        db.read_parquet(str(args.data / "papers.parquet")).create_view("papers")
        db.read_parquet(str(args.data / "paper_packages.parquet")).create_view("paper_packages")
        earliest, latest = db.execute("""
            SELECT year(min(first_submission_date)), max(first_submission_date)
            FROM papers
        """).fetchone()
        if args.all_years or args.by_year or args.start_year is not None or args.end_year is not None:
            start_year = args.start_year if args.start_year is not None else earliest
            end_year = args.end_year if args.end_year is not None else latest.year
        else:
            end_year = latest.year - int((latest.month, latest.day) != (12, 31))
            start_year = end_year - 2
        if start_year > end_year:
            raise ValueError("The start year must be at or before the end year")
        if recursive:
            db.execute("""
                CREATE TEMP TABLE eligible AS
                SELECT paper_id, year(first_submission_date) AS year, document_class
                FROM papers
                WHERE analysis_status = 'eligible'
                  AND year(first_submission_date) BETWEEN ? AND ?
                  AND (? IS NULL OR primary_category = ? OR starts_with(primary_category, ? || '.'))
            """, [start_year, end_year, args.category, args.category, args.category])
            deps_path = getattr(args, "deps", None) or (args.data / "package_deps.json")
            pkg_edges, cls_edges = closure_edge_rows(load_deps(deps_path))
            db.execute("CREATE TEMP TABLE pkg_deps (src_pkg VARCHAR, dep_pkg VARCHAR)")
            if pkg_edges:
                db.executemany("INSERT INTO pkg_deps VALUES (?, ?)", pkg_edges)
            db.execute("CREATE TEMP TABLE cls_deps (document_class VARCHAR, dep_pkg VARCHAR)")
            if cls_edges:
                db.executemany("INSERT INTO cls_deps VALUES (?, ?)", cls_edges)
            db.execute("""
                CREATE TEMP TABLE declarations AS
                WITH direct AS (
                    SELECT pp.paper_id, pp.package, e.year, pp.bundled_sty
                    FROM paper_packages pp JOIN eligible e USING (paper_id)
                    WHERE (? OR NOT pp.bundled_sty)
                ),
                expanded AS (
                    SELECT paper_id, package, year, bundled_sty FROM direct
                    UNION ALL
                    SELECT d.paper_id, p.dep_pkg AS package, d.year, FALSE AS bundled_sty
                    FROM direct d JOIN pkg_deps p ON d.package = p.src_pkg
                    UNION ALL
                    SELECT e.paper_id, c.dep_pkg AS package, e.year, FALSE AS bundled_sty
                    FROM eligible e JOIN cls_deps c ON e.document_class = c.document_class
                )
                SELECT package, year, bool_or(bundled_sty) AS bundled_sty
                FROM expanded
                WHERE (? OR package IN (SELECT unnest(?)))
                GROUP BY paper_id, package, year
            """, [not args.exclude_bundled, not args.package, args.package])
        else:
            db.execute("""
                CREATE TEMP TABLE eligible AS
                SELECT paper_id, year(first_submission_date) AS year
                FROM papers
                WHERE analysis_status = 'eligible'
                  AND year(first_submission_date) BETWEEN ? AND ?
                  AND (? IS NULL OR primary_category = ? OR starts_with(primary_category, ? || '.'))
            """, [start_year, end_year, args.category, args.category, args.category])
            db.execute("""
                CREATE TEMP TABLE declarations AS
                SELECT package, year, bundled_sty
                FROM paper_packages JOIN eligible USING (paper_id)
                WHERE (? OR package IN (SELECT unnest(?))) AND (? OR NOT bundled_sty)
            """, [not args.package, args.package, not args.exclude_bundled])
        result = db.execute(TREND, [list(dict.fromkeys(args.package))]) if args.by_year else (
            db.execute(RANKING, [args.limit])
        )
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow(column[0] for column in result.description)
        while rows := result.fetchmany(2048):
            writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"), help="Directory holding the Parquet tables")
    parser.add_argument("--deps", type=Path, help="Path to package_deps.json (defaults to DATA/package_deps.json)")
    parser.add_argument("--category", help="Primary category, such as cs or cs.CV")
    parser.add_argument("--start-year", type=int)
    parser.add_argument("--end-year", type=int)
    parser.add_argument("--all-years", action="store_true", help="Include every submission year")
    parser.add_argument("--by-year", action="store_true", help="Show the yearly rates for selected packages")
    parser.add_argument("--package", action="append", default=[], help="Select a package, repeat for more")
    parser.add_argument("--exclude-bundled", action="store_true", help="Count declarations without a bundled style file")
    parser.add_argument("--recursive", action="store_true", help="Include transitive TeX Live package and document-class dependencies")
    parser.add_argument("--limit", type=int, default=100, help="Maximum number of ranked packages")
    args = parser.parse_args()
    if args.by_year and not args.package:
        parser.error("--by-year requires at least one --package")
    if args.all_years and (args.start_year is not None or args.end_year is not None):
        parser.error("--all-years cannot be combined with an explicit year")
    if args.limit < 1:
        parser.error("--limit must be at least one")
    try:
        query(args, sys.stdout)
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()

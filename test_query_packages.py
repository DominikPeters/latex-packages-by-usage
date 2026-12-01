from datetime import date
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import pyarrow as pa
import pyarrow.parquet as pq

from query_packages import query


class PackageQueriesTest(unittest.TestCase):
    def test_recent_ranking_and_category_trend(self):
        with TemporaryDirectory() as temporary:
            data = Path(temporary)
            pq.write_table(pa.table({
                "paper_id": ["a", "b", "c", "d", "e", "f"],
                "first_submission_date": [
                    date(year, 1, 1) for year in [2022, 2023, 2024, 2025, 2026, 2024]
                ],
                "primary_category": ["math.OC", "cs.CV", "cs.LG", "math.OC", "cs.CV", "cs.CV"],
                "analysis_status": ["eligible"] * 5 + ["no_latex_source"],
            }), data / "papers.parquet")
            pq.write_table(pa.table({
                "paper_id": ["a", "b", "c", "e"],
                "package": ["tikz", "amsmath", "tikz", "amsmath"],
                "bundled_sty": [False, False, True, False],
            }), data / "paper_packages.parquet")
            args = SimpleNamespace(
                data=data, all_years=False, start_year=None, end_year=None, by_year=False,
                limit=100, package=[], category=None, exclude_bundled=False,
            )
            result = io.StringIO()
            query(args, result)
            self.assertEqual(result.getvalue().splitlines()[1:], [
                "amsmath,1,0,3,33.3333",
                "tikz,1,1,3,33.3333",
            ])

            args.by_year = args.exclude_bundled = True
            args.package = ["tikz", "amsmath"]
            args.category = "cs"
            result = io.StringIO()
            query(args, result)
            self.assertEqual(result.getvalue().splitlines()[1:], [
                "amsmath,2023,1,0,1,100.0",
                "amsmath,2024,0,0,1,0.0",
                "amsmath,2026,1,0,1,100.0",
                "tikz,2023,0,0,1,0.0",
                "tikz,2024,0,0,1,0.0",
                "tikz,2026,0,0,1,0.0",
            ])

    def test_recursive_ranking_and_deduplication(self):
        import json

        with TemporaryDirectory() as temporary:
            data = Path(temporary)
            pq.write_table(pa.table({
                "paper_id": ["p1", "p2"],
                "first_submission_date": [date(2024, 1, 1), date(2024, 2, 1)],
                "primary_category": ["math.CO", "cs.CV"],
                "document_class": ["amsart", "article"],
                "analysis_status": ["eligible", "eligible"],
            }), data / "papers.parquet")
            pq.write_table(pa.table({
                "paper_id": ["p1", "p2", "p2"],
                "package": ["mathtools", "mathtools", "amsmath"],
                "bundled_sty": [False, False, False],
            }), data / "paper_packages.parquet")
            (data / "package_deps.json").write_text(json.dumps({
                "texlive_release": "2026",
                "packages": {
                    "mathtools": ["amsmath", "calc"],
                    "amsmath": ["amstext"],
                },
                "classes": {
                    "amsart": {"packages": ["amsmath", "amsfonts"], "classes": []},
                },
            }), encoding="utf-8")

            args = SimpleNamespace(
                data=data, all_years=True, start_year=None, end_year=None, by_year=False,
                limit=100, package=[], category=None, exclude_bundled=False, recursive=True,
            )
            result = io.StringIO()
            query(args, result)
            # p1 has mathtools -> amsmath -> amstext, calc + amsart -> amsmath, amsfonts (deduplicated)
            # p2 has mathtools + amsmath -> amstext, calc (deduplicated)
            self.assertEqual(result.getvalue().splitlines()[1:], [
                "amsmath,2,0,2,100.0",
                "amstext,2,0,2,100.0",
                "calc,2,0,2,100.0",
                "mathtools,2,0,2,100.0",
                "amsfonts,1,0,2,50.0",
            ])


if __name__ == "__main__":
    unittest.main()

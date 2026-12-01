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


if __name__ == "__main__":
    unittest.main()

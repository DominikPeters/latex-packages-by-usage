from datetime import date
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import pyarrow as pa
import pyarrow.parquet as pq

from build_site_data import build_site_data
from query_packages import query


class BuildSiteDataTest(unittest.TestCase):
    def test_matches_query_packages_counts(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            data = root / "data"
            out = root / "site_data"
            data.mkdir()

            pq.write_table(pa.table({
                "paper_id": ["p1", "p2", "p3", "p4", "p5", "p6"],
                "first_submission_date": [
                    date(2022, 5, 1),
                    date(2023, 2, 1),
                    date(2024, 6, 1),
                    date(2025, 3, 1),
                    date(2026, 4, 1),
                    date(2024, 7, 1),
                ],
                "primary_category": [
                    "astro-ph",
                    "astro-ph.GA",
                    "cs.CV",
                    "cs.LG",
                    "cs.CV",
                    "cs.CV",
                ],
                "analysis_status": ["eligible"] * 5 + ["no_latex_source"],
            }), data / "papers.parquet")

            pq.write_table(pa.table({
                "paper_id": ["p1", "p2", "p3", "p3", "p4", "p5", "p6"],
                "package": ["graphicx", "graphicx", "graphicx", "tikz", "tikz", "amsmath", "amsmath"],
                "bundled_sty": [False, True, False, True, False, False, False],
            }), data / "paper_packages.parquet")

            (data / "manifest.json").write_text(json.dumps({"papers": 6}), encoding="utf-8")
            package_kinds = {
                "kinds": {"graphics": "Graphics", "math": "Mathematics"},
                "packages": {"graphicx": ["graphics"], "tikz": ["graphics", "math"]},
            }
            (data / "package_kinds.json").write_text(
                json.dumps({**package_kinds, "unsure": {"amsmath": "Fixture"}}), encoding="utf-8"
            )

            build_site_data(data, out)

            meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["base_year"], 2022)
            self.assertEqual(meta["years"], [2022, 2023, 2024, 2025, 2026])
            self.assertEqual(meta["default_start_year"], 2023)
            self.assertEqual(meta["default_end_year"], 2025)
            self.assertEqual(meta["partial_year"], 2026)
            self.assertEqual(meta["package_kinds"], package_kinds)

            cats_by_id = {c["id"]: c for c in meta["categories"]}
            # astro-ph field aggregates both bare 'astro-ph' (2022) and 'astro-ph.GA' (2023)
            self.assertEqual(cats_by_id["astro-ph"]["eligible"], [1, 1, 0, 0, 0])
            self.assertEqual(cats_by_id["astro-ph.GA"]["eligible"], [0, 1, 0, 0, 0])
            self.assertEqual(cats_by_id["cs"]["eligible"], [0, 0, 1, 1, 1])

            # Compare astro-ph broad field JSON against query_packages.py
            astro_data = dict(json.loads((out / "cat/astro-ph.json").read_text(encoding="utf-8")))
            # graphicx in 2022 (offset 0): 1 paper, 0 bundled; in 2023 (offset 1): 1 paper, 1 bundled
            self.assertEqual(astro_data["graphicx"], [0, 1, 0, 1, 1, 1])

            # Compare cs ranking (2023-2025, exclude_bundled=True) with query_packages.py
            args = SimpleNamespace(
                data=data, all_years=False, start_year=2023, end_year=2025, by_year=False,
                limit=100, package=[], category="cs", exclude_bundled=True,
            )
            buf = io.StringIO()
            query(args, buf)
            cli_rows = buf.getvalue().splitlines()[1:]

            cs_data = json.loads((out / "cat/cs.json").read_text(encoding="utf-8"))
            elig_cs = sum(cats_by_id["cs"]["eligible"][1:4])  # 2023..2025
            computed = []
            for pkg, flat in cs_data:
                papers = 0
                for i in range(0, len(flat), 3):
                    yo, c, b = flat[i], flat[i + 1], flat[i + 2]
                    if 1 <= yo <= 3:
                        papers += c - b
                if papers > 0:
                    pct = round(100.0 * papers / elig_cs, 4)
                    computed.append((papers, pkg, f"{pkg},{papers},0,{elig_cs},{pct}"))
            computed.sort(key=lambda t: (-t[0], t[1]))
            self.assertEqual([t[2] for t in computed], cli_rows)


if __name__ == "__main__":
    unittest.main()

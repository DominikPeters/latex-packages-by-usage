"""Extract direct package declarations and summarize an arXiv TeX sample."""

import argparse
from collections import Counter
import csv
import json
from pathlib import Path

from tex_packages import extract


def write_csv(path, columns, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(columns)
        writer.writerows(rows)


def validate(sample_path, metadata_path, output_dir):
    import pyarrow.parquet as pq

    papers = {}
    for batch in pq.ParquetFile(sample_path).iter_batches(
        batch_size=64, columns=["paper_id", "text", "resolution", "main_file", "n_tex_files"]
    ):
        for row in batch.to_pylist():
            paper_id = row["paper_id"]
            if paper_id in papers:
                raise ValueError(f"Duplicate sample paper ID {paper_id}")
            papers[paper_id] = (
                row["resolution"], row["main_file"], row["n_tex_files"],
                extract(row["text"], row["resolution"]),
            )

    metadata = {}
    for batch in pq.ParquetFile(metadata_path).iter_batches(
        columns=["paper_id", "first_version_date", "primary_category"]
    ):
        ids, dates, categories = (column.to_pylist() for column in batch.columns)
        for paper_id, date, category in zip(ids, dates, categories, strict=True):
            if paper_id in papers:
                if paper_id in metadata or not date:
                    raise ValueError(f"Duplicate metadata or missing date for {paper_id}")
                metadata[paper_id] = (int(str(date)[:4]), category)
    missing = papers.keys() - metadata.keys()
    if missing:
        raise ValueError(f"Metadata missing for {len(missing)} sample papers")

    output_dir.mkdir(parents=True, exist_ok=True)
    statuses = Counter()
    sample_years = Counter()
    eligible_years = Counter()
    package_counts = Counter()
    package_year_counts = Counter()
    paper_rows = []
    package_rows = []
    for paper_id, (resolution, main_file, file_count, result) in sorted(papers.items()):
        year, category = metadata[paper_id]
        sample_years[year] += 1
        statuses[result.status] += 1
        if result.status == "eligible":
            eligible_years[year] += 1
        paper_rows.append((
            paper_id, year, category, resolution, main_file, file_count, result.status,
            result.document_class, len(result.packages), result.nested_declarations,
            result.unresolved_names, result.preamble_input_count,
        ))
        for package in sorted(result.packages):
            package_rows.append((paper_id, package))
            package_counts[package] += 1
            package_year_counts[package, year] += 1

    eligible_total = statuses["eligible"]
    ranking = sorted(package_counts, key=lambda package: (-package_counts[package], package))
    write_csv(output_dir / "papers.csv", (
        "paper_id", "first_submission_year", "primary_category", "resolution",
        "main_file", "n_tex_files", "status", "document_class", "package_count",
        "nested_declarations", "unresolved_names", "preamble_input_count",
    ), paper_rows)
    write_csv(output_dir / "paper_packages.csv", ("paper_id", "package"), package_rows)
    write_csv(output_dir / "ranking.csv", ("package", "papers", "eligible_papers", "percent"), (
        (package, package_counts[package], eligible_total,
         round(100 * package_counts[package] / eligible_total, 4))
        for package in ranking
    ))
    write_csv(output_dir / "yearly_coverage.csv", (
        "first_submission_year", "sample_papers", "eligible_papers",
    ), ((year, sample_years[year], eligible_years[year]) for year in sorted(sample_years)))
    write_csv(output_dir / "yearly_packages.csv", (
        "package", "first_submission_year", "papers", "eligible_papers", "percent",
    ), (
        (package, year, count, eligible_years[year],
         round(100 * count / eligible_years[year], 4) if eligible_years[year] else "")
        for package in ranking
        for year in sorted(sample_years)
        for count in (package_year_counts[package, year],)
    ))
    summary = {
        "sample_papers": len(papers),
        "statuses": dict(sorted(statuses.items())),
        "eligible_papers_without_declarations": sum(
            result.status == "eligible" and not result.packages
            for _, _, _, result in papers.values()
        ),
        "eligible_papers_with_nested_declarations": sum(
            result.status == "eligible" and result.nested_declarations > 0
            for _, _, _, result in papers.values()
        ),
        "eligible_papers_with_unresolved_names": sum(
            result.status == "eligible" and result.unresolved_names > 0
            for _, _, _, result in papers.values()
        ),
        "eligible_papers_with_preamble_inputs": sum(
            result.status == "eligible" and result.preamble_input_count > 0
            for _, _, _, result in papers.values()
        ),
        "distinct_packages": len(package_counts),
        "paper_package_pairs": len(package_rows),
        "top_packages": {package: package_counts[package] for package in ranking[:10]},
    }
    (output_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", required=True, type=Path, help="Local sample Parquet file")
    parser.add_argument("--metadata", required=True, type=Path, help="Local metadata Parquet file")
    parser.add_argument("--output", required=True, type=Path, help="Directory for CSV and JSON results")
    args = parser.parse_args()
    print(json.dumps(validate(args.sample, args.metadata, args.output), indent=2))


if __name__ == "__main__":
    main()

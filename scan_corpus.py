"""Build package-usage tables from a pinned arXiv Complete Corpus snapshot."""

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from itertools import groupby
import json
from pathlib import Path
import posixpath
import subprocess
from time import monotonic

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from tex_packages import extract_submission


REVISION = "cee894837962fede5612cccf2a4c7cacf49b4c3a"
HUB = "https://huggingface.co/datasets/secemp9/arxiv-complete/resolve/" + REVISION
SHARD_COUNT = 80
SNAPSHOT_PAPERS = 3_148_796
SNAPSHOT_SOURCE_PAPERS = 2_860_286
SCAN_VERSION = 1
SUPPORT_FILES = {"tex", "ltx", "sty", "cls", "def", "cfg", "clo", "tikz"}
SCAN_SCHEMA = pa.schema([
    ("paper_id", pa.string()),
    ("analysis_status", pa.string()),
    ("document_class", pa.string()),
    ("unresolved_inputs", pa.uint32()),
    ("packages", pa.list_(pa.string())),
    ("bundled", pa.list_(pa.string())),
], metadata={"snapshot": REVISION, "scan_version": str(SCAN_VERSION)})


def download(relative_url, path):
    if path.exists():
        return
    temporary = path.with_suffix(".download")
    subprocess.run([
        "curl", "--fail", "--silent", "--show-error", "--location",
        "--retry", "4", "--retry-all-errors", "--connect-timeout", "20",
        "--max-time", "600", "--output", str(temporary),
        f"{HUB}/{relative_url}?download=true",
    ], check=True)
    temporary.replace(path)


def file_rows(source):
    parquet = pq.ParquetFile(source)
    for batch in parquet.iter_batches(
        batch_size=64, columns=["paper_id", "path", "ext", "content"], use_threads=False,
    ):
        ids, paths, extensions = (column.to_pylist() for column in batch.columns[:3])
        content = batch.column(3)
        for index, (paper_id, path, extension) in enumerate(zip(ids, paths, extensions, strict=True)):
            data = content[index].as_py() if extension.lower() in SUPPORT_FILES else None
            yield paper_id, path, data


def scan_source(source, destination):
    pending = []
    previous_id = ""
    count = 0
    temporary = destination.with_suffix(".writing")
    with pq.ParquetWriter(temporary, SCAN_SCHEMA, compression="zstd") as writer:
        for paper_id, rows in groupby(file_rows(source), key=lambda row: row[0]):
            if paper_id <= previous_id:
                raise ValueError(f"{source}: source is out of order at {paper_id}")
            previous_id = paper_id
            files = {path: data for _, path, data in rows if data is not None}
            result = extract_submission(files)
            styles = {path.removesuffix(".sty") for path in files if path.endswith(".sty")}
            style_names = {posixpath.basename(path) for path in styles}
            pending.append({
                "paper_id": paper_id,
                "analysis_status": result.status,
                "document_class": result.document_class or None,
                "unresolved_inputs": result.unresolved_inputs,
                "packages": sorted(result.packages),
                "bundled": sorted(
                    package for package in result.packages
                    if package in (styles if "/" in package else style_names)
                ),
            })
            count += 1
            if len(pending) >= 4096:
                writer.write_table(pa.Table.from_pylist(pending, schema=SCAN_SCHEMA))
                pending.clear()
        if pending:
            writer.write_table(pa.Table.from_pylist(pending, schema=SCAN_SCHEMA))
    temporary.replace(destination)
    return count


def scan_shard(number, work_dir, keep_inputs):
    shard = f"{number:05}"
    source = work_dir / "cache" / f"{shard}.parquet"
    destination = work_dir / "parts" / f"{shard}.parquet"
    if destination.exists() and pq.ParquetFile(destination).schema_arrow.metadata == SCAN_SCHEMA.metadata:
        return f"Shard {shard} already complete"
    start = monotonic()
    download(f"latex/train-{shard}-of-{SHARD_COUNT:05}.parquet", source)
    fetched = monotonic()
    size = source.stat().st_size
    count = scan_source(source, destination)
    pa.default_memory_pool().release_unused()
    if not keep_inputs:
        source.unlink()
    return (
        f"Shard {shard} · {count:,} papers · {size / 1e9:.2f} GB · "
        f"{fetched - start:.1f}s download · {monotonic() - fetched:.1f}s scan"
    )


def sql_string(path):
    return "'" + str(path).replace("'", "''") + "'"


def export_tables(work_dir, metadata, output_dir):
    parts = work_dir / "parts"
    inputs = [parts / f"{shard:05}.parquet" for shard in range(SHARD_COUNT)]
    for path in inputs:
        if not path.exists() or pq.ParquetFile(path).schema_arrow.metadata != SCAN_SCHEMA.metadata:
            raise ValueError(f"Missing current checkpoint {path}")
    output_dir.mkdir(parents=True, exist_ok=True)
    with duckdb.connect() as db:
        db.execute("SET threads = 4")
        db.execute("SET memory_limit = '5GB'")
        db.execute(f"SET temp_directory = {sql_string(work_dir / 'duckdb-temp')}")
        source_list = ", ".join(map(sql_string, inputs))
        db.execute(f"CREATE VIEW scans AS SELECT * FROM read_parquet([{source_list}])")
        db.execute(f"CREATE VIEW metadata AS SELECT * FROM read_parquet({sql_string(metadata)})")
        scan_rows, scan_ids = db.execute("SELECT count(*), count(DISTINCT paper_id) FROM scans").fetchone()
        meta_rows, meta_ids = db.execute("SELECT count(*), count(DISTINCT paper_id) FROM metadata").fetchone()
        if scan_rows != scan_ids or scan_ids != SNAPSHOT_SOURCE_PAPERS:
            raise ValueError(f"Expected {SNAPSHOT_SOURCE_PAPERS:,} unique source papers, got {scan_rows:,} / {scan_ids:,}")
        if meta_rows != meta_ids or meta_ids != SNAPSHOT_PAPERS:
            raise ValueError(f"Expected {SNAPSHOT_PAPERS:,} unique metadata papers, got {meta_rows:,} / {meta_ids:,}")
        unmatched = db.execute("SELECT count(*) FROM scans ANTI JOIN metadata USING (paper_id)").fetchone()[0]
        if unmatched:
            raise ValueError(f"Metadata missing for {unmatched:,} source papers")
        db.execute("""
            CREATE VIEW papers AS
            SELECT paper_id, CAST(first_version_date AS DATE) AS first_submission_date,
                   primary_category, document_class,
                   coalesce(analysis_status, 'no_latex_source') AS analysis_status,
                   coalesce(unresolved_inputs, 0) AS unresolved_inputs
            FROM metadata LEFT JOIN scans USING (paper_id)
        """)
        db.execute("""
            CREATE VIEW paper_packages AS
            SELECT paper_id, package, list_contains(bundled, package) AS bundled_sty
            FROM scans, unnest(packages) AS declarations(package)
        """)
        for table, order in (("papers", "paper_id"), ("paper_packages", "paper_id, package")):
            target = output_dir / f"{table}.parquet"
            temporary = target.with_suffix(".writing")
            db.execute(
                f"COPY (SELECT * FROM {table} ORDER BY {order}) TO {sql_string(temporary)} "
                "(FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE 122880)"
            )
            temporary.replace(target)
        package_pairs, packages = db.execute(
            "SELECT count(*), count(DISTINCT package) FROM paper_packages"
        ).fetchone()
        summary = {
            "dataset": "secemp9/arxiv-complete",
            "dataset_revision": REVISION,
            "scan_version": SCAN_VERSION,
            "papers": meta_rows,
            "paper_package_pairs": package_pairs,
            "distinct_packages": packages,
            "analysis_status_counts": dict(db.execute(
                "SELECT analysis_status, count(*) FROM papers GROUP BY analysis_status ORDER BY 1"
            ).fetchall()),
            "eligible_papers_with_unresolved_inputs": db.execute(
                "SELECT count(*) FROM papers WHERE analysis_status = 'eligible' AND unresolved_inputs > 0"
            ).fetchone()[0],
        }
    (output_dir / "manifest.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path, required=True, help="Cache and resumable shard checkpoints")
    parser.add_argument("--metadata", type=Path, help="Local copy of the pinned metadata Parquet")
    parser.add_argument("--output", type=Path, default=Path("data"), help="Final Parquet directory")
    parser.add_argument("--workers", type=int, default=4, help="Parallel shard downloads and scans")
    parser.add_argument("--shards", type=int, nargs="+", help="Scan selected shards without exporting")
    parser.add_argument("--keep-inputs", action="store_true", help="Keep downloaded source shards")
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("--workers must be at least one")
    shards = sorted(set(args.shards if args.shards is not None else range(SHARD_COUNT)))
    if any(shard not in range(SHARD_COUNT) for shard in shards):
        parser.error(f"shards must be between 0 and {SHARD_COUNT - 1}")
    for name in ("cache", "parts"):
        (args.work_dir / name).mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        jobs = [pool.submit(scan_shard, shard, args.work_dir, args.keep_inputs) for shard in shards]
        for job in as_completed(jobs):
            print(job.result(), flush=True)
    if args.shards is None:
        metadata = args.metadata or args.work_dir / "cache" / "metadata.parquet"
        download("metadata/train-00000-of-00001.parquet", metadata)
        export_tables(args.work_dir, metadata, args.output)


if __name__ == "__main__":
    main()

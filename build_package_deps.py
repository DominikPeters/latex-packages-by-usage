"""Extract a static package and document-class dependency graph from TeX Live."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import http.client
import io
import json
import lzma
from pathlib import Path
import re
import tarfile
import threading
import urllib.parse
import urllib.request

import duckdb

from tex_packages import (
    LITERAL_PACKAGE,
    TOKEN,
    decode,
    read_argument,
    skip_false_branch,
)


DEFAULT_TLNET_URL = "https://mirror.ctan.org/systems/texlive/tlnet"
PKG_LOAD_COMMANDS = {r"\RequirePackage", r"\RequirePackageWithOptions", r"\usepackage"}
CLS_LOAD_COMMANDS = {r"\LoadClass", r"\LoadClassWithOptions"}
PROVIDES_COMMANDS = {r"\ProvidesPackage", r"\ProvidesExplPackage", r"\ProvidesFile", r"\ProvidesClass"}
TEX_SUBDIRS = ("/latex/", "/generic/", "/lualatex/", "/xelatex/")
DATE_RE = re.compile(r"\b(19[89]\d|20[0-3]\d)[/-](?:0?\d|1[0-2])[/-](?:0?\d|[12]\d|3[01])\b")
FILEDATE_RE = re.compile(
    r"\\(?:(?:e|g|x)?def|newcommand\*?)\s*\\(?:filedate|pkgdate|packagedate|[A-Za-z@]*date)\s*\{([^}]+)\}",
    re.IGNORECASE,
)
YEAR_OVERRIDES = {
    "pgfplots": 2026,
}
_THREAD_LOCAL = threading.local()


def extract_release_year(text: str) -> int | None:
    """Extract release year from \\ProvidesPackage / \\ProvidesExplPackage or \\filedate."""
    cursor = 0
    while token := TOKEN.search(text, cursor):
        command = token.group()
        cursor = token.end()
        if command == r"\iffalse":
            cursor = skip_false_branch(text, cursor)
        elif command in PROVIDES_COMMANDS:
            _, after_name = read_argument(text, cursor, "{")
            if command == r"\ProvidesExplPackage":
                date_arg, _ = read_argument(text, after_name, "{")
            else:
                date_arg, _ = read_argument(text, after_name, "[")
            if date_arg:
                m = DATE_RE.search(date_arg)
                if m:
                    return int(m.group(1))
    m = FILEDATE_RE.search(text[:4000])
    if m:
        dm = DATE_RE.search(m.group(1))
        if dm:
            return int(dm.group(1))
    return None


def scan_tex_source(text: str) -> tuple[set[str], set[str]]:
    """Scan a .sty or .cls file at top level for literal package and class loads."""
    packages: set[str] = set()
    classes: set[str] = set()
    depth = 0
    cursor = 0

    while token := TOKEN.search(text, cursor):
        command = token.group()
        cursor = token.end()
        if command == "{":
            depth += 1
        elif command == "}":
            depth = max(0, depth - 1)
        elif command == r"\iffalse":
            cursor = skip_false_branch(text, cursor)
        elif depth == 0 and command == r"\endinput":
            break
        elif depth == 0 and (command in PKG_LOAD_COMMANDS or command in CLS_LOAD_COMMANDS):
            if command.endswith("WithOptions"):
                argument, cursor = read_argument(text, cursor, "{")
            else:
                _, arg_start = read_argument(text, cursor, "[")
                argument, cursor = read_argument(text, arg_start, "{")
                # Skip optional trailing release-date [YYYY/MM/DD]
                _, cursor = read_argument(text, cursor, "[")
            if not argument:
                continue
            target_set = packages if command in PKG_LOAD_COMMANDS else classes
            for raw_name in argument.split(","):
                name = raw_name.strip()
                if LITERAL_PACKAGE.fullmatch(name):
                    suffix = ".sty" if command in PKG_LOAD_COMMANDS else ".cls"
                    target_set.add(name.removesuffix(suffix))

    return packages, classes


def resolve_mirror_base(tlnet_url: str) -> str:
    """Resolve mirror.ctan.org once to a concrete mirror base URL."""
    url = tlnet_url.rstrip("/") + "/tlpkg/texlive.tlpdb.xz"
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "latex-packages-by-usage/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        final_url = resp.geturl()
    suffix = "/tlpkg/texlive.tlpdb.xz"
    if final_url.endswith(suffix):
        return final_url[: -len(suffix)]
    return tlnet_url.rstrip("/")


def fetch_bytes(url: str, timeout: int = 60) -> bytes:
    parsed = urllib.parse.urlsplit(url)
    key = (parsed.scheme, parsed.netloc)
    path = parsed.path + (f"?{parsed.query}" if parsed.query else "")

    for attempt in range(2):
        conn = getattr(_THREAD_LOCAL, "conn", None)
        conn_key = getattr(_THREAD_LOCAL, "conn_key", None)
        if conn is None or conn_key != key:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
            cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
            conn = cls(parsed.netloc, timeout=timeout)
            _THREAD_LOCAL.conn = conn
            _THREAD_LOCAL.conn_key = key
        try:
            conn.request("GET", path, headers={"User-Agent": "latex-packages-by-usage/1.0", "Connection": "keep-alive"})
            resp = conn.getresponse()
            body = resp.read()
            if resp.status == 200:
                return body
            if resp.status in (301, 302, 303, 307, 308) and resp.getheader("Location"):
                return fetch_bytes(urllib.parse.urljoin(url, resp.getheader("Location")), timeout=timeout)
            raise RuntimeError(f"HTTP {resp.status} for {url}")
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
            _THREAD_LOCAL.conn = None
            if attempt == 1:
                raise
    raise RuntimeError(f"Failed to fetch {url}")


def parse_tlpdb(tlpdb_xz_bytes: bytes) -> tuple[str, str, dict[str, list[str]], dict[str, list[str]]]:
    """Return (release, revision, sty_to_tlpkgs, cls_to_tlpkgs) from texlive.tlpdb.xz."""
    text = lzma.decompress(tlpdb_xz_bytes).decode("utf-8", errors="replace")
    release = ""
    revision = ""
    sty_to_tl: dict[str, list[str]] = {}
    cls_to_tl: dict[str, list[str]] = {}

    for block in text.split("\n\n"):
        name = None
        in_run = False
        for line in block.splitlines():
            if line.startswith("name "):
                name = line[5:].strip()
            elif name == "00texlive.config" and line.startswith("depend release/"):
                release = line.split("/", 1)[1].strip()
            elif name == "00texlive.config" and line.startswith("depend revision/"):
                revision = line.split("/", 1)[1].strip()
            elif line.startswith("runfiles "):
                in_run = True
            elif in_run and line.startswith(" "):
                path = line.strip()
                if not any(sub in path for sub in TEX_SUBDIRS):
                    continue
                fn = path.rsplit("/", 1)[-1]
                if fn.endswith(".sty") and name:
                    sty_to_tl.setdefault(fn[:-4], []).append(name)
                elif fn.endswith(".cls") and name:
                    cls_to_tl.setdefault(fn[:-4], []).append(name)
            else:
                in_run = False

    return release, revision, sty_to_tl, cls_to_tl


def _path_priority(path: str) -> int:
    if "/latex/" in path:
        return 0
    if "/generic/" in path:
        return 1
    if "/lualatex/" in path:
        return 2
    return 3


def fetch_and_scan_tlpkg(
    mirror_base: str, tlpkg: str
) -> tuple[
    str,
    dict[str, tuple[int, set[str]]],
    dict[str, tuple[int, set[str], set[str]]],
    dict[str, tuple[int, int]],
    dict[str, tuple[int, str, int, str]],
]:
    """Download one TeX Live .tar.xz archive and scan its .sty and .cls files."""
    url = f"{mirror_base}/archive/{tlpkg}.tar.xz"
    raw = fetch_bytes(url, timeout=90)
    stys: dict[str, tuple[int, set[str]]] = {}
    clss: dict[str, tuple[int, set[str], set[str]]] = {}
    sty_years: dict[str, tuple[int, int]] = {}
    missing_year_stys: dict[str, int] = {}
    fallbacks: dict[str, tuple[int, str, int, str]] = {}
    archive_max_year: int | None = None
    archive_max_mtime_year: int | None = None
    aux_members: list[tarfile.TarInfo] = []

    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:xz") as tf:
        for member in tf.getmembers():
            if not member.isfile():
                continue
            path = member.name
            if not any(sub in path for sub in TEX_SUBDIRS):
                continue
            if member.mtime and member.mtime > 0:
                myear = datetime.fromtimestamp(member.mtime, tz=timezone.utc).year
                if 1985 <= myear <= 2035:
                    archive_max_mtime_year = max(archive_max_mtime_year or 0, myear)
            fn = path.rsplit("/", 1)[-1]
            if not (fn.endswith(".sty") or fn.endswith(".cls")):
                if fn.endswith((".tex", ".def")):
                    aux_members.append(member)
                continue
            extracted = tf.extractfile(member)
            if extracted is None:
                continue
            content = decode(extracted.read())
            prio = _path_priority(path)
            pkgs, cls_loads = scan_tex_source(content)
            year = extract_release_year(content)
            if year is not None:
                archive_max_year = max(archive_max_year or 0, year)
            if fn.endswith(".sty"):
                stem = fn[:-4]
                pkgs.discard(stem)
                prev = stys.get(stem)
                if prev is None or prio < prev[0]:
                    stys[stem] = (prio, pkgs)
                if year is not None:
                    prev_y = sty_years.get(stem)
                    if prev_y is None or prio < prev_y[0]:
                        sty_years[stem] = (prio, year)
                else:
                    prev_m = missing_year_stys.get(stem)
                    if prev_m is None or prio < prev_m:
                        missing_year_stys[stem] = prio
            else:
                stem = fn[:-4]
                cls_loads.discard(stem)
                prev = clss.get(stem)
                if prev is None or prio < prev[0]:
                    clss[stem] = (prio, pkgs, cls_loads)

        if missing_year_stys:
            for member in aux_members:
                extracted = tf.extractfile(member)
                if extracted is None:
                    continue
                year = extract_release_year(decode(extracted.read()))
                if year is not None:
                    archive_max_year = max(archive_max_year or 0, year)

    if archive_max_year is not None:
        fallback_year = archive_max_year
        fallback_kind = "archive_date"
    elif archive_max_mtime_year is not None:
        fallback_year = archive_max_mtime_year
        fallback_kind = "archive_mtime"
    else:
        fallback_year = None
        fallback_kind = ""

    if fallback_year is not None:
        for stem, prio in missing_year_stys.items():
            if stem not in sty_years:
                sty_years[stem] = (prio, fallback_year)
                fallbacks[stem] = (prio, fallback_kind, fallback_year, tlpkg)

    return tlpkg, stys, clss, sty_years, fallbacks


def build_package_deps(
    data_dir: Path,
    output_path: Path,
    tlnet_url: str = DEFAULT_TLNET_URL,
    workers: int = 12,
) -> None:
    with duckdb.connect() as db:
        db.read_parquet(str(data_dir / "papers.parquet")).create_view("papers")
        db.read_parquet(str(data_dir / "paper_packages.parquet")).create_view("pp")
        pkg_counts = dict(db.execute("SELECT package, count(*) FROM pp GROUP BY 1").fetchall())
        corpus_pkgs = set(pkg_counts)
        corpus_cls = {
            r[0]
            for r in db.execute(
                "SELECT DISTINCT document_class FROM papers WHERE analysis_status = 'eligible' AND document_class IS NOT NULL"
            ).fetchall()
        }

    mirror_base = resolve_mirror_base(tlnet_url)
    print(f"Using CTAN mirror: {mirror_base}", flush=True)
    tlpdb_bytes = fetch_bytes(f"{mirror_base}/tlpkg/texlive.tlpdb.xz", timeout=60)
    release, revision, sty_to_tl, cls_to_tl = parse_tlpdb(tlpdb_bytes)
    print(f"TeX Live release {release} (revision {revision})", flush=True)

    # Seed with all TeX Live packages providing a corpus package or document class
    to_fetch: set[str] = set()
    for p in corpus_pkgs:
        to_fetch.update(sty_to_tl.get(p, ()))
    for c in corpus_cls:
        to_fetch.update(cls_to_tl.get(c, ()))

    fetched: set[str] = set()
    all_stys: dict[str, tuple[int, set[str]]] = {}
    all_clss: dict[str, tuple[int, set[str], set[str]]] = {}
    all_years: dict[str, tuple[int, int]] = {}
    all_fallbacks: dict[str, tuple[int, str, int, str]] = {}
    errors: list[str] = []

    round_num = 0
    while to_fetch:
        round_num += 1
        batch = sorted(to_fetch - fetched)
        if not batch:
            break
        print(f"Round {round_num}: fetching {len(batch)} TeX Live archives...", flush=True)
        fetched.update(batch)
        next_pkgs: set[str] = set()
        next_clss: set[str] = set()

        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(fetch_and_scan_tlpkg, mirror_base, tn): tn for tn in batch}
            done = 0
            for fut in as_completed(futures):
                tn = futures[fut]
                done += 1
                try:
                    _, stys, clss, sty_years, fallbacks = fut.result()
                except Exception as exc:
                    errors.append(f"{tn}: {exc}")
                    continue
                for stem, (prio, pkgs) in stys.items():
                    prev = all_stys.get(stem)
                    if prev is None or prio < prev[0]:
                        all_stys[stem] = (prio, pkgs)
                    next_pkgs.update(pkgs)
                for stem, (prio, pkgs, cls_loads) in clss.items():
                    prev = all_clss.get(stem)
                    if prev is None or prio < prev[0]:
                        all_clss[stem] = (prio, pkgs, cls_loads)
                    next_pkgs.update(pkgs)
                    next_clss.update(cls_loads)
                for stem, (prio, year) in sty_years.items():
                    prev_y = all_years.get(stem)
                    if prev_y is None or prio < prev_y[0]:
                        all_years[stem] = (prio, year)
                        if stem in fallbacks:
                            all_fallbacks[stem] = fallbacks[stem]
                        else:
                            all_fallbacks.pop(stem, None)
                if done % 250 == 0 or done == len(batch):
                    print(f"  scanned {done}/{len(batch)} archives", flush=True)

        to_fetch = set()
        for p in next_pkgs:
            for tn in sty_to_tl.get(p, ()):
                if tn not in fetched:
                    to_fetch.add(tn)
        for c in next_clss:
            for tn in cls_to_tl.get(c, ()):
                if tn not in fetched:
                    to_fetch.add(tn)

    packages_out = {
        stem: sorted(pkgs)
        for stem, (_, pkgs) in sorted(all_stys.items())
        if pkgs
    }
    classes_out = {
        stem: {
            **({"packages": sorted(pkgs)} if pkgs else {}),
            **({"classes": sorted(cls_loads)} if cls_loads else {}),
        }
        for stem, (_, pkgs, cls_loads) in sorted(all_clss.items())
        if pkgs or cls_loads
    }
    years_out = {stem: year for stem, (_, year) in sorted(all_years.items())}
    years_out.update(YEAR_OVERRIDES)
    years_out = dict(sorted(years_out.items()))

    payload = {
        "texlive_release": release,
        "texlive_revision": revision,
        "scanned_archives": len(fetched) - len(errors),
        "packages": packages_out,
        "classes": classes_out,
        "package_years": years_out,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"Wrote {output_path} ({len(packages_out)} packages with deps, {len(classes_out)} classes with deps, {len(years_out)} package years, {len(all_fallbacks)} fallbacks, {len(errors)} errors)",
        flush=True,
    )
    corpus_fallbacks = [
        (pkg_counts.get(stem, 0), stem, year, kind, tlpkg)
        for stem, (_, kind, year, tlpkg) in all_fallbacks.items()
        if stem in pkg_counts
    ]
    corpus_fallbacks.sort(key=lambda t: (-t[0], t[1]))
    print(f"Top corpus packages using fallback release year ({len(corpus_fallbacks)} total):", flush=True)
    for count, stem, year, kind, tlpkg in corpus_fallbacks[:50]:
        print(f"  {stem:24s} {year}  ({kind}, tlpkg={tlpkg}, papers={count})", flush=True)
    if errors:
        print("Errors:", errors[:10], flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"), help="Directory holding the Parquet tables")
    parser.add_argument("--output", type=Path, default=Path("data/package_deps.json"), help="Output JSON path")
    parser.add_argument("--tlnet-url", default=DEFAULT_TLNET_URL, help="TeX Live tlnet mirror URL")
    parser.add_argument("--workers", type=int, default=12, help="Concurrent archive downloads")
    args = parser.parse_args()
    build_package_deps(args.data, args.output, tlnet_url=args.tlnet_url, workers=args.workers)


if __name__ == "__main__":
    main()

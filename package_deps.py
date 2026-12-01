"""Load TeX Live dependency metadata and compute transitive package closures."""

import json
from pathlib import Path


def load_deps(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def compute_closures(deps: dict) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Return (pkg_closure, cls_closure) mapping each package/class to its transitive package deps.

    pkg_closure[p] contains strictly transitive dependencies of p (excluding p itself).
    cls_closure[c] contains all packages transitively loaded by document class c.
    """
    raw_pkgs: dict[str, list[str]] = deps.get("packages", {})
    raw_clss: dict[str, dict[str, list[str]]] = deps.get("classes", {})

    pkg_cache: dict[str, set[str]] = {}

    def expand_pkg(start: str) -> set[str]:
        if start in pkg_cache:
            return pkg_cache[start]
        visited: set[str] = set()
        stack = list(raw_pkgs.get(start, ()))
        while stack:
            cur = stack.pop()
            if cur == start or cur in visited:
                continue
            visited.add(cur)
            for nxt in raw_pkgs.get(cur, ()):
                if nxt != start and nxt not in visited:
                    stack.append(nxt)
        pkg_cache[start] = visited
        return visited

    pkg_closure = {p: expand_pkg(p) for p in raw_pkgs}
    pkg_closure = {p: s for p, s in pkg_closure.items() if s}

    cls_closure: dict[str, set[str]] = {}
    for cls_name in raw_clss:
        visited_cls: set[str] = {cls_name}
        stack_cls = [cls_name]
        direct_pkgs: set[str] = set()
        while stack_cls:
            cur_cls = stack_cls.pop()
            info = raw_clss.get(cur_cls)
            if not info:
                continue
            direct_pkgs.update(info.get("packages", ()))
            for parent in info.get("classes", ()):
                if parent not in visited_cls:
                    visited_cls.add(parent)
                    stack_cls.append(parent)
        all_pkgs = set(direct_pkgs)
        for p in direct_pkgs:
            all_pkgs.update(expand_pkg(p))
        if all_pkgs:
            cls_closure[cls_name] = all_pkgs

    return pkg_closure, cls_closure


def closure_edge_rows(deps: dict) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Return (pkg_edges, cls_edges) as lists of (source, dep_package) pairs."""
    pkg_closure, cls_closure = compute_closures(deps)
    pkg_edges = [(src, dep) for src, deps_set in pkg_closure.items() for dep in deps_set]
    cls_edges = [(cls, dep) for cls, deps_set in cls_closure.items() for dep in deps_set]
    return pkg_edges, cls_edges

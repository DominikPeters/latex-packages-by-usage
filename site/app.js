(() => {
  "use strict";

  const COLORS = [
    "#0969da",
    "#d1242f",
    "#1a7f37",
    "#bc4c00",
    "#8250df",
    "#0e7490",
    "#bf3989",
    "#4b5563",
  ];
  const MAX_PLOTTED = COLORS.length;
  const EXAMPLE_PACKAGES = ["graphicx", "amsmath", "hyperref", "tikz", "booktabs", "subcaption"];
  const PAGE_STEP = 100;

  const numFmt = new Intl.NumberFormat("en-US");

  const state = {
    meta: null,
    categoriesById: new Map(),
    kindsById: new Map(),
    kindsByPackage: new Map(),
    categoryCache: new Map(), // "dir:|rec:" + catId -> { rows, byPkg, stride }
    loadSeq: 0,

    category: "",
    kind: "",
    startYear: 2023,
    endYear: 2025,
    recursive: false,
    excludeBundled: false,
    search: "",
    sortKey: "rank",
    sortDir: "asc",
    limit: PAGE_STEP,

    plotted: [], // string[]
    trendMetric: "percent", // "percent" | "count"
    trendSpan: "all", // "all" | "range"

    currentEligible: 0,
    currentAllRows: [],
    currentFilteredRows: [],
  };

  const els = {
    corpusSummary: document.getElementById("corpus-summary"),
    categorySelect: document.getElementById("category-select"),
    kindControl: document.getElementById("kind-control"),
    kindSelect: document.getElementById("kind-select"),
    startYear: document.getElementById("start-year"),
    endYear: document.getElementById("end-year"),
    presetDefault: document.getElementById("preset-default"),
    presetAll: document.getElementById("preset-all"),
    presetLatest: document.getElementById("preset-latest"),
    searchInput: document.getElementById("search-input"),
    modeControl: document.getElementById("mode-control"),
    modeDirect: document.getElementById("mode-direct"),
    modeRecursive: document.getElementById("mode-recursive"),
    excludeBundled: document.getElementById("exclude-bundled"),
    recursiveFooterNote: document.getElementById("recursive-footer-note"),

    trendEmpty: document.getElementById("trend-empty"),
    trendExamples: document.getElementById("trend-examples"),
    trendActive: document.getElementById("trend-active"),
    trendLegend: document.getElementById("trend-legend"),
    metricPercent: document.getElementById("metric-percent"),
    metricCount: document.getElementById("metric-count"),
    spanAll: document.getElementById("span-all"),
    spanRange: document.getElementById("span-range"),
    downloadTrendCsv: document.getElementById("download-trend-csv"),
    clearTrend: document.getElementById("clear-trend"),
    chartWrap: document.getElementById("chart-wrap"),
    trendSvg: document.getElementById("trend-svg"),
    chartTooltip: document.getElementById("chart-tooltip"),
    trendNote: document.getElementById("trend-note"),

    sliceSummary: document.getElementById("slice-summary"),
    loadingIndicator: document.getElementById("loading-indicator"),
    downloadCsv: document.getElementById("download-csv"),
    tbody: document.getElementById("rankings-tbody"),
    tableFooter: document.getElementById("table-footer"),
    showingCount: document.getElementById("showing-count"),
    showMoreBtn: document.getElementById("show-more-btn"),
    show1000Btn: document.getElementById("show-1000-btn"),
  };

  function formatPercent(val) {
    if (val >= 10) return `${val.toFixed(2)}%`;
    if (val >= 1) return `${val.toFixed(2)}%`;
    if (val >= 0.01) return `${val.toFixed(2)}%`;
    if (val > 0) return `${val.toFixed(4)}%`;
    return "0.00%";
  }

  function formatCompactCount(val) {
    if (val >= 1_000_000) return `${(val / 1_000_000).toFixed(1).replace(/\.0$/, "")}M`;
    if (val >= 1_000) return `${(val / 1_000).toFixed(1).replace(/\.0$/, "")}k`;
    return String(val);
  }

  function csvEscape(value) {
    const s = String(value);
    if (s.includes(",") || s.includes('"') || s.includes("\n")) {
      return `"${s.replace(/"/g, '""')}"`;
    }
    return s;
  }

  function triggerCsvDownload(filename, header, rows) {
    const lines = [header.map(csvEscape).join(",")];
    for (const row of rows) {
      lines.push(row.map(csvEscape).join(","));
    }
    const blob = new Blob([lines.join("\n") + "\n"], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }

  function isSimplePackageName(pkg) {
    return !pkg.includes("/") && !pkg.includes("\\") && pkg.length <= 40;
  }

  function getEligibleSeries(catId) {
    if (!catId) return state.meta.eligible_all;
    const info = state.categoriesById.get(catId);
    return info ? info.eligible : state.meta.eligible_all;
  }

  function cacheKey(catId, recursive) {
    return `${recursive ? "rec:" : "dir:"}${catId}`;
  }

  async function loadCategoryData(catId, recursive) {
    const key = cacheKey(catId, recursive);
    if (state.categoryCache.has(key)) {
      return state.categoryCache.get(key);
    }
    const prefix = recursive ? "data/rec" : "data";
    const url = catId ? `${prefix}/cat/${encodeURIComponent(catId)}.json` : `${prefix}/all.json`;
    const resp = await fetch(url);
    if (!resp.ok) {
      throw new Error(`Failed to load ${url} (${resp.status})`);
    }
    const rows = await resp.json();
    const byPkg = new Map();
    for (let i = 0; i < rows.length; i++) {
      byPkg.set(rows[i][0], rows[i][1]);
    }
    const entry = { rows, byPkg, stride: recursive ? 4 : 3 };
    state.categoryCache.set(key, entry);
    return entry;
  }

  function readUrlState() {
    const params = new URLSearchParams(window.location.search);
    const meta = state.meta;
    const minY = meta.years[0];
    const maxY = meta.years[meta.years.length - 1];

    const cat = params.get("cat") || "";
    state.category = cat && state.categoriesById.has(cat) ? cat : "";
    const kind = params.get("kind") || "";
    state.kind = state.kindsById.has(kind) ? kind : "";

    const startParam = Number.parseInt(params.get("start"), 10);
    const endParam = Number.parseInt(params.get("end"), 10);
    state.startYear = Number.isInteger(startParam) && startParam >= minY && startParam <= maxY
      ? startParam
      : meta.default_start_year;
    state.endYear = Number.isInteger(endParam) && endParam >= minY && endParam <= maxY
      ? endParam
      : meta.default_end_year;
    if (state.startYear > state.endYear) {
      state.startYear = meta.default_start_year;
      state.endYear = meta.default_end_year;
    }

    state.recursive = Boolean(meta.deps) && params.get("mode") === "recursive";
    state.excludeBundled = params.get("nobundled") === "1";
    state.search = params.get("q") || "";

    const plotParam = params.get("plot");
    if (plotParam) {
      const seen = new Set();
      state.plotted = plotParam
        .split(",")
        .map((s) => s.trim())
        .filter((s) => s && !seen.has(s) && seen.add(s))
        .slice(0, MAX_PLOTTED);
    } else {
      state.plotted = [];
    }

    const metric = params.get("metric");
    state.trendMetric = metric === "count" ? "count" : "percent";

    const span = params.get("span");
    state.trendSpan = span === "range" ? "range" : "all";

    const sort = params.get("sort");
    if (["rank", "package", "papers", "percent", "bundled"].includes(sort)) {
      state.sortKey = sort;
      state.sortDir = params.get("dir") === "desc" ? "desc" : "asc";
    }
  }

  function syncUrlState() {
    const meta = state.meta;
    const params = new URLSearchParams();
    if (state.category) params.set("cat", state.category);
    if (state.kind) params.set("kind", state.kind);
    if (state.startYear !== meta.default_start_year) params.set("start", String(state.startYear));
    if (state.endYear !== meta.default_end_year) params.set("end", String(state.endYear));
    if (state.recursive) params.set("mode", "recursive");
    if (state.excludeBundled) params.set("nobundled", "1");
    if (state.search) params.set("q", state.search);
    if (state.plotted.length > 0) params.set("plot", state.plotted.join(","));
    if (state.trendMetric !== "percent") params.set("metric", state.trendMetric);
    if (state.trendSpan !== "all") params.set("span", state.trendSpan);
    if (state.sortKey !== "rank" || state.sortDir !== "asc") {
      params.set("sort", state.sortKey);
      params.set("dir", state.sortDir);
    }
    const qs = params.toString();
    const nextUrl = qs ? `${window.location.pathname}?${qs}` : window.location.pathname;
    window.history.replaceState(null, "", nextUrl);
  }

  function populateControls() {
    const meta = state.meta;
    const manifest = meta.manifest || {};
    const eligibleTotal = manifest.analysis_status_counts?.eligible ?? meta.eligible_all.reduce((a, b) => a + b, 0);
    const distinctPkgs = manifest.distinct_packages;
    const firstYear = meta.years[0];
    const lastYear = meta.years[meta.years.length - 1];

    const parts = [
      `${firstYear}–${lastYear}`,
      `${numFmt.format(eligibleTotal)} papers`,
    ];
    if (distinctPkgs) parts.push(`${numFmt.format(distinctPkgs)} distinct packages`);
    if (meta.partial_year) {
      parts.push(`${meta.partial_year} partial through ${meta.latest_submission_date}`);
    }
    els.corpusSummary.textContent = parts.join(" · ");

    // Categories
    const sel = els.categorySelect;
    sel.innerHTML = "";
    const allOpt = document.createElement("option");
    allOpt.value = "";
    allOpt.textContent = `All categories (${numFmt.format(eligibleTotal)})`;
    sel.appendChild(allOpt);

    const fieldsGroup = document.createElement("optgroup");
    fieldsGroup.label = "Broad fields";
    const subsGroup = document.createElement("optgroup");
    subsGroup.label = "Primary categories";

    for (const c of meta.categories) {
      const opt = document.createElement("option");
      opt.value = c.id;
      opt.textContent = `${c.id} (${numFmt.format(c.total_eligible)})`;
      if (c.kind === "field") {
        fieldsGroup.appendChild(opt);
      } else {
        subsGroup.appendChild(opt);
      }
    }
    sel.appendChild(fieldsGroup);
    if (subsGroup.children.length > 0) {
      sel.appendChild(subsGroup);
    }
    sel.disabled = false;

    for (const [id, label] of state.kindsById) {
      const option = document.createElement("option");
      option.value = id;
      option.textContent = label;
      els.kindSelect.appendChild(option);
    }
    els.kindControl.hidden = state.kindsById.size === 0;

    // Years
    els.startYear.innerHTML = "";
    els.endYear.innerHTML = "";
    for (const y of meta.years) {
      const label = y === meta.partial_year ? `${y}*` : String(y);
      const o1 = document.createElement("option");
      o1.value = String(y);
      o1.textContent = label;
      els.startYear.appendChild(o1);

      const o2 = document.createElement("option");
      o2.value = String(y);
      o2.textContent = label;
      els.endYear.appendChild(o2);
    }
    els.startYear.disabled = false;
    els.endYear.disabled = false;

    els.presetDefault.textContent = `${meta.default_start_year}–${meta.default_end_year}`;
    els.presetLatest.textContent = String(meta.default_end_year);

    if (meta.deps) {
      els.modeControl.hidden = false;
      if (els.recursiveFooterNote && meta.deps.texlive_release) {
        els.recursiveFooterNote.innerHTML =
          `<strong>Recursive</strong> mode expands each paper's direct packages and document class through a static TeX Live ${meta.deps.texlive_release} dependency graph (unconditional loads; excludes runtime/option-gated loads and bundled <code>.sty</code> internals).`;
      }
    } else if (els.recursiveFooterNote) {
      els.recursiveFooterNote.hidden = true;
    }

    // Example trend packages
    els.trendExamples.innerHTML = "";
    EXAMPLE_PACKAGES.forEach((pkg, idx) => {
      if (idx > 0) els.trendExamples.appendChild(document.createTextNode(", "));
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "example-pkg";
      btn.textContent = pkg;
      btn.addEventListener("click", () => togglePlotPackage(pkg));
      els.trendExamples.appendChild(btn);
    });
  }

  function syncControlInputs() {
    els.categorySelect.value = state.category;
    els.kindSelect.value = state.kind;
    els.startYear.value = String(state.startYear);
    els.endYear.value = String(state.endYear);
    els.excludeBundled.checked = state.excludeBundled;
    els.searchInput.value = state.search;
    els.modeDirect.classList.toggle("active", !state.recursive);
    els.modeRecursive.classList.toggle("active", state.recursive);

    const meta = state.meta;
    const minY = meta.years[0];
    const maxY = meta.years[meta.years.length - 1];
    els.presetDefault.classList.toggle(
      "active",
      state.startYear === meta.default_start_year && state.endYear === meta.default_end_year
    );
    els.presetAll.classList.toggle("active", state.startYear === minY && state.endYear === maxY);
    els.presetLatest.classList.toggle(
      "active",
      state.startYear === meta.default_end_year && state.endYear === meta.default_end_year
    );

    els.metricPercent.classList.toggle("active", state.trendMetric === "percent");
    els.metricCount.classList.toggle("active", state.trendMetric === "count");
    els.spanAll.classList.toggle("active", state.trendSpan === "all");
    els.spanRange.classList.toggle("active", state.trendSpan === "range");
  }

  function computeRankings(catData) {
    const baseYear = state.meta.base_year;
    const startOff = state.startYear - baseYear;
    const endOff = state.endYear - baseYear;
    const eligibleArr = getEligibleSeries(state.category);

    let eligibleTotal = 0;
    for (let yo = startOff; yo <= endOff; yo++) {
      eligibleTotal += eligibleArr[yo] || 0;
    }

    const excludeBundled = state.excludeBundled;
    const rawRows = catData.rows;
    const stride = catData.stride || 3;
    const computed = [];

    for (let i = 0; i < rawRows.length; i++) {
      const pkg = rawRows[i][0];
      const flat = rawRows[i][1];
      let papers = 0;
      let bundled = 0;

      for (let j = 0; j < flat.length; j += stride) {
        const yo = flat[j];
        if (yo < startOff) continue;
        if (yo > endOff) break;
        const c = flat[j + 1];
        const b = flat[j + 2];
        if (excludeBundled) {
          papers += stride === 4 ? flat[j + 3] : (c - b);
        } else {
          papers += c;
          bundled += b;
        }
      }

      if (papers > 0) {
        computed.push({
          pkg,
          papers,
          bundled,
          percent: eligibleTotal > 0 ? (100 * papers) / eligibleTotal : 0,
          rank: 0,
        });
      }
    }

    // Default ranking order matches query_packages.py: ORDER BY papers DESC, package ASC
    computed.sort((a, b) => (b.papers - a.papers) || (a.pkg < b.pkg ? -1 : a.pkg > b.pkg ? 1 : 0));
    for (let i = 0; i < computed.length; i++) {
      computed[i].rank = i + 1;
    }

    state.currentEligible = eligibleTotal;
    state.currentAllRows = computed;
  }

  function applyFilterAndSort() {
    const q = state.search.trim().toLowerCase();
    let rows = state.kind
      ? state.currentAllRows
          .filter((r) => state.kindsByPackage.get(r.pkg)?.includes(state.kind))
          .map((r, index) => ({ ...r, rank: index + 1 }))
      : state.currentAllRows.slice();
    if (q) {
      rows = rows.filter((r) => r.pkg.toLowerCase().includes(q));
    }

    const dir = state.sortDir === "asc" ? 1 : -1;
    const key = state.sortKey;

    if (key === "rank") {
      if (dir === -1) rows.reverse();
    } else if (key === "package") {
      rows.sort((a, b) => dir * (a.pkg < b.pkg ? -1 : a.pkg > b.pkg ? 1 : 0));
    } else if (key === "papers" || key === "percent") {
      rows.sort((a, b) => dir * (a.papers - b.papers) || (a.pkg < b.pkg ? -1 : 1));
    } else if (key === "bundled") {
      rows.sort((a, b) => dir * (a.bundled - b.bundled) || (b.papers - a.papers));
    }

    state.currentFilteredRows = rows;
  }

  function renderSortArrows() {
    const buttons = document.querySelectorAll(".sort-btn");
    buttons.forEach((btn) => {
      const arrow = btn.querySelector(".sort-arrow");
      if (btn.dataset.sort === state.sortKey) {
        arrow.textContent = state.sortDir === "asc" ? "▲" : "▼";
      } else {
        arrow.textContent = "";
      }
    });
  }

  function renderTable() {
    const rows = state.currentFilteredRows;
    const totalAll = state.currentAllRows.length;
    const catLabel = state.category || "All categories";
    const yearLabel = state.startYear === state.endYear
      ? String(state.startYear)
      : `${state.startYear}–${state.endYear}`;

    const summaryParts = [
      yearLabel,
      catLabel,
      `${numFmt.format(state.currentEligible)} papers`,
    ];
    if (state.kind) {
      summaryParts.push(state.kindsById.get(state.kind), `${numFmt.format(rows.length)} packages`);
    } else if (state.search.trim()) {
      summaryParts.push(`${numFmt.format(rows.length)} of ${numFmt.format(totalAll)} packages`);
    } else {
      summaryParts.push(`${numFmt.format(totalAll)} packages`);
    }
    if (state.recursive) {
      summaryParts.push("recursive");
    }
    if (state.excludeBundled) {
      summaryParts.push("excluding bundled .sty");
    }
    if (state.meta.partial_year && state.endYear >= state.meta.partial_year) {
      summaryParts.push(`*${state.meta.partial_year} partial`);
    }
    els.sliceSummary.textContent = summaryParts.join(" · ");
    els.downloadCsv.disabled = rows.length === 0;

    renderSortArrows();

    const plottedMap = new Map();
    state.plotted.forEach((pkg, idx) => plottedMap.set(pkg, COLORS[idx % COLORS.length]));

    const shownCount = Math.min(rows.length, state.limit);
    const frag = document.createDocumentFragment();

    if (rows.length === 0) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 6;
      td.className = "empty-cell";
      td.textContent = state.search.trim()
        ? `No packages matching "${state.search.trim()}" in this slice.`
        : state.kind
          ? `No packages tagged ${state.kindsById.get(state.kind)} in this slice.`
          : "No package declarations in this slice.";
      tr.appendChild(td);
      frag.appendChild(tr);
    } else {
      const maxPct = state.currentAllRows.length > 0 ? Math.max(state.currentAllRows[0].percent, 1) : 100;

      for (let i = 0; i < shownCount; i++) {
        const r = rows[i];
        const color = plottedMap.get(r.pkg);

        const tr = document.createElement("tr");
        if (color) tr.className = "is-plotted";
        tr.dataset.pkg = r.pkg;

        // Plot indicator cell
        const tdPlot = document.createElement("td");
        tdPlot.className = "plot-cell";
        const dot = document.createElement("span");
        dot.className = "plot-dot";
        if (color) {
          dot.style.background = color;
          dot.style.borderColor = color;
        }
        tdPlot.appendChild(dot);
        tr.appendChild(tdPlot);

        // Rank
        const tdRank = document.createElement("td");
        tdRank.className = "col-rank num";
        tdRank.textContent = numFmt.format(r.rank);
        tr.appendChild(tdRank);

        // Package name + subtle CTAN link
        const tdPkg = document.createElement("td");
        tdPkg.className = "col-pkg";
        const pkgWrap = document.createElement("div");
        pkgWrap.className = "pkg-cell";
        const pkgSpan = document.createElement("span");
        pkgSpan.className = "pkg-name";
        pkgSpan.textContent = r.pkg;
        pkgWrap.appendChild(pkgSpan);

        if (isSimplePackageName(r.pkg)) {
          const ctan = document.createElement("a");
          ctan.className = "ctan-link";
          ctan.href = `https://ctan.org/pkg/${encodeURIComponent(r.pkg)}`;
          ctan.target = "_blank";
          ctan.rel = "noopener";
          ctan.textContent = "CTAN ↗";
          ctan.addEventListener("click", (e) => e.stopPropagation());
          pkgWrap.appendChild(ctan);
        }
        tdPkg.appendChild(pkgWrap);
        tr.appendChild(tdPkg);

        // Papers
        const tdPapers = document.createElement("td");
        tdPapers.className = "col-papers num";
        tdPapers.textContent = numFmt.format(r.papers);
        tr.appendChild(tdPapers);

        // % of eligible with inline bar
        const tdPct = document.createElement("td");
        tdPct.className = "col-pct num pct-cell";
        const barWrap = document.createElement("div");
        barWrap.className = "pct-bar-wrap";
        const track = document.createElement("div");
        track.className = "pct-bar-track";
        const fill = document.createElement("div");
        fill.className = "pct-bar-fill";
        fill.style.width = `${Math.min(100, (r.percent / maxPct) * 100).toFixed(1)}%`;
        track.appendChild(fill);
        const pctSpan = document.createElement("span");
        pctSpan.className = "pct-text";
        pctSpan.textContent = formatPercent(r.percent);
        barWrap.appendChild(track);
        barWrap.appendChild(pctSpan);
        tdPct.appendChild(barWrap);
        tr.appendChild(tdPct);

        // Bundled .sty
        const tdBundled = document.createElement("td");
        tdBundled.className = "col-bundled num";
        if (state.excludeBundled) {
          tdBundled.textContent = "excluded";
        } else if (r.bundled === 0) {
          tdBundled.textContent = "—";
        } else {
          const bPct = (100 * r.bundled) / r.papers;
          tdBundled.textContent = `${numFmt.format(r.bundled)} (${bPct >= 1 ? bPct.toFixed(0) : bPct.toFixed(1)}%)`;
        }
        tr.appendChild(tdBundled);

        frag.appendChild(tr);
      }
    }

    els.tbody.innerHTML = "";
    els.tbody.appendChild(frag);

    if (rows.length > 0) {
      els.tableFooter.hidden = false;
      els.showingCount.textContent = `Showing 1–${numFmt.format(shownCount)} of ${numFmt.format(rows.length)} packages`;
      const remaining = rows.length - shownCount;
      els.showMoreBtn.hidden = remaining <= 0;
      els.showMoreBtn.textContent = `Show ${Math.min(PAGE_STEP, remaining)} more`;
      els.show1000Btn.hidden = remaining <= PAGE_STEP || shownCount >= 1000;
    } else {
      els.tableFooter.hidden = true;
    }
  }

  function getTrendSeries(catData) {
    const meta = state.meta;
    const baseYear = meta.base_year;
    const eligibleArr = getEligibleSeries(state.category);

    const minYear = state.trendSpan === "range" ? state.startYear : meta.years[0];
    const maxYear = state.trendSpan === "range" ? state.endYear : meta.years[meta.years.length - 1];
    const startOff = minYear - baseYear;
    const endOff = maxYear - baseYear;

    const years = [];
    const eligible = [];
    for (let yo = startOff; yo <= endOff; yo++) {
      if ((eligibleArr[yo] || 0) > 0) {
        years.push(baseYear + yo);
        eligible.push(eligibleArr[yo]);
      }
    }

    const yearToIdx = new Map();
    years.forEach((y, idx) => yearToIdx.set(y, idx));

    const stride = catData.stride || 3;
    const series = state.plotted.map((pkg, idx) => {
      const flat = catData.byPkg.get(pkg) || [];
      const papers = new Array(years.length).fill(0);
      const bundled = new Array(years.length).fill(0);

      for (let i = 0; i < flat.length; i += stride) {
        const y = baseYear + flat[i];
        const pos = yearToIdx.get(y);
        if (pos === undefined) continue;
        const c = flat[i + 1];
        const b = flat[i + 2];
        if (state.excludeBundled) {
          papers[pos] = stride === 4 ? flat[i + 3] : (c - b);
          bundled[pos] = 0;
        } else {
          papers[pos] = c;
          bundled[pos] = b;
        }
      }

      const percent = papers.map((p, k) => (eligible[k] > 0 ? (100 * p) / eligible[k] : 0));
      return {
        pkg,
        color: COLORS[idx % COLORS.length],
        papers,
        bundled,
        percent,
      };
    });

    return { years, eligible, series };
  }

  function niceMax(rawMax, isPercent) {
    if (rawMax <= 0) return isPercent ? 10 : 10;
    const exp = Math.pow(10, Math.floor(Math.log10(rawMax)));
    const frac = rawMax / exp;
    let niceFrac;
    if (frac <= 1) niceFrac = 1;
    else if (frac <= 2) niceFrac = 2;
    else if (frac <= 2.5) niceFrac = 2.5;
    else if (frac <= 5) niceFrac = 5;
    else niceFrac = 10;
    let val = niceFrac * exp;
    if (isPercent && val > 100) val = 100;
    return val;
  }

  function svgEl(tag, attrs = {}) {
    const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs)) {
      el.setAttribute(k, String(v));
    }
    return el;
  }

  function renderTrend(catData) {
    if (state.plotted.length === 0) {
      els.trendEmpty.hidden = false;
      els.trendActive.hidden = true;
      return;
    }

    els.trendEmpty.hidden = true;
    els.trendActive.hidden = false;

    // Legend chips
    els.trendLegend.innerHTML = "";
    state.plotted.forEach((pkg, idx) => {
      const chip = document.createElement("span");
      chip.className = "legend-chip";

      const swatch = document.createElement("span");
      swatch.className = "legend-swatch";
      swatch.style.background = COLORS[idx % COLORS.length];
      chip.appendChild(swatch);

      const name = document.createElement("span");
      name.className = "legend-name";
      name.textContent = pkg;
      chip.appendChild(name);

      if (isSimplePackageName(pkg)) {
        const ctan = document.createElement("a");
        ctan.className = "legend-ctan";
        ctan.href = `https://ctan.org/pkg/${encodeURIComponent(pkg)}`;
        ctan.target = "_blank";
        ctan.rel = "noopener";
        ctan.textContent = "CTAN";
        chip.appendChild(ctan);
      }

      const rm = document.createElement("button");
      rm.type = "button";
      rm.className = "legend-remove";
      rm.title = `Remove ${pkg}`;
      rm.textContent = "×";
      rm.addEventListener("click", () => togglePlotPackage(pkg));
      chip.appendChild(rm);

      els.trendLegend.appendChild(chip);
    });

    const { years, eligible, series } = getTrendSeries(catData);
    const svg = els.trendSvg;
    svg.innerHTML = "";
    els.chartTooltip.hidden = true;

    const width = Math.max(320, els.chartWrap.clientWidth || 800);
    const height = width < 680 ? 200 : 240;
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);

    const isPct = state.trendMetric === "percent";
    const pad = { top: 14, right: 18, bottom: 28, left: isPct ? 48 : 54 };
    const plotW = width - pad.left - pad.right;
    const plotH = height - pad.top - pad.bottom;

    if (years.length === 0) {
      const t = svgEl("text", {
        x: width / 2,
        y: height / 2,
        "text-anchor": "middle",
        fill: "#59636e",
        "font-size": 12,
      });
      t.textContent = "No papers in selected year range.";
      svg.appendChild(t);
      els.trendNote.textContent = "";
      return;
    }

    let rawMax = 0;
    for (const s of series) {
      const vals = isPct ? s.percent : s.papers;
      for (const v of vals) {
        if (v > rawMax) rawMax = v;
      }
    }
    const yMax = niceMax(rawMax, isPct);

    const xAt = (idx) =>
      years.length === 1
        ? pad.left + plotW / 2
        : pad.left + (idx / (years.length - 1)) * plotW;
    const yAt = (val) => pad.top + plotH - (val / yMax) * plotH;

    // Horizontal gridlines & Y ticks (4 intervals)
    const tickCount = 4;
    for (let i = 0; i <= tickCount; i++) {
      const v = (yMax * i) / tickCount;
      const y = yAt(v);
      svg.appendChild(svgEl("line", {
        x1: pad.left,
        x2: pad.left + plotW,
        y1: y,
        y2: y,
        stroke: i === 0 ? "#d0d7de" : "#eef1f4",
        "stroke-width": 1,
      }));
      const lbl = svgEl("text", {
        x: pad.left - 8,
        y: y + 4,
        "text-anchor": "end",
        fill: "#59636e",
        "font-size": 11,
      });
      lbl.textContent = isPct
        ? (v >= 10 || v === 0 ? `${Math.round(v)}%` : `${v.toFixed(1)}%`)
        : formatCompactCount(Math.round(v));
      svg.appendChild(lbl);
    }

    // X ticks
    const maxXTicks = Math.max(3, Math.floor(plotW / 68));
    const yearStep = years.length <= maxXTicks
      ? 1
      : [2, 5, 10].find((s) => Math.ceil(years.length / s) <= maxXTicks) || 10;

    years.forEach((y, idx) => {
      const isEdge = idx === 0 || idx === years.length - 1;
      const isStep = y % yearStep === 0;
      if (isStep || (isEdge && years.length <= 12)) {
        const x = xAt(idx);
        svg.appendChild(svgEl("line", {
          x1: x,
          x2: x,
          y1: pad.top + plotH,
          y2: pad.top + plotH + 4,
          stroke: "#d0d7de",
          "stroke-width": 1,
        }));
        const lbl = svgEl("text", {
          x,
          y: pad.top + plotH + 17,
          "text-anchor": "middle",
          fill: "#59636e",
          "font-size": 11,
        });
        lbl.textContent = String(y);
        svg.appendChild(lbl);
      }
    });

    const partialYear = state.meta.partial_year;
    const hasPartial = partialYear && years[years.length - 1] === partialYear;
    const solidEnd = hasPartial ? years.length - 1 : years.length;

    // Lines
    for (const s of series) {
      const vals = isPct ? s.percent : s.papers;
      if (solidEnd > 1) {
        let d = "";
        for (let i = 0; i < solidEnd; i++) {
          d += `${i === 0 ? "M" : "L"}${xAt(i).toFixed(1)},${yAt(vals[i]).toFixed(1)}`;
        }
        svg.appendChild(svgEl("path", {
          d,
          fill: "none",
          stroke: s.color,
          "stroke-width": 1.8,
          "stroke-linejoin": "round",
          "stroke-linecap": "round",
        }));
      } else if (solidEnd === 1) {
        svg.appendChild(svgEl("circle", {
          cx: xAt(0),
          cy: yAt(vals[0]),
          r: 3,
          fill: s.color,
        }));
      }

      if (hasPartial) {
        const lastIdx = years.length - 1;
        if (lastIdx >= 1) {
          svg.appendChild(svgEl("line", {
            x1: xAt(lastIdx - 1),
            y1: yAt(vals[lastIdx - 1]),
            x2: xAt(lastIdx),
            y2: yAt(vals[lastIdx]),
            stroke: s.color,
            "stroke-width": 1.8,
            "stroke-dasharray": "4,3",
          }));
        }
        svg.appendChild(svgEl("circle", {
          cx: xAt(lastIdx),
          cy: yAt(vals[lastIdx]),
          r: 3,
          fill: "#ffffff",
          stroke: s.color,
          "stroke-width": 1.6,
        }));
      }
    }

    // Hover crosshair & dots layer
    const hoverGroup = svgEl("g", { visibility: "hidden" });
    const crosshair = svgEl("line", {
      y1: pad.top,
      y2: pad.top + plotH,
      stroke: "#8c959f",
      "stroke-width": 1,
      "stroke-dasharray": "2,2",
    });
    hoverGroup.appendChild(crosshair);

    const hoverDots = series.map((s) => {
      const c = svgEl("circle", {
        r: 3.5,
        fill: s.color,
        stroke: "#ffffff",
        "stroke-width": 1.5,
      });
      hoverGroup.appendChild(c);
      return c;
    });
    svg.appendChild(hoverGroup);

    // Invisible interaction overlay
    const overlay = svgEl("rect", {
      x: pad.left,
      y: pad.top,
      width: plotW,
      height: plotH,
      fill: "transparent",
      style: "cursor: crosshair;",
    });

    const showHoverAt = (idx) => {
      const x = xAt(idx);
      crosshair.setAttribute("x1", String(x));
      crosshair.setAttribute("x2", String(x));
      hoverGroup.setAttribute("visibility", "visible");

      const tooltip = els.chartTooltip;
      tooltip.innerHTML = "";

      const head = document.createElement("div");
      head.className = "tooltip-year";
      const yText = years[idx] === partialYear ? `${years[idx]} (partial)` : String(years[idx]);
      head.textContent = yText;
      const eligSpan = document.createElement("span");
      eligSpan.className = "tooltip-elig";
      eligSpan.textContent = `${numFmt.format(eligible[idx])} papers`;
      head.appendChild(eligSpan);
      tooltip.appendChild(head);

      // Sort tooltip rows by current metric descending
      const order = series
        .map((s, si) => ({ s, si, val: isPct ? s.percent[idx] : s.papers[idx] }))
        .sort((a, b) => b.val - a.val);

      series.forEach((s, si) => {
        const v = isPct ? s.percent[idx] : s.papers[idx];
        hoverDots[si].setAttribute("cx", String(x));
        hoverDots[si].setAttribute("cy", String(yAt(v)));
      });

      for (const { s } of order) {
        const row = document.createElement("div");
        row.className = "tooltip-row";
        const left = document.createElement("span");
        left.className = "tooltip-pkg";
        const sw = document.createElement("span");
        sw.className = "legend-swatch";
        sw.style.background = s.color;
        left.appendChild(sw);
        left.appendChild(document.createTextNode(s.pkg));

        const right = document.createElement("span");
        right.className = "tooltip-val";
        right.textContent = isPct
          ? `${formatPercent(s.percent[idx])} (${numFmt.format(s.papers[idx])})`
          : `${numFmt.format(s.papers[idx])} (${formatPercent(s.percent[idx])})`;

        row.appendChild(left);
        row.appendChild(right);
        tooltip.appendChild(row);
      }

      tooltip.hidden = false;
      const tipW = tooltip.offsetWidth || 180;
      const placeLeft = x > pad.left + plotW * 0.62;
      tooltip.style.left = placeLeft
        ? `${Math.max(pad.left, x - tipW - 12)}px`
        : `${Math.min(width - tipW - 6, x + 12)}px`;
    };

    overlay.addEventListener("mousemove", (e) => {
      const rect = svg.getBoundingClientRect();
      const relX = ((e.clientX - rect.left) / rect.width) * width;
      const t = years.length === 1 ? 0 : (relX - pad.left) / plotW;
      const idx = Math.max(0, Math.min(years.length - 1, Math.round(t * (years.length - 1))));
      showHoverAt(idx);
    });

    overlay.addEventListener("mouseleave", () => {
      hoverGroup.setAttribute("visibility", "hidden");
      els.chartTooltip.hidden = true;
    });

    svg.appendChild(overlay);

    const noteParts = [
      `Category: ${state.category || "All categories"}`,
    ];
    if (state.recursive) noteParts.push("recursive");
    if (state.excludeBundled) noteParts.push("excluding bundled .sty");
    if (hasPartial) {
      noteParts.push(`dashed segment indicates partial year ${partialYear} (through ${state.meta.latest_submission_date})`);
    }
    if (state.plotted.length >= MAX_PLOTTED) {
      noteParts.push(`maximum ${MAX_PLOTTED} packages plotted`);
    }
    els.trendNote.textContent = noteParts.join(" · ");
  }

  function currentCatData() {
    return state.categoryCache.get(cacheKey(state.category, state.recursive));
  }

  function togglePlotPackage(pkg) {
    const idx = state.plotted.indexOf(pkg);
    if (idx >= 0) {
      state.plotted.splice(idx, 1);
    } else {
      if (state.plotted.length >= MAX_PLOTTED) {
        state.plotted.shift();
      }
      state.plotted.push(pkg);
    }
    syncUrlState();
    const catData = currentCatData();
    if (catData) {
      renderTrend(catData);
      renderTable();
    }
  }

  async function refreshAll(resetLimit = false) {
    if (resetLimit) state.limit = PAGE_STEP;
    syncControlInputs();
    syncUrlState();

    const seq = ++state.loadSeq;
    const cached = state.categoryCache.has(cacheKey(state.category, state.recursive));
    if (!cached) {
      els.loadingIndicator.hidden = false;
    }

    try {
      const catData = await loadCategoryData(state.category, state.recursive);
      if (seq !== state.loadSeq) return;
      els.loadingIndicator.hidden = true;

      computeRankings(catData);
      applyFilterAndSort();
      renderTrend(catData);
      renderTable();
    } catch (err) {
      if (seq !== state.loadSeq) return;
      els.loadingIndicator.hidden = true;
      els.tbody.innerHTML = "";
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 6;
      td.className = "empty-cell";
      td.textContent = `Error loading data: ${err.message}`;
      tr.appendChild(td);
      els.tbody.appendChild(tr);
    }
  }

  function wireEvents() {
    els.categorySelect.addEventListener("change", () => {
      state.category = els.categorySelect.value;
      refreshAll(true);
    });

    els.kindSelect.addEventListener("change", () => {
      state.kind = els.kindSelect.value;
      state.limit = PAGE_STEP;
      syncUrlState();
      applyFilterAndSort();
      renderTable();
    });

    els.startYear.addEventListener("change", () => {
      const y = Number.parseInt(els.startYear.value, 10);
      state.startYear = y;
      if (state.endYear < y) state.endYear = y;
      refreshAll(true);
    });

    els.endYear.addEventListener("change", () => {
      const y = Number.parseInt(els.endYear.value, 10);
      state.endYear = y;
      if (state.startYear > y) state.startYear = y;
      refreshAll(true);
    });

    els.presetDefault.addEventListener("click", () => {
      state.startYear = state.meta.default_start_year;
      state.endYear = state.meta.default_end_year;
      refreshAll(true);
    });

    els.presetAll.addEventListener("click", () => {
      state.startYear = state.meta.years[0];
      state.endYear = state.meta.years[state.meta.years.length - 1];
      refreshAll(true);
    });

    els.presetLatest.addEventListener("click", () => {
      state.startYear = state.meta.default_end_year;
      state.endYear = state.meta.default_end_year;
      refreshAll(true);
    });

    els.modeDirect.addEventListener("click", () => {
      if (!state.recursive) return;
      state.recursive = false;
      refreshAll(true);
    });

    els.modeRecursive.addEventListener("click", () => {
      if (state.recursive || !state.meta.deps) return;
      state.recursive = true;
      refreshAll(true);
    });

    els.excludeBundled.addEventListener("change", () => {
      state.excludeBundled = els.excludeBundled.checked;
      refreshAll(true);
    });

    let searchTimer = null;
    els.searchInput.addEventListener("input", () => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => {
        state.search = els.searchInput.value;
        state.limit = PAGE_STEP;
        syncUrlState();
        applyFilterAndSort();
        renderTable();
      }, 80);
    });

    // Column sorting
    document.querySelectorAll(".sort-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.dataset.sort;
        if (state.sortKey === key) {
          state.sortDir = state.sortDir === "asc" ? "desc" : "asc";
        } else {
          state.sortKey = key;
          state.sortDir = key === "rank" || key === "package" ? "asc" : "desc";
        }
        syncUrlState();
        applyFilterAndSort();
        renderTable();
      });
    });

    // Row click to toggle plot
    els.tbody.addEventListener("click", (e) => {
      if (e.target.closest("a")) return;
      const tr = e.target.closest("tr[data-pkg]");
      if (!tr) return;
      togglePlotPackage(tr.dataset.pkg);
    });

    // Pagination
    els.showMoreBtn.addEventListener("click", () => {
      state.limit += PAGE_STEP;
      renderTable();
    });

    els.show1000Btn.addEventListener("click", () => {
      state.limit = 1000;
      renderTable();
    });

    // Trend controls
    els.metricPercent.addEventListener("click", () => {
      if (state.trendMetric === "percent") return;
      state.trendMetric = "percent";
      syncControlInputs();
      syncUrlState();
      const catData = currentCatData();
      if (catData) renderTrend(catData);
    });

    els.metricCount.addEventListener("click", () => {
      if (state.trendMetric === "count") return;
      state.trendMetric = "count";
      syncControlInputs();
      syncUrlState();
      const catData = currentCatData();
      if (catData) renderTrend(catData);
    });

    els.spanAll.addEventListener("click", () => {
      if (state.trendSpan === "all") return;
      state.trendSpan = "all";
      syncControlInputs();
      syncUrlState();
      const catData = currentCatData();
      if (catData) renderTrend(catData);
    });

    els.spanRange.addEventListener("click", () => {
      if (state.trendSpan === "range") return;
      state.trendSpan = "range";
      syncControlInputs();
      syncUrlState();
      const catData = currentCatData();
      if (catData) renderTrend(catData);
    });

    els.clearTrend.addEventListener("click", () => {
      state.plotted = [];
      syncUrlState();
      const catData = currentCatData();
      if (catData) {
        renderTrend(catData);
        renderTable();
      }
    });

    // CSV exports
    els.downloadCsv.addEventListener("click", () => {
      const catSlug = state.category || "all";
      const modeSlug = state.recursive ? "-recursive" : "";
      const kindSlug = state.kind ? `-${state.kind}` : "";
      const filename = `latex-packages${modeSlug}-${catSlug}${kindSlug}-${state.startYear}-${state.endYear}.csv`;
      const rows = state.currentFilteredRows.map((r) => [
        r.pkg,
        r.papers,
        r.bundled,
        state.currentEligible,
        Number(r.percent.toFixed(4)),
      ]);
      triggerCsvDownload(
        filename,
        ["package", "papers", "bundled_papers", "eligible_papers", "percent"],
        rows
      );
    });

    els.downloadTrendCsv.addEventListener("click", () => {
      const catData = currentCatData();
      if (!catData || state.plotted.length === 0) return;
      const { years, eligible, series } = getTrendSeries(catData);
      const rows = [];
      for (const s of series) {
        for (let i = 0; i < years.length; i++) {
          rows.push([
            s.pkg,
            years[i],
            s.papers[i],
            s.bundled[i],
            eligible[i],
            Number(s.percent[i].toFixed(4)),
          ]);
        }
      }
      const catSlug = state.category || "all";
      const modeSlug = state.recursive ? "-recursive" : "";
      triggerCsvDownload(
        `latex-packages-trend${modeSlug}-${catSlug}.csv`,
        ["package", "year", "papers", "bundled_papers", "eligible_papers", "percent"],
        rows
      );
    });

    // Re-render SVG on resize
    let resizeTimer = null;
    window.addEventListener("resize", () => {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(() => {
        const catData = currentCatData();
        if (catData && state.plotted.length > 0) {
          renderTrend(catData);
        }
      }, 120);
    });
  }

  async function init() {
    try {
      const resp = await fetch("data/meta.json");
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      state.meta = await resp.json();
      for (const c of state.meta.categories) {
        state.categoriesById.set(c.id, c);
      }
      state.kindsById = new Map(Object.entries(state.meta.package_kinds?.kinds || {}));
      state.kindsByPackage = new Map(Object.entries(state.meta.package_kinds?.packages || {}));

      populateControls();
      readUrlState();
      wireEvents();
      await refreshAll(true);
    } catch (err) {
      els.corpusSummary.textContent = `Failed to load dataset metadata: ${err.message}`;
      els.tbody.innerHTML = "";
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 6;
      td.className = "empty-cell";
      td.textContent = "Run `python build_site_data.py` to generate site/data/ before serving locally.";
      tr.appendChild(td);
      els.tbody.appendChild(tr);
    }
  }

  init();
})();

/* =========================================================
   Full timeline page (timeline.html):
   - loads /data/timeline-data.json
   - renders the ledger rows
   - wires up category AND type filter chips (combined, AND logic)
   - animates the stat counters
   - draws "documented impact by category" and "by type" charts
   Relies on helpers from js/common.js — load that first.
   ========================================================= */

function renderLedger(entries) {
  const ledger = document.querySelector(".ledger");
  if (!ledger) return;

  ledger.innerHTML = "";

  entries
    .slice()
    .sort((a, b) => a.sortYear - b.sortYear)
    .forEach((entry, i) => {
      const row = document.createElement("article");
      row.className = "ledger-entry";
      row.dataset.category = entry.category;
      row.dataset.types = (entry.type || []).join("|");
      row.innerHTML = ledgerRowHTML(entry, i);
      ledger.appendChild(row);
    });
}

function applyFilters() {
  const activeCategory = document.querySelector(".filters--category .filter-chip.is-active")?.dataset.filter || "All";
  const activeType = document.querySelector(".filters--type .filter-chip.is-active")?.dataset.filter || "All";

  document.querySelectorAll(".ledger-entry").forEach((row) => {
    const categoryOk = activeCategory === "All" || row.dataset.category === activeCategory;
    const types = (row.dataset.types || "").split("|");
    const typeOk = activeType === "All" || types.includes(activeType);
    row.classList.toggle("is-hidden", !(categoryOk && typeOk));
  });
}

function wireFilterGroup(selector, options, label) {
  const filterBar = document.querySelector(selector);
  if (!filterBar) return;

  filterBar.innerHTML = options
    .map(
      (opt, i) =>
        `<button class="filter-chip ${i === 0 ? "is-active" : ""}" data-filter="${opt}">${opt}</button>`
    )
    .join("");

  filterBar.addEventListener("click", (e) => {
    const btn = e.target.closest(".filter-chip");
    if (!btn) return;

    filterBar.querySelectorAll(".filter-chip").forEach((c) => c.classList.remove("is-active"));
    btn.classList.add("is-active");
    applyFilters();
  });
}

function wireFilters(entries) {
  const categories = ["All", ...new Set(entries.map((e) => e.category))];
  const types = ["All", ...new Set(entries.flatMap((e) => e.type || []))];

  wireFilterGroup(".filters--category", categories, "Category");
  wireFilterGroup(".filters--type", types, "Type");
}

function wireCounters(entries) {
  const totalIncidents = document.querySelector("[data-counter='incidents']");
  const totalEras = document.querySelector("[data-counter='eras']");
  const earliest = document.querySelector("[data-counter='earliest']");
  const totalPeople = document.querySelector("[data-counter='people']");

  if (totalIncidents) animateCounter(totalIncidents, entries.length);
  if (totalEras) animateCounter(totalEras, new Set(entries.map((e) => e.category)).size);
  if (earliest) {
    const minYear = Math.min(...entries.map((e) => e.sortYear));
    earliest.textContent = minYear;
  }
  if (totalPeople) {
    const sum = entries.reduce((acc, e) => acc + (e.number || 0), 0);
    animateCounter(totalPeople, sum);
  }
}

function barChart(canvasId, labels, values, valueLabel) {
  const canvas = document.getElementById(canvasId);
  if (!canvas || typeof Chart === "undefined") return;

  new Chart(canvas, {
    type: "bar",
    data: {
      labels,
      datasets: [
        {
          label: valueLabel,
          data: values,
          backgroundColor: "#770000",
          borderRadius: 2,
        },
      ],
    },
    options: {
      responsive: true,
      plugins: {
        legend: { display: false },
        tooltip: {
          callbacks: {
            label: (ctx) => `${formatNumber(ctx.parsed.x)} people`,
          },
        },
      },
      scales: {
        x: {
          beginAtZero: true,
          ticks: { font: { family: "IBM Plex Mono", size: 11 } },
          grid: { color: "#D8D0C2" },
        },
        y: {
          ticks: { font: { family: "Cabin", size: 12 } },
          grid: { display: false },
        },
      },
      indexAxis: "y",
    },
  });
}

/* ---------- Polar chart for "by type of crime" ----------
   Wedge colour runs from the lightest shade (#FDD4CD) through salmon
   (#FCA99C) and oxblood (#770000) to dark maroon (#520D1B) as totals grow.
   Chart.js cannot draw a log radius on a polar chart, so the
   radius uses log10 of the total (rings mark 10, 100, 1,000 ... people),
   while tooltips show the real figure. Colour follows the real total. */
function hexToRgb(hex) {
  const n = parseInt(hex.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

function colorOnScale(t) {
  // [position, colour]: lightest shade, salmon, oxblood, dark maroon
  const stops = [
    [0.0, "#FDD4CD"],
    [0.35, "#FCA99C"],
    [0.75, "#770000"],
    [1.0, "#520D1B"],
  ].map(([p, c]) => [p, hexToRgb(c)]);
  t = Math.min(Math.max(t, 0), 1);
  let i = 0;
  while (i < stops.length - 2 && t > stops[i + 1][0]) i++;
  const [p0, c0] = stops[i];
  const [p1, c1] = stops[i + 1];
  const f = (t - p0) / (p1 - p0);
  const c = c0.map((v, k) => Math.round(v + (c1[k] - v) * f));
  return `rgb(${c[0]}, ${c[1]}, ${c[2]})`;
}

function polarChart(canvasId, totalsByLabel) {
  const canvas = document.getElementById(canvasId);
  if (!canvas || typeof Chart === "undefined") return;

  const rows = Object.entries(totalsByLabel)
    .filter(([, v]) => v > 0)
    .sort((a, b) => b[1] - a[1]);

  const labels = rows.map((r) => r[0]);
  const real = rows.map((r) => r[1]);
  const radius = real.map((v) => Math.log10(v + 1));

  // Colour follows the real total (square-root scale), so the large
  // totals at the top of the chart get clearly different shades.
  const maxReal = Math.max(...real);
  const colors = real.map((v) => colorOnScale(Math.sqrt(v / maxReal)));

  new Chart(canvas, {
    type: "polarArea",
    data: {
      labels,
      datasets: [
        {
          data: radius,
          backgroundColor: colors,
          borderColor: "#770000",
          borderWidth: 0.5,
        },
      ],
    },
    options: {
      responsive: true,
      aspectRatio: 1.7,
      plugins: {
        legend: {
          position: "right",
          labels: { font: { family: "Cabin", size: 12 }, boxWidth: 14 },
        },
        tooltip: {
          callbacks: {
            label: (ctx) => `${formatNumber(real[ctx.dataIndex])} people`,
          },
        },
      },
      scales: {
        r: {
          beginAtZero: true,
          ticks: {
            stepSize: 1,
            backdropColor: "rgba(255, 226, 217, 0.85)",
            color: "#520D1B",
            font: { family: "IBM Plex Mono", size: 10 },
            // ring n marks 10^n people
            callback: (v) => (v < 1 ? "" : formatNumber(Math.pow(10, v))),
          },
          grid: { color: "#D8D0C2" },
          angleLines: { color: "#D8D0C2" },
        },
      },
    },
  });
}

function renderCharts(entries) {
  // By category — sum of "number" per category (no double-counting,
  // every entry has exactly one category).
  const byCategory = {};
  entries.forEach((e) => {
    byCategory[e.category] = (byCategory[e.category] || 0) + (e.number || 0);
  });
  barChart("category-chart", Object.keys(byCategory), Object.values(byCategory), "People affected");

  // By type — an entry can have multiple types, so its number is
  // counted once per type. Totals across types can exceed the
  // overall total for this reason (noted in the caption).
  const byType = {};
  entries.forEach((e) => {
    (e.type || []).forEach((t) => {
      byType[t] = (byType[t] || 0) + (e.number || 0);
    });
  });
  polarChart("type-chart", byType);
}

document.addEventListener("DOMContentLoaded", async () => {
  try {
    const allEntries = await fetchTimelineData();
    const entries = allEntries.filter((e) => e.sortYear);

    renderLedger(entries);
    wireFilters(entries);
    wireCounters(entries);
    renderCharts(entries);
  } catch (err) {
    console.error("Could not load timeline data:", err);
    const ledger = document.querySelector(".ledger");
    if (ledger) {
      ledger.innerHTML =
        "<p>Timeline data could not be loaded. If you're viewing this file directly from disk, run it through a local server (e.g. <code>python -m http.server</code>) — browsers block JSON loading from <code>file://</code> URLs.</p>";
    }
  }
});

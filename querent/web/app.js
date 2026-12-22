// Querent web UI. No framework, no build step. Developed by Mandeep Kunasani.
const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const api = async (path, opts = {}) => {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
};
const fmt = (v) => typeof v === "number" ? (Number.isInteger(v) ? v.toLocaleString("en-IN") : v.toLocaleString("en-IN", { maximumFractionDigits: 2 })) : v ?? "—";
let entryCount = 0;

const ICON = { introspect: "⌂", retrieve: "❝", draft: "✎", check: "✓", "dry run": "◎", execute: "▶", repair: "↻" };

function highlight(sql) {
  return esc(sql)
    .replace(/('(?:[^']|'')*')/g, '<span class="str">$1</span>')
    .replace(/\b(SELECT|FROM|WHERE|JOIN|LEFT|ON|GROUP BY|ORDER BY|HAVING|LIMIT|AS|AND|OR|NOT|IN|COUNT|SUM|AVG|MIN|MAX|ROUND|DISTINCT|DESC|ASC|WITH|CASE|WHEN|THEN|ELSE|END)\b/gi, '<span class="kw">$1</span>')
    .replace(/\b(\d+(?:\.\d+)?)\b(?![^<]*<\/span>)/g, '<span class="num">$1</span>');
}

// ---------- charts (hand-drawn SVG) ----------
const DEFS = `<defs>
  <pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><line x1="0" y1="0" x2="0" y2="6" stroke="var(--green)" stroke-width="1.6" opacity=".55"/></pattern>
  <pattern id="hatchRed" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><line x1="0" y1="0" x2="0" y2="6" stroke="var(--red)" stroke-width="1.6" opacity=".6"/></pattern></defs>`;

function barChart(cols, rows, chart) {
  const xi = cols.indexOf(chart.x), yi = cols.indexOf(chart.y);
  const data = rows.map((r) => [String(r[xi]), Number(r[yi])]);
  const max = Math.max(...data.map((d) => d[1]), 1);
  const rowH = 26, left = 150, w = 640, h = data.length * rowH + 10;
  const bars = data.map(([k, v], i) => {
    const bw = Math.max(2, (v / max) * (w - left - 90));
    return `<text x="${left - 8}" y="${i * rowH + 18}" text-anchor="end">${esc(k.length > 20 ? k.slice(0, 19) + "…" : k)}</text>
      <rect class="bar ${i === 0 ? "top" : ""}" x="${left}" y="${i * rowH + 5}" width="${bw}" height="${rowH - 9}" style="animation-delay:${i * 40}ms"/>
      <text x="${left + bw + 6}" y="${i * rowH + 18}">${esc(fmt(v))}</text>`;
  }).join("");
  return `<svg class="chart" viewBox="0 0 ${w} ${h}" role="img" aria-label="Bar chart of ${esc(chart.y)} by ${esc(chart.x)}">${DEFS}${bars}</svg>`;
}

function lineChart(cols, rows, chart) {
  const xi = cols.indexOf(chart.x), yi = cols.indexOf(chart.y);
  const data = rows.map((r) => [String(r[xi]), Number(r[yi])]);
  const w = 640, h = 240, pl = 64, pr = 16, pt = 16, pb = 34;
  const max = Math.max(...data.map((d) => d[1])) * 1.08 || 1, min = Math.min(0, ...data.map((d) => d[1]));
  const X = (i) => pl + (i / Math.max(data.length - 1, 1)) * (w - pl - pr);
  const Y = (v) => pt + (1 - (v - min) / (max - min)) * (h - pt - pb);
  const pts = data.map((d, i) => `${X(i)},${Y(d[1])}`).join(" ");
  const grid = [0, .25, .5, .75, 1].map((f) => { const v = min + f * (max - min); return `<line class="grid" x1="${pl}" x2="${w - pr}" y1="${Y(v)}" y2="${Y(v)}"/><text x="${pl - 6}" y="${Y(v) + 4}" text-anchor="end">${esc(fmt(Math.round(v)))}</text>`; }).join("");
  const step = Math.ceil(data.length / 8);
  const labels = data.map((d, i) => i % step ? "" : `<text x="${X(i)}" y="${h - 12}" text-anchor="middle">${esc(d[0])}</text>`).join("");
  const dots = data.map((d, i) => `<circle class="pt" cx="${X(i)}" cy="${Y(d[1])}" r="3.2"><title>${esc(d[0])}: ${esc(fmt(d[1]))}</title></circle>`).join("");
  return `<svg class="chart" viewBox="0 0 ${w} ${h}" role="img" aria-label="Line chart of ${esc(chart.y)} over ${esc(chart.x)}">${grid}
    <polygon class="area" points="${pl},${Y(min)} ${pts} ${X(data.length - 1)},${Y(min)}"/><polyline class="line" points="${pts}"/>${dots}${labels}</svg>`;
}

function renderChart(a) {
  const c = a.chart || {};
  if (c.type === "kpi") return `<div class="kpi"><span class="big">${esc(fmt(c.value))}</span><span class="cap">${esc(c.label.replace(/_/g, " "))}</span></div>`;
  if (c.type === "bar") return barChart(a.columns, a.rows, c);
  if (c.type === "line") return lineChart(a.columns, a.rows, c);
  return "";
}

function renderTable(cols, rows) {
  if (!cols.length) return "";
  const num = cols.map((_, i) => rows.length && rows.every((r) => typeof r[i] === "number"));
  const head = cols.map((c, i) => `<th style="${num[i] ? "text-align:right" : ""}">${esc(c.replace(/_/g, " "))}</th>`).join("");
  const body = rows.slice(0, 200).map((r) => `<tr>${r.map((v, i) => `<td class="${num[i] ? "n" : ""}">${esc(fmt(v))}</td>`).join("")}</tr>`).join("");
  return `<div class="ledger-wrap"><table class="ledger"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}

function toCSV(cols, rows) {
  const q = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  return [cols.map(q).join(","), ...rows.map((r) => r.map(q).join(","))].join("\n");
}

// ---------- entries ----------
function newEntry(question) {
  $(".empty")?.remove();
  const node = $("#entryTpl").content.firstElementChild.cloneNode(true);
  node.querySelector(".entry-no").textContent = `№ ${String(++entryCount).padStart(3, "0")}`;
  node.querySelector(".entry-q").textContent = question;
  node.querySelector(".entry-meta").innerHTML = `<span class="spin">✎</span> working`;
  $("#thread").appendChild(node);
  node.scrollIntoView({ behavior: "smooth", block: "nearest" });
  return node;
}

function fillEntry(node, a) {
  node.querySelector(".entry-meta").textContent = `${a.provider} · ${a.attempts} attempt${a.attempts === 1 ? "" : "s"} · ${Math.round(a.elapsed_ms)} ms`;
  node.querySelector(".pipeline").innerHTML = a.trace.map((t, i) => {
    const cls = t.status !== "ok" ? "fail" : t.step === "repair" ? "repair" : "ok";
    return `<li class="${cls}" style="animation-delay:${i * 110}ms" title="${esc(t.detail)}"><span class="dot">${ICON[t.step] || "•"}</span>${esc(t.step)}</li>`;
  }).join("");
  const body = node.querySelector(".entry-body");
  let html = "";
  if (a.sql) html += `<div class="sql-card"><div class="sql-actions"><button class="ghost small" data-act="copy">Copy</button><button class="ghost small" data-act="edit">Edit</button></div>${highlight(a.sql)}</div>`;
  if (!a.ok) {
    html += `<div class="err"><strong>Not answered.</strong> ${esc(a.error || "unknown error")}</div>`;
  } else {
    html += renderChart(a) + renderTable(a.columns, a.rows);
    html += `<div class="row-foot"><span>${a.rows.length} row${a.rows.length === 1 ? "" : "s"}</span><button class="ghost small" data-act="csv">Download CSV</button></div>`;
  }
  body.innerHTML = html;
  body.addEventListener("click", (e) => {
    const act = e.target.dataset.act;
    if (act === "copy") navigator.clipboard?.writeText(a.sql).then(() => (e.target.textContent = "Copied"));
    if (act === "edit") { switchTab("sql"); $("#sqlBox").value = a.sql; $("#sqlBox").focus(); }
    if (act === "csv") {
      const url = URL.createObjectURL(new Blob([toCSV(a.columns, a.rows)], { type: "text/csv" }));
      Object.assign(document.createElement("a"), { href: url, download: "querent-result.csv" }).click();
    }
  });
}

async function run(path, payload, label) {
  const node = newEntry(label);
  try { fillEntry(node, await api(path, { method: "POST", body: JSON.stringify(payload) })); }
  catch (err) { fillEntry(node, { ok: false, error: err.message, trace: [], attempts: 0, elapsed_ms: 0, provider: "—" }); }
  loadHistory();
}

// ---------- side panes ----------
function switchTab(name) {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
  document.querySelectorAll(".pane").forEach((p) => p.classList.toggle("active", p.id === `pane-${name}`));
}

async function loadHistory() {
  const items = await api(`/api/history?starred=${$("#starOnly").checked}`).catch(() => []);
  $("#history").innerHTML = items.map((h) => `<li data-q="${esc(h.question)}" data-sql="${esc(h.sql)}" data-src="${esc(h.provider)}">
    <span class="h-q ${h.ok ? "" : "h-bad"}">${esc(h.question)}</span>
    <button class="h-star ${h.starred ? "on" : ""}" data-id="${h.id}" title="Star">★</button>
    <span class="h-m">${new Date(h.at * 1000).toLocaleString()} · ${h.row_count} rows · ${esc(h.provider)}</span></li>`).join("") || `<p class="muted">No questions yet.</p>`;
}

async function loadSchema() {
  const s = await api("/api/schema");
  const tables = s.tables.map((t) => {
    const fk = Object.fromEntries(t.fks.map((f) => [f.column, `${f.ref_table}.${f.ref_column}`]));
    return `<details class="tbl"><summary>${esc(t.name)} <span>${fmt(t.rows)} rows</span></summary><ul>${t.columns.map((c) =>
      `<li><span class="${c.pk ? "pk" : fk[c.name] ? "fk" : ""}">${esc(c.name)}</span> ${esc(c.type.toLowerCase())}${fk[c.name] ? ` → ${esc(fk[c.name])}` : ""}</li>`).join("")}</ul></details>`;
  }).join("");
  const gl = Object.entries(s.glossary || {}).map(([k, v]) => `<div><strong>${esc(k)}</strong>: ${esc(v.means)}</div>`).join("");
  $("#schema").innerHTML = tables + (gl ? `<div class="gloss"><div class="label">Business glossary</div>${gl}</div>` : "");
}

function dial(pct) {
  const r = 38, c = 2 * Math.PI * r;
  return `<svg viewBox="0 0 96 96" width="96" height="96"><circle cx="48" cy="48" r="${r}" stroke="var(--paper-2)"/>
    <circle cx="48" cy="48" r="${r}" stroke="var(--red)" stroke-dasharray="${(pct / 100) * c} ${c}" transform="rotate(-90 48 48)" stroke-linecap="round"/>
    <text x="48" y="54" text-anchor="middle" style="font: italic 20px var(--serif); fill: var(--ink)">${pct}%</text></svg>`;
}

async function runEval() {
  const btn = $("#runEval"); btn.disabled = true; $("#evalOut").innerHTML = `<p class="muted"><span class="spin">◎</span> scoring…</p>`;
  try {
    const r = await api("/api/eval", { method: "POST" });
    $("#evalOut").innerHTML = `<div class="dial">${dial(r.accuracy)}<div><strong>${r.passed} of ${r.total}</strong> answers match the gold rows<br><span class="muted">${esc(r.provider)} on ${esc(r.dialect)}, ${r.seconds}s</span></div></div>` +
      r.results.map((x) => `<div class="ev"><b class="${x.pass ? "" : "x"}">${x.pass ? "✓" : "✗"}</b>${esc(x.question)}</div>`).join("");
  } catch (e) { $("#evalOut").innerHTML = `<div class="err">${esc(e.message)}</div>`; }
  btn.disabled = false;
}

// ---------- boot ----------
async function boot() {
  if (localStorage.getItem("querent-theme") === "night") document.body.classList.add("night");
  $("#themeBtn").onclick = () => { document.body.classList.toggle("night"); localStorage.setItem("querent-theme", document.body.classList.contains("night") ? "night" : "day"); };
  $("#aboutBtn").onclick = () => $("#about").showModal();
  document.querySelectorAll(".tab").forEach((t) => (t.onclick = () => switchTab(t.dataset.tab)));
  $("#askForm").onsubmit = (e) => { e.preventDefault(); const q = $("#question").value.trim(); if (q) { run("/api/ask", { question: q }, q); $("#question").value = ""; } };
  $("#runSql").onclick = () => { const sql = $("#sqlBox").value.trim(); if (sql) run("/api/sql", { sql }, "Hand-written SQL"); };
  $("#runEval").onclick = runEval;
  $("#starOnly").onchange = loadHistory;
  $("#clearHist").onclick = async () => { await api("/api/history", { method: "DELETE" }); loadHistory(); };
  $("#history").onclick = async (e) => {
    const star = e.target.closest(".h-star");
    if (star) { await api(`/api/history/${star.dataset.id}/star`, { method: "POST", body: JSON.stringify({ on: !star.classList.contains("on") }) }); return loadHistory(); }
    const li = e.target.closest("li");
    if (li && li.dataset.src === "manual") run("/api/sql", { sql: li.dataset.sql }, "Hand-written SQL");
    else if (li) run("/api/ask", { question: li.dataset.q }, li.dataset.q);
  };
  try {
    const info = await api("/api/info");
    $("#edition").textContent = `${info.database} · ${info.dialect} · ${info.tables} tables · ${info.provider} · ${info.read_only ? "read-only" : "writes allowed"}`;
  } catch { $("#edition").textContent = "API not reachable"; }
  const sugg = await api("/api/suggestions").catch(() => []);
  $("#suggestions").innerHTML = sugg.map((q) => `<button type="button" class="card-chip">${esc(q)}</button>`).join("");
  $("#suggestions").onclick = (e) => { const b = e.target.closest(".card-chip"); if (b) run("/api/ask", { question: b.textContent }, b.textContent); };
  loadHistory(); loadSchema();
}
boot();

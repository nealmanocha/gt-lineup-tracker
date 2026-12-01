// GT Lineup Lab — dashboard client (vanilla JS + Plotly)
const $ = (s) => document.querySelector(s);
const api = async (path, opts) => {
  const r = await fetch(path, opts);
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
};
const store = {
  get: (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } },
  set: (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch {} },
};
const fmt = (v, d = 1) => (v === null || v === undefined || Number.isNaN(v) ? "—" : Number(v).toFixed(d));
const signed = (v, d = 1) => (v === null || v === undefined ? "—" : `<span class="${v >= 0 ? "pos" : "neg"}">${v >= 0 ? "+" : ""}${Number(v).toFixed(d)}</span>`);
const pct = (v) => (v === null || v === undefined ? "—" : `${(100 * v).toFixed(1)}%`);
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
let S = { roster: [], newcomers: new Set() };

// ------------------------------------------------------------------ theme
const applyTheme = (t) => { if (t) document.documentElement.dataset.theme = t; else delete document.documentElement.dataset.theme; };
applyTheme(store.get("theme", null));
$("#theme").onclick = () => {
  const dark = document.documentElement.dataset.theme === "dark" ||
    (!document.documentElement.dataset.theme && matchMedia("(prefers-color-scheme: dark)").matches);
  const next = dark ? "light" : "dark";
  applyTheme(next); store.set("theme", next); rerender();
};

function layout(extra = {}) {
  return Object.assign({
    paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
    font: { family: "Inter, sans-serif", color: css("--text"), size: 12 },
    margin: { l: 50, r: 16, t: 10, b: 40 },
    xaxis: { gridcolor: css("--border"), zerolinecolor: css("--border") },
    yaxis: { gridcolor: css("--border"), zerolinecolor: css("--muted") },
    hoverlabel: { font: { family: "Inter" } }, showlegend: false,
  }, extra);
}
const plot = (el, data, lay = {}) => Plotly.react(el, data, layout(lay), { displayModeBar: false, responsive: true });

// ------------------------------------------------------------------ tabs
const renderers = {};
let current = store.get("tab", "overview");
function show(tab) {
  current = tab; store.set("tab", tab);
  document.querySelectorAll("nav button").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  document.querySelectorAll(".tab").forEach((s) => s.classList.toggle("active", s.id === tab));
  renderers[tab]?.();
}
document.querySelectorAll("nav button").forEach((b) => (b.onclick = () => show(b.dataset.tab)));
function rerender() { renderers[current]?.(); }

// ------------------------------------------------------------------ helpers
const shortName = (n) => { const p = n.split(" "); return p.length > 1 ? `${p[0][0]}. ${p.slice(1).join(" ")}` : n; };
const lineupChips = (lid) => `<div class="lineup-names">${lid.split(" | ").map((p) =>
  `<span class="chip ${S.newcomers.has(p) ? "new" : ""}" title="${p}">${shortName(p)}</span>`).join("")}</div>`;
const lineupShort = (lid) => lid.split(" | ").map((p) => p.split(" ").slice(-1)[0]).join(" · ");

function table(el, rows, cols, opts = {}) {
  const key = el.id + ":sort";
  let sort = store.get(key, opts.sort || null);
  const draw = () => {
    let r = [...rows];
    if (sort) r.sort((a, b) => ((b[sort.k] ?? -1e9) - (a[sort.k] ?? -1e9)) * (sort.asc ? -1 : 1));
    el.innerHTML = `<thead><tr>${cols.map((c) => `<th data-k="${c.k}" title="${c.tip || ""}">${c.t}${sort?.k === c.k ? (sort.asc ? " ▲" : " ▼") : ""}</th>`).join("")}</tr></thead>
      <tbody>${r.map((row, i) => `<tr data-i="${rows.indexOf(row)}" class="${opts.onClick ? "clickable" : ""}">${cols.map((c) => `<td>${c.f ? c.f(row[c.k], row) : row[c.k] ?? "—"}</td>`).join("")}</tr>`).join("")}</tbody>`;
    el.querySelectorAll("th").forEach((th) => (th.onclick = () => {
      const k = th.dataset.k; sort = sort?.k === k ? { k, asc: !sort.asc } : { k, asc: false };
      store.set(key, sort); draw();
    }));
    if (opts.onClick) el.querySelectorAll("tbody tr").forEach((tr) => (tr.onclick = () => opts.onClick(rows[+tr.dataset.i])));
  };
  draw();
}

// ------------------------------------------------------------------ overview
renderers.overview = async () => {
  const [sum, lu, pl] = await Promise.all([api("/api/summary"), api("/api/lineups?min_poss=10"), api("/api/players")]);
  $("#kpis").innerHTML = [
    ["Games", sum.games, ""], ["Possessions", sum.possessions?.toLocaleString(), ""],
    ["Off. rating", fmt(sum.ortg), ""], ["Def. rating", fmt(sum.drtg), ""],
    ["Net rating", (sum.net >= 0 ? "+" : "") + fmt(sum.net), sum.net >= 0 ? "pos" : "neg"],
    ["5-man units used", sum.lineups_used, ""],
  ].map(([l, v, c]) => `<div class="kpi glass"><div class="l">${l}</div><div class="v ${c}">${v}</div></div>`).join("");
  const maxMin = Math.max(...lu.map((r) => r.minutes || 0));
  const gem = (r) => r.minutes <= Math.max(15, 0.3 * maxMin) && r.poss >= 25 && r.adj_net > 0 && r.net > 0 && r.synergy > 3;
  plot("landscape", [{
    type: "scatter", mode: "markers", x: lu.map((r) => r.minutes), y: lu.map((r) => r.adj_net),
    text: lu.map((r) => `${lineupShort(r.lineup_id)}<br>${r.poss} poss · raw net ${fmt(r.net)} · synergy ${fmt(r.synergy)}`),
    hovertemplate: "%{text}<br>Adj Net %{y:.1f}<extra></extra>",
    marker: { size: lu.map((r) => 6 + Math.sqrt(r.poss) * 0.9), color: lu.map((r) => (gem(r) ? css("--gold-bright") : "#5b8fd0")),
      opacity: 0.7, line: { width: 1, color: css("--bg") } },
  }], { xaxis: { title: "Minutes together", type: "log", gridcolor: css("--border") }, yaxis: { title: "Adjusted net / 100", gridcolor: css("--border"), zerolinecolor: css("--muted") } });
  const pls = [...pl].filter((p) => p.poss > 50).sort((a, b) => a.net_impact - b.net_impact);
  plot("impact", [
    { type: "bar", orientation: "h", name: "Offense", y: pls.map((p) => p.player), x: pls.map((p) => p.o_impact), marker: { color: css("--gold") } },
    { type: "bar", orientation: "h", name: "Defense", y: pls.map((p) => p.player), x: pls.map((p) => p.d_impact), marker: { color: "#3a6ea5" } },
  ], { barmode: "relative", showlegend: true, legend: { orientation: "h", y: 1.08 }, margin: { l: 120, r: 16, t: 20, b: 30 } });
  $("#banner").innerHTML = sum.issues ? `⚠️ ${sum.issues} data-quality notes from the parser — see <b>Data &amp; Tags</b>.` :
    `✓ Parser found no lineup inconsistencies. Gold-outlined chips mark newcomers (transfers + freshmen).`;
};

// ------------------------------------------------------------------ lineups
const lineupCols = [
  { k: "lineup_id", t: "Lineup", f: (v) => lineupChips(v) },
  { k: "minutes", t: "Min", f: (v) => fmt(v, 0) }, { k: "poss", t: "Poss", f: (v) => fmt(v, 0) },
  { k: "ortg", t: "ORtg", f: (v) => fmt(v) }, { k: "drtg", t: "DRtg", f: (v) => fmt(v) },
  { k: "net", t: "Net", f: (v) => signed(v) },
  { k: "x_net", t: "xNet", tip: "Expected from individual impacts", f: (v) => fmt(v) },
  { k: "synergy", t: "Synergy", tip: "Shrunk residual: better/worse than the parts", f: (v) => signed(v) },
  { k: "adj_net", t: "Adj Net", tip: "xNet + shrunk synergy = best estimate of true net", f: (v) => signed(v) },
  { k: "plus_minus", t: "+/-", f: (v) => signed(v, 0) },
  { k: "three_rate", t: "3PA%", f: (v) => fmt(v) }, { k: "tov_pct", t: "TOV%", f: (v) => fmt(v) },
  { k: "opp_tov_pct", t: "Forced TOV%", f: (v) => fmt(v) },
];
const lf = store.get("lineupFilters", { situation: "all", defense: "", game: "", min_poss: 30 });
renderers.lineups = async () => {
  ["situation", "defense", "game"].forEach((k) => ($(`#f-${k}`).value = lf[k]));
  $("#f-minposs").value = lf.min_poss;
  const q = new URLSearchParams(lf);
  const rows = await api(`/api/lineups?${q}`);
  $("#lineup-count").textContent = `${rows.length} units`;
  table($("#lineup-table"), rows, lineupCols, { sort: { k: "poss", asc: false }, onClick: (r) => { store.set("spLineup", r.lineup_id); show("spacing"); } });
};
["situation", "defense", "game"].forEach((k) => ($(`#f-${k}`).onchange = (e) => { lf[k] = e.target.value; store.set("lineupFilters", lf); renderers.lineups(); }));
$("#f-minposs").onchange = (e) => { lf.min_poss = +e.target.value; store.set("lineupFilters", lf); renderers.lineups(); };

// ------------------------------------------------------------------ synergy
renderers.synergy = async () => {
  const { pairs, players } = await api("/api/pairs");
  const idx = Object.fromEntries(players.map((p, i) => [p, i]));
  const z = players.map(() => players.map(() => null)), txt = players.map(() => players.map(() => ""));
  pairs.forEach((p) => {
    const [i, j] = [idx[p.player_a], idx[p.player_b]];
    z[i][j] = z[j][i] = p.synergy;
    txt[i][j] = txt[j][i] = `${p.player_a} + ${p.player_b}<br>Synergy ${fmt(p.synergy)} · Net together ${fmt(p.net)}<br>${p.poss} poss · apart ${pct(p.apart_share)}`;
  });
  const lim = Math.max(4, ...pairs.map((p) => Math.abs(p.synergy)));
  plot("pair-heat", [{ type: "heatmap", x: players.map(shortName), y: players.map(shortName), z, text: txt, hovertemplate: "%{text}<extra></extra>",
    zmin: -lim, zmax: lim, hoverongaps: false, colorscale: [[0, "#c2413b"], [0.5, css("--bg2")], [1, "#1f8a5b"]], xgap: 2, ygap: 2,
    colorbar: { title: "per 100", thickness: 10 } }],
    { margin: { l: 110, r: 10, t: 10, b: 110 }, xaxis: { tickangle: -45, showgrid: false, zeroline: false }, yaxis: { autorange: "reversed", showgrid: false, zeroline: false } });
  table($("#pair-table"), pairs, [
    { k: "player_a", t: "Pair", f: (v, r) => `${shortName(r.player_a)} + ${shortName(r.player_b)}` },
    { k: "synergy", t: "Synergy", f: (v) => signed(v) }, { k: "synergy_off", t: "Off", f: (v) => signed(v) },
    { k: "synergy_def", t: "Def", f: (v) => signed(v) }, { k: "net", t: "Net together", f: (v) => fmt(v) },
    { k: "poss", t: "Poss" }, { k: "apart_share", t: "Apart", f: (v) => pct(v) },
  ], { sort: { k: "synergy", asc: false } });
};

// ------------------------------------------------------------------ newcomers
let NC = null;
renderers.newcomers = async () => {
  NC = NC || await api("/api/newcomers");
  const only = $("#nc-only").checked;
  const players = NC.summary.filter((p) => !only || p.status !== "returner");
  const sel = $("#nc-player"), saved = store.get("ncPlayer", players[0]?.player);
  sel.innerHTML = players.map((p) => `<option ${p.player === saved ? "selected" : ""}>${p.player}</option>`).join("");
  $("#nc-cards").innerHTML = players.map((p) => `
    <div class="mini" data-p="${p.player}" style="cursor:pointer">
      <div class="row"><b>${p.player}</b><span class="chip ${p.status !== "returner" ? "new" : ""}">${p.status}</span></div>
      <div class="big">${signed(p.plus_minus, 0)} <span class="hint">season +/-</span></div>
      <div class="row">Minutes <b>${fmt(p.minutes, 0)}</b></div>
      <div class="row">TOV / 100 <b>${fmt(p.tov_per100)} ${trendArrow(p.trend_tov, true)}</b></div>
      <div class="row">TOV vs press / 100 <b>${fmt(p.press_tov_rate)}</b></div>
      <div class="row">TS% <b>${pct(p.ts_pct)}</b></div>
      <div class="row">Off-ball share of pts <b>${pct(p.offball_share)}</b></div>
      <div class="row">Def rotation grade <b>${fmt(p.def_grade, 2)} ${trendArrow(p.trend_def_grade)}</b></div>
      <div class="row">Shot-zone consistency <b>${fmt(p.shot_consistency, 2)}</b></div>
    </div>`).join("");
  document.querySelectorAll("#nc-cards .mini").forEach((c) => (c.onclick = () => { store.set("ncPlayer", c.dataset.p); renderers.newcomers(); }));
  drawNewcomer(sel.value);
};
const trendArrow = (t, lowerBetter = false) => {
  if (t === null || t === undefined) return "";
  const good = lowerBetter ? t < 0 : t > 0;
  return `<span class="${good ? "pos" : "neg"}" title="trend per game ${fmt(t, 3)}">${t > 0 ? "↗" : "↘"}</span>`;
};
function drawNewcomer(name) {
  const g = NC.trajectory.filter((r) => r.player === name);
  const x = g.map((r) => r.game_num);
  const games = g.map((r) => r.game_id.split("_")[1]);
  const base = { x, customdata: games, hovertemplate: "G%{x} vs %{customdata}: %{y:.2f}<extra></extra>" };
  plot("nc-pm", [
    { ...base, type: "bar", y: g.map((r) => r.plus_minus), marker: { color: g.map((r) => (r.plus_minus >= 0 ? css("--pos") : css("--neg"))) }, opacity: 0.55 },
    { ...base, type: "scatter", mode: "lines", y: g.map((r) => r.cum_plus_minus), yaxis: "y2", line: { color: css("--gold-bright"), width: 3 } },
  ], { xaxis: { title: "Game #" }, yaxis2: { overlaying: "y", side: "right", title: "cumulative", showgrid: false } });
  plot("nc-tov", [
    { ...base, type: "scatter", mode: "markers", y: g.map((r) => r.tov_per100), marker: { color: css("--muted"), size: 6 } },
    { ...base, type: "scatter", mode: "lines", y: g.map((r) => r.tov_per100_roll3), line: { color: css("--accent"), width: 3 } },
  ], { xaxis: { title: "Game #" } });
  plot("nc-def", [
    { ...base, type: "scatter", mode: "markers", y: g.map((r) => r.def_grade), marker: { color: css("--muted"), size: 6 } },
    { ...base, type: "scatter", mode: "lines", y: g.map((r) => r.def_grade_roll3), line: { color: css("--gold"), width: 3 } },
  ], { xaxis: { title: "Game #" }, yaxis: { range: [0, 1], gridcolor: css("--border") } });
  const elev = NC.elevation.filter((r) => r.newcomer === name);
  table($("#nc-elev"), elev, [
    { k: "returner", t: "Returner" }, { k: "net_with", t: `With ${shortName(name)}`, f: (v) => fmt(v) },
    { k: "net_without", t: "Without", f: (v) => fmt(v) }, { k: "lift", t: "Lift", f: (v) => signed(v) },
    { k: "poss_with", t: "Poss with" },
  ], { sort: { k: "lift", asc: false } });
}
$("#nc-player").onchange = (e) => { store.set("ncPlayer", e.target.value); drawNewcomer(e.target.value); };
$("#nc-only").onchange = () => renderers.newcomers();

// ------------------------------------------------------------------ spacing
function courtShapes() {
  // NCAA men's half court, feet, basket at (0,0). 3-pt line 22' 1 3/4", corners 21' 8".
  const c = css("--muted"), line = { color: c, width: 1.5 };
  const arc = (r, a0, a1, cy = 0, n = 60) => {
    let p = "";
    for (let i = 0; i <= n; i++) { const a = a0 + (a1 - a0) * i / n; p += `${i ? "L" : "M"}${(r * Math.cos(a)).toFixed(2)},${(cy + r * Math.sin(a)).toFixed(2)}`; }
    return p;
  };
  const corner = 21.65, r3 = 22.146, ya = Math.sqrt(r3 * r3 - corner * corner), a3 = Math.atan2(ya, corner);
  return [
    { type: "rect", x0: -25, x1: 25, y0: -5.25, y1: 41.75, line },
    { type: "rect", x0: -6, x1: 6, y0: -5.25, y1: 13.75, line },
    { type: "path", path: arc(6, 0, Math.PI, 13.75), line },
    { type: "circle", x0: -0.75, x1: 0.75, y0: -0.75, y1: 0.75, line: { color: css("--gold-bright"), width: 2 } },
    { type: "line", x0: -3, x1: 3, y0: -1.25, y1: -1.25, line },
    { type: "line", x0: -corner, x1: -corner, y0: -5.25, y1: ya, line },
    { type: "line", x0: corner, x1: corner, y0: -5.25, y1: ya, line },
    { type: "path", path: arc(r3, a3, Math.PI - a3), line },
    { type: "path", path: arc(4, 0, Math.PI), line: { color: c, width: 1, dash: "dot" } },
  ];
}
renderers.spacing = async () => {
  const rows = await api("/api/lineups?min_poss=40");
  rows.sort((a, b) => b.poss - a.poss);
  const opts = rows.map((r) => `<option value="${r.lineup_id}">${lineupShort(r.lineup_id)} (${r.poss} poss, net ${fmt(r.net)})</option>`).join("");
  $("#sp-lineup").innerHTML = `<option value="">All GT shots</option>` + opts;
  $("#sp-compare").innerHTML = `<option value="">— none —</option><option value="__team">Team average</option>` + opts;
  $("#sp-lineup").value = store.get("spLineup", "");
  if (!$("#sp-lineup").value) $("#sp-lineup").value = "";
  $("#sp-compare").value = store.get("spCompare", "__team");
  drawSpacing();
};
async function drawSpacing() {
  const lid = $("#sp-lineup").value, cmp = $("#sp-compare").value;
  const [a, b] = await Promise.all([api(`/api/shots?lineup_id=${encodeURIComponent(lid)}`),
    cmp ? api(`/api/shots?lineup_id=${cmp === "__team" ? "" : encodeURIComponent(cmp)}`) : null]);
  $("#sp-title").textContent = lid ? `Shot map — ${lineupShort(lid)}` : "Shot map — all GT shots";
  const made = a.shots.filter((s) => s.made), miss = a.shots.filter((s) => !s.made);
  plot("sp-court", [
    { type: "histogram2dcontour", x: a.shots.map((s) => s.x), y: a.shots.map((s) => s.y), ncontours: 14, showscale: false,
      colorscale: [[0, "rgba(0,0,0,0)"], [0.25, "rgba(179,163,105,0.25)"], [1, "rgba(234,170,0,0.85)"]], contours: { coloring: "fill", showlines: false }, hoverinfo: "skip" },
    { type: "scatter", mode: "markers", x: miss.map((s) => s.x), y: miss.map((s) => s.y), text: miss.map((s) => s.player), hovertemplate: "%{text} — miss<extra></extra>",
      marker: { symbol: "x-thin", size: 6, line: { width: 1.5, color: css("--neg") }, opacity: 0.6 } },
    { type: "scatter", mode: "markers", x: made.map((s) => s.x), y: made.map((s) => s.y), text: made.map((s) => s.player), hovertemplate: "%{text} — make<extra></extra>",
      marker: { size: 6, color: css("--pos"), opacity: 0.75 } },
  ], { shapes: courtShapes(), margin: { l: 10, r: 10, t: 10, b: 10 },
    xaxis: { range: [-25.5, 25.5], visible: false, scaleanchor: "y", fixedrange: true }, yaxis: { range: [-6, 42], visible: false, fixedrange: true } });
  const si = a.spacing_index || {};
  $("#sp-stats").innerHTML = `<span>FGA <b>${a.fga}</b></span><span>3PA rate <b>${pct(a.three_rate)}</b></span><span>Rim rate <b>${pct(a.rim_rate)}</b></span>
    <span>Avg shot dist <b>${fmt(si.avg_shot_dist)} ft</b></span><span>Lateral spread <b>${fmt(si.lateral_spread)} ft</b></span>`;
  const zl = a.zones.map((z) => z.shot_zone.replace("_", " "));
  const series = [{ type: "bar", name: "This unit", x: zl, y: a.zones.map((z) => z.freq), marker: { color: css("--gold-bright") } }];
  const pps = [{ type: "bar", name: "This unit", x: zl, y: a.zones.map((z) => z.pps), marker: { color: css("--gold-bright") } }];
  if (b) {
    series.push({ type: "bar", name: cmp === "__team" ? "Team" : "Compare", x: zl, y: b.zones.map((z) => z.freq), marker: { color: "#5b8fd0" } });
    pps.push({ type: "bar", name: cmp === "__team" ? "Team" : "Compare", x: zl, y: b.zones.map((z) => z.pps), marker: { color: "#5b8fd0" } });
  }
  plot("sp-zones", series, { showlegend: !!b, legend: { orientation: "h", y: 1.12 }, yaxis: { tickformat: ".0%", gridcolor: css("--border") } });
  plot("sp-pps", pps, { showlegend: !!b, legend: { orientation: "h", y: 1.12 } });
}
$("#sp-lineup").onchange = (e) => { store.set("spLineup", e.target.value); drawSpacing(); };
$("#sp-compare").onchange = (e) => { store.set("spCompare", e.target.value); drawSpacing(); };

// ------------------------------------------------------------------ gems
renderers.gems = async () => {
  const gems = await api("/api/gems");
  $("#gem-cards").innerHTML = gems.length ? gems.map((g) => `
    <div class="mini">
      ${lineupChips(g.lineup_id)}
      <div class="big" style="margin-top:8px">${signed(g.adj_net)} <span class="hint">adj net</span></div>
      <div class="row">Minutes together <b>${fmt(g.minutes, 1)}</b></div>
      <div class="row">Possessions <b>${fmt(g.poss, 0)}</b></div>
      <div class="row">Raw net <b>${fmt(g.net)}</b></div>
      <div class="row">Synergy <b>${signed(g.synergy)}</b></div>
      <div class="row">Forced TOV% <b>${fmt(g.opp_tov_pct)}</b></div>
      <div class="row">3PA rate <b>${fmt(g.three_rate)}%</b></div>
    </div>`).join("") : `<p class="hint">No low-minute units clear the bar yet.</p>`;
};

// ------------------------------------------------------------------ matchup
const WEIGHT_LABELS = { rebounding: "Rebounding", size: "Size", defense: "Defensive impact", shooting: "3-pt spacing", ball_security: "Ball security", vs_zone: "Production vs zone" };
let PROFILES = [];
function weightSliders(w) {
  $("#mu-weights").innerHTML = Object.entries(WEIGHT_LABELS).map(([k, l]) =>
    `<label class="row">${l} <input type="range" min="0" max="1" step="0.1" data-w="${k}" value="${w[k] ?? 0}" style="width:130px"></label>`).join("");
}
renderers.matchup = async () => {
  if (!$("#mu-profile").options.length) {
    $("#mu-profile").innerHTML = PROFILES.map((p) => `<option>${p}</option>`).join("");
    $("#mu-profile").value = store.get("muProfile", "interior");
    await runMatchup(true);
  }
};
async function runMatchup(resetWeights = false) {
  const profile = $("#mu-profile").value;
  const weights = {};
  if (!resetWeights) document.querySelectorAll("[data-w]").forEach((i) => (weights[i.dataset.w] = +i.value));
  const res = await api("/api/matchup", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({
    profile, weights, constraints: { min_shooters: +$("#mu-shooters").value, min_guards: +$("#mu-guards").value, max_bigs: +$("#mu-bigs").value } }) });
  if (resetWeights) weightSliders(res.profile);
  table($("#mu-table"), res.results, [
    { k: "lineup_id", t: "Lineup", f: (v) => lineupChips(v) },
    { k: "score", t: "Score", f: (v) => fmt(v) }, { k: "base_impact", t: "Talent", tip: "Sum of ridge net impacts", f: (v) => signed(v) },
    { k: "fit", t: "Profile fit", f: (v) => signed(v, 2) }, { k: "shooters", t: "Shooters" },
    { k: "avg_height", t: "Avg ht", f: (v) => `${Math.floor(v / 12)}'${(v % 12).toFixed(1)}"` },
    { k: "observed_poss", t: "Observed poss", f: (v) => (v ? v : `<span class="hint">never played</span>`) },
    { k: "observed_net", t: "Observed net", f: (v) => (v === null ? "—" : signed(v)) },
  ], { sort: { k: "score", asc: false } });
}
$("#mu-profile").onchange = (e) => { store.set("muProfile", e.target.value); runMatchup(true); };
$("#mu-run").onclick = () => runMatchup(false);

// ------------------------------------------------------------------ data & tags
renderers.data = async () => {
  const [tags, issues, counts] = await Promise.all([api("/api/schemes"), api("/api/issues"), api("/api/tags")]);
  table($("#tag-table"), tags, [
    { k: "game_id", t: "Game" }, { k: "period", t: "Per" }, { k: "clock", t: "Clock" }, { k: "scheme", t: "Scheme" },
    { k: "tagged_by", t: "By" }, { k: "id", t: "", f: (v) => `<button class="del" data-del="${v}" title="Delete">✕</button>` },
  ]);
  document.querySelectorAll("[data-del]").forEach((b) => (b.onclick = async (e) => {
    e.stopPropagation(); await api(`/api/schemes/${b.dataset.del}`, { method: "DELETE" }); invalidate(); renderers.data();
  }));
  table($("#tagcount-table"), counts, [{ k: "tag", t: "Tag" }, { k: "possessions", t: "Possessions" }]);
  $("#issues").innerHTML = issues.length ? issues.slice(0, 200).map((i) => `<li>${i}</li>`).join("") : "<li>None 🎉</li>";
};
$("#tag-form").onsubmit = async (e) => {
  e.preventDefault();
  const body = Object.fromEntries(new FormData(e.target)); body.period = +body.period;
  try { await api("/api/schemes", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }); e.target.clock.value = ""; invalidate(); renderers.data(); }
  catch (err) { alert(err.message); }
};
$("#upload-form").onsubmit = async (e) => {
  e.preventDefault();
  $("#upload-result").textContent = "Uploading…";
  try {
    const r = await api("/api/upload", { method: "POST", body: new FormData(e.target) });
    $("#upload-result").innerHTML = `Loaded ${r.events} events for ${r.games.join(", ")}. ${r.unparsed.length ? `<b>${r.unparsed.length} lines need review.</b>` : ""}`;
    invalidate(); await boot();
  } catch (err) { $("#upload-result").textContent = "Error: " + err.message; }
};
function invalidate() { NC = null; }
$("#refresh").onclick = async (e) => {
  const b = e.currentTarget; b.disabled = true; b.textContent = "↻ Updating…";
  try {
    const r = await api("/api/refresh", { method: "POST" });
    b.textContent = `✓ ${r.games} games`;
    invalidate(); $("#mu-profile").innerHTML = ""; await boot();
  } catch (err) { b.textContent = "↻ Update failed"; alert(err.message); }
  setTimeout(() => { b.textContent = "↻ Update games"; b.disabled = false; }, 4000);
};

// ------------------------------------------------------------------ boot
async function boot() {
  const sum = await api("/api/summary");
  S.roster = sum.roster || [];
  S.newcomers = new Set(S.roster.filter((r) => r.status && r.status !== "returner").map((r) => r.player));
  PROFILES = sum.profiles || [];
  const src = sum.sources || [];
  $("#footer").textContent = "Possession-based ratings per 100. " + (src.includes("synthetic")
    ? "Showing the SYNTHETIC demo season — not real players or games."
    : `Data: ${src.map((s) => (s === "espn" ? "ESPN play-by-play" : s)).join(", ")} · ${sum.games} games.`);
  $("#f-situation").innerHTML = (sum.situations || []).map((s) => `<option value="${s}">${s}</option>`).join("");
  const schemes = sum.schemes || [];
  $("#f-defense").innerHTML = `<option value="">All</option><option value="zone">Any zone</option><option value="man">Any man</option>` + schemes.map((s) => `<option>${s}</option>`).join("");
  $("#tag-scheme").innerHTML = schemes.map((s) => `<option>${s}</option>`).join("");
  const games = sum.game_list || [];
  const gopts = games.map((g) => `<option value="${g.game_id}">${g.game_date} · ${g.opponent}</option>`).join("");
  $("#f-game").innerHTML = `<option value="">Season</option>` + gopts;
  $("#tag-game").innerHTML = gopts;
  show(current);
}
boot().catch((e) => { document.querySelector("main").innerHTML = `<div class="card glass">Couldn't reach the API: ${e.message}. Run <code>lineup-tracker demo</code> then <code>lineup-tracker serve</code>.</div>`; });

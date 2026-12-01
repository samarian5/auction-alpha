/* Auction Alpha dashboard — vanilla JS, no build step. */
(() => {
  "use strict";

  const state = {
    data: null,
    q: "",
    status: new Set(),
    country: "",
    source: "",
    minScore: 0,
    sort: "score",
  };

  const $ = (s) => document.querySelector(s);
  const money = (n) => {
    const v = Number(n || 0);
    return (v < 0 ? "-€" : "€") + Math.abs(v).toLocaleString("en-GB", { maximumFractionDigits: 0 });
  };
  const money2 = (n) => {
    const v = Number(n || 0);
    return (v < 0 ? "-€" : "€") + Math.abs(v).toLocaleString("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  };
  const pct = (n) => Math.round(Number(n || 0) * 100) + "%";
  const esc = (s) =>
    String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const STATUS_LABEL = {
    ACTIONABLE: "actionable",
    WATCHING: "watching",
    NEEDS_REVIEW: "review",
    VALUED: "valued",
    REJECTED: "rejected",
    EXPIRED: "expired",
    DISCOVERY: "discovery",
  };
  const TIER_LABEL = {
    1: "T1 · executable quote",
    2: "T2 · confirmed sales",
    3: "T3 · auction hammer",
    4: "T4 · asking prices",
    5: "T5 · retail offers",
    6: "T6 · salvage",
    7: "T7 · estimate only",
  };
  const KIND_LABEL = {
    CONFIRMED_SALE: "SALE",
    BUYBACK_QUOTE: "QUOTE",
    ACTIVE_ASK: "ASK",
    RETAIL_OFFER: "RETAIL",
    CONFIRMED_HAMMER: "HAMMER",
    SALVAGE_QUOTE: "SALVAGE",
  };

  function relTime(hours) {
    if (hours === null || hours === undefined) return "—";
    if (hours < 0) return "closed";
    if (hours < 1) return Math.max(1, Math.round(hours * 60)) + "m";
    if (hours < 24) return Math.floor(hours) + "h " + Math.round((hours % 1) * 60) + "m";
    return Math.floor(hours / 24) + "d " + Math.round(hours % 24) + "h";
  }

  async function load() {
    try {
      const demo = new URLSearchParams(location.search).has("demo");
      const file = demo ? "data/demo.json" : "data/opportunities.json";
      const res = await fetch(file + "?v=" + Date.now(), { cache: "no-store" });
      if (!res.ok) throw new Error("HTTP " + res.status);
      state.data = await res.json();
    } catch (err) {
      $("#rows").innerHTML = "";
      $("#empty").classList.remove("hidden");
      $("#empty").innerHTML =
        "<h3>No evaluation yet</h3><p>Run <code>python -m auction_alpha.cli run</code> to build the dashboard.</p>";
      $("#result-count").textContent = "0 lots";
      return;
    }
    const { meta, stats, opportunities } = state.data;
    if (meta.mode === "demo") $("#demo-banner").classList.remove("hidden");
    $("#generated").textContent = (meta.generated_at || "").slice(0, 16).replace("T", " ");
    $("#model").textContent = "v" + meta.model_version;
    $("#policy").textContent = `ROI ${pct(meta.target_roi)} · min €${meta.min_profit_eur}`;
    $("#footer-stamp").textContent = "data " + (meta.generated_at || "").slice(0, 10);
    renderKPIs(stats);
    renderInsight(meta, stats);
    buildFilters(opportunities, stats);
    render();
  }

  function renderKPIs(s) {
    const kpis = [
      { label: "lots evaluated", value: s.lots, sub: `${s.auctions ? `${s.auctions} auctions · ` : ""}${s.shown ?? s.lots} shown · ${Object.entries(s.sources || {}).map(([k, v]) => `${k} ${v}`).join(" · ")}`, hot: false },
      { label: "actionable", value: s.actionable, sub: "all hard gates passed", hot: s.actionable > 0 },
      { label: "expected profit", value: money(s.expected_profit), sub: "if won at current bids", hot: false },
      { label: "capital at ceilings", value: money(s.capital_at_ceilings), sub: "sum of max bids", hot: false },
    ];
    $("#kpis").innerHTML = kpis
      .map(
        (k) => `<div class="kpi ${k.hot ? "hot" : ""}">
          <div class="label">${esc(k.label)}</div>
          <div class="value">${esc(k.value)}</div>
          <div class="sub">${esc(k.sub || "")}</div>
        </div>`
      )
      .join("");
  }

  function renderInsight(meta, s) {
    let pill = "evidence";
    let text = "";
    if (meta.mode === "demo") {
      pill = "demo";
      text =
        "Synthetic dataset. The engine is running end-to-end; <b>run a live scan</b> and add real comparables to populate this board with actual auctions.";
    } else if (s.actionable === 0) {
      pill = "review needed";
      text =
        `<b>No lot passes every gate yet.</b> ${s.discovery || 0} discovered lots have no market evidence for their exact model; they are listed with the <b>discovery</b> chip and no profit figure. Adding verified sold prices or a dealer quote to <code>data/seed/comps.csv</code> / <code>quotes.csv</code>, or eBay API secrets, is what turns them into real valuations.`;
    } else {
      const top = state.data.opportunities.find((r) => r.status === "ACTIONABLE");
      text = `<b>${s.actionable} lot${s.actionable > 1 ? "s" : ""} pass every gate.</b> Highest-ranked: ${esc(
        (top && top.title) || ""
      )} — ceiling ${money(top && top.max_bid)} against a current bid of ${money(top && top.current_bid)}.`;
    }
    $("#insight").innerHTML = `<span class="pill">${esc(pill)}</span><div>${text}</div>`;
  }

  function buildFilters(rows, stats) {
    const counts = stats.status_counts || {};
    const order = ["ACTIONABLE", "WATCHING", "VALUED", "NEEDS_REVIEW", "REJECTED", "DISCOVERY"];
    $("#status-chips").innerHTML = order
      .filter((s) => counts[s])
      .map(
        (s) =>
          `<button class="chip ${state.status.has(s) ? "on" : ""}" data-status="${s}">${esc(
            STATUS_LABEL[s]
          )} ${counts[s]}</button>`
      )
      .join("");
    const countries = [...new Set(rows.map((r) => r.country).filter(Boolean))].sort();
    $("#country").innerHTML =
      '<option value="">all</option>' + countries.map((c) => `<option value="${esc(c)}">${esc(c.toUpperCase())}</option>`).join("");
    const sources = [...new Set(rows.map((r) => r.source).filter(Boolean))].sort();
    $("#source").innerHTML =
      '<option value="">all</option>' + sources.map((c) => `<option value="${esc(c)}">${esc(c)}</option>`).join("");
  }

  function filtered() {
    let rows = (state.data.opportunities || []).slice();
    if (state.status.size) rows = rows.filter((r) => state.status.has(r.status));
    if (state.country) rows = rows.filter((r) => r.country === state.country);
    if (state.source) rows = rows.filter((r) => r.source === state.source);
    if (state.q) {
      const q = state.q.toLowerCase();
      rows = rows.filter((r) => {
        const hay = [r.title, r.product && r.product.brand, r.product && r.product.mpn, r.product && r.product.family, r.auction_name]
          .filter(Boolean)
          .join(" ")
          .toLowerCase();
        return hay.includes(q);
      });
    }
    rows = rows.filter((r) => (r.score || 0) >= state.minScore);
    const by = {
      score: (a, b) => b.score - a.score,
      profit: (a, b) => b.profit - a.profit,
      roi: (a, b) => b.roi - a.roi,
      headroom: (a, b) => (b.max_bid ? b.headroom : -1) - (a.max_bid ? a.headroom : -1),
      closing: (a, b) => (a.hours_left ?? 1e9) - (b.hours_left ?? 1e9),
      confidence: (a, b) => b.confidence - a.confidence,
    };
    const rank = { ACTIONABLE: 0, VALUED: 1, WATCHING: 2, NEEDS_REVIEW: 3, REJECTED: 4, DISCOVERY: 5 };
    if (state.sort === "score") {
      rows.sort((a, b) => (rank[a.status] ?? 9) - (rank[b.status] ?? 9) || b.score - a.score);
    } else {
      rows.sort(by[state.sort] || by.score);
    }
    return rows;
  }

  function render() {
    const rows = filtered();
    $("#result-count").textContent = `${rows.length} of ${state.data.opportunities.length} lots`;
    $("#empty").classList.toggle("hidden", rows.length > 0);
    $("#rows").innerHTML = rows
      .map((r) => {
        const urgent = r.hours_left !== null && r.hours_left < 12;
        const closed = r.hours_left !== null && r.hours_left < 0;
        const profitClass = r.profit > 0 ? "pos" : "neg";
        return `<tr data-id="${esc(r.id)}">
          <td class="c-score"><div class="score-wrap">
            <div class="score-bar"><div class="score-fill" style="width:${Math.max(2, Math.min(100, r.score))}%"></div></div>
            <span class="score-num">${Math.round(r.score)}</span></div></td>
          <td class="c-lot">
            <span class="lot-title">${esc(r.title)}</span>
            <div class="lot-sub">
              <span>${esc(r.source)}</span><span>·</span><span>${esc((r.country || "").toUpperCase())}</span>
              ${r.product && r.product.mpn ? `<span>·</span><span class="mpn">${esc(r.product.mpn)}</span>` : ""}
              ${r.quantity > 1 ? `<span>·</span><span>${r.quantity} units</span>` : ""}
            </div>
          </td>
          <td class="c-num"><span class="closes ${closed ? "closed" : urgent ? "urgent" : ""}">${relTime(r.hours_left)}</span></td>
          <td class="c-num money">${money(r.current_bid)}</td>
          <td class="c-num money ceil">${r.max_bid ? money(r.max_bid) : "—"}</td>
          <td class="c-num money ${profitClass}">${r.max_bid || r.profit ? money(r.profit) : "—"}</td>
          <td class="c-num money ${profitClass}">${r.max_bid || r.profit ? pct(r.roi) : "—"}</td>
          <td class="c-conf"><div class="conf">
            <div class="conf-track"><div class="conf-fill" style="width:${Math.round(r.confidence * 100)}%"></div></div>
            <span class="conf-num">${pct(r.confidence)}</span></div></td>
          <td class="c-status"><span class="badge st-${(r.status || "").toLowerCase()}">${esc(STATUS_LABEL[r.status] || r.status)}</span></td>
        </tr>`;
      })
      .join("");
  }

  function viewRow(name, cls, cents, max) {
    const w = max ? Math.max(2, Math.min(100, (cents / max) * 100)) : 0;
    return `<div class="view-row"><span class="n">${esc(name)}</span>
      <div class="view-track"><div class="view-fill ${cls}" style="width:${w}%"></div></div>
      <span class="v">${cents ? money(cents / 100) : "—"}</span></div>`;
  }

  function drawer(r) {
    const v = r.views || {};
    const c = r.costs || {};
    const p = r.product || {};
    const maxView = Math.max(v.replacement_cents || 0, v.normal_cents || 0, v.buyback_cents || 1, 1);
    const scenarios = (r.scenarios || [])
      .map(
        (s) => `<div class="scen"><div class="n">${esc(s.name)}</div>
        <div class="p ${s.profit >= 0 ? "" : "money neg"}">${money(s.profit)}</div>
        <div class="r">${pct(s.roi)} ROI · ${s.units_sold} sold</div></div>`
      )
      .join("");
    const evidence = (r.evidence || [])
      .map(
        (e) => `<div class="ev">
          <span class="kind">${esc(KIND_LABEL[e.kind] || e.kind)}</span>
          <span class="t">${esc(e.title)} ${e.verified ? "· verified" : ""} ${e.date ? "· " + esc(e.date.slice(0, 10)) : ""}</span>
          <span class="p">${money(e.price)}</span></div>`
      )
      .join("") || '<div class="ev"><span class="t">No linked evidence</span></div>';
    const warnings = (r.warnings || []).map((w) => `<div class="warn">${esc(w)}</div>`).join("");
    const gates = (r.gates || []).map((g) => `<div class="gate"><b>gate:</b> ${esc(g)}</div>`).join("");
    const identity = (p.evidence || []).map((e) => `<li>${esc(e)}</li>`).join("");
    const missing = (p.missing_information || []).map((m) => `<li class="missing">missing: ${esc(m)}</li>`).join("");
    const img = (r.images || [])[0];
    const imgHtml = img && /^https:\/\//.test(img)
      ? `<img class="thumb" src="${esc(img)}" alt="" loading="lazy" referrerpolicy="no-referrer">`
      : `<div class="thumb"></div>`;

    return `
      <div class="d-head">
        <div class="d-meta">
          <span class="badge st-${(r.status || "").toLowerCase()}">${esc(STATUS_LABEL[r.status] || r.status)}</span>
          <span class="badge">score ${Math.round(r.score)}</span>
          <span class="tier">${esc(TIER_LABEL[v.tier] || "no evidence")}</span>
          <span class="badge">${esc(r.source)}</span>
          <span class="badge">${esc((r.country || "").toUpperCase())}</span>
        </div>
        <h2 id="d-title">${esc(r.title)}</h2>
        ${r.auction ? `<div class="d-sub">${esc(r.auction)}</div>` : ""}
        <div class="d-meta">
          ${r.url ? `<a href="${esc(r.url)}" target="_blank" rel="noopener">open lot ↗</a>` : ""}
          <span class="closes ${r.hours_left < 12 ? "urgent" : ""}">closes in ${relTime(r.hours_left)}</span>
          <span class="closes">current bid ${money(r.current_bid)}</span>
        </div>
      </div>

      <div class="d-grid">
        <div class="card">
          ${imgHtml}
          <h4 style="margin-top:10px">Product identity</h4>
          <div class="kv"><span class="k">brand</span><span class="v">${esc(p.brand || "—")}</span></div>
          <div class="kv"><span class="k">family</span><span class="v">${esc(p.family || "—")}</span></div>
          <div class="kv"><span class="k">MPN</span><span class="v">${esc(p.mpn || "unknown")}</span></div>
          <div class="kv"><span class="k">quantity</span><span class="v">${esc(p.quantity_min || 1)}${p.quantity_max ? "" : "+"}</span></div>
          <div class="kv"><span class="k">condition</span><span class="v">${esc(p.condition || "unknown")}</span></div>
          <div class="kv"><span class="k">identity confidence</span><span class="v">${pct(p.identity_confidence)}</span></div>
          <ul class="identity">${identity}${missing}</ul>
        </div>

        <div class="card">
          <h4>Price views (per unit)</h4>
          <div class="views">
            ${viewRow("replacement", "rep", v.replacement_cents, maxView)}
            ${viewRow("normal", "", v.normal_cents, maxView)}
            ${viewRow("quick sale", "quick", v.quick_cents, maxView)}
            ${viewRow("buyback", "buy", v.buyback_cents, maxView)}
            ${viewRow("salvage", "sal", v.salvage_cents, maxView)}
          </div>
          <div class="kv" style="margin-top:10px"><span class="k">comparables</span><span class="v">${v.sample_size || 0} · ${v.sellers || 0} sellers</span></div>
          <div class="kv"><span class="k">P25 / P50 / P75</span><span class="v">${money((v.p25_cents || 0) / 100)} / ${money((v.p50_cents || 0) / 100)} / ${money((v.p75_cents || 0) / 100)}</span></div>
          <div class="kv"><span class="k">dispersion</span><span class="v">${pct(v.dispersion || 0)}</span></div>
          <div class="kv"><span class="k">valuation confidence</span><span class="v">${pct(v.confidence)}</span></div>
        </div>
      </div>

      <div class="d-grid">
        <div class="card">
          <h4>Costs at current bid</h4>
          <div class="kv"><span class="k">hammer</span><span class="v">${money2((c.bid_cents || 0) / 100)}</span></div>
          <div class="kv"><span class="k">buyer's premium</span><span class="v">${money2((c.premium_cents || 0) / 100)}</span></div>
          <div class="kv"><span class="k">non-recoverable VAT</span><span class="v">${money2((c.vat_cents || 0) / 100)}</span></div>
          <div class="kv"><span class="k">inbound freight</span><span class="v">${money2((c.inbound_cents || 0) / 100)}</span></div>
          <div class="kv"><span class="k">handling</span><span class="v">${money2((c.handling_cents || 0) / 100)}</span></div>
          <div class="kv"><span class="k">payment fee</span><span class="v">${money2((c.payment_fee_cents || 0) / 100)}</span></div>
          <div class="kv"><span class="k"><b>landed</b></span><span class="v">${money2((c.landed_cents || 0) / 100)}</span></div>
          <div class="kv"><span class="k">net proceeds (90d)</span><span class="v">${money(r.net_proceeds)}</span></div>
          <div class="kv"><span class="k">expected profit</span><span class="v ${r.profit >= 0 ? "money pos" : "money neg"}">${money(r.profit)}</span></div>
          <div class="kv"><span class="k">ROI</span><span class="v">${pct(r.roi)}</span></div>
          <div class="kv"><span class="k"><b>max hammer bid</b></span><span class="v">${money(r.max_bid)}</span></div>
        </div>
        <div class="card">
          <h4>Scenarios at current bid</h4>
          <div class="scenarios">${scenarios}</div>
          <h4 style="margin-top:12px">Liquidity</h4>
          <div class="kv"><span class="k">sell-through 90d</span><span class="v">${pct(r.sell_through)}</span></div>
          <div class="kv"><span class="k">demand ratio</span><span class="v">${r.demand_ratio === null || r.demand_ratio === undefined ? "—" : r.demand_ratio}</span></div>
          <div class="kv"><span class="k">evidence items</span><span class="v">${r.evidence_count}</span></div>
          <div class="kv"><span class="k">headroom vs ceiling</span><span class="v">${pct(r.headroom)}</span></div>
        </div>
      </div>

      ${gates ? `<div class="card" style="margin-bottom:12px"><h4>Failed gates</h4>${gates}</div>` : ""}
      ${warnings ? `<div class="card" style="margin-bottom:12px"><h4>Warnings</h4>${warnings}</div>` : ""}

      <div class="card">
        <h4>Market evidence</h4>
        <div class="evidence">${evidence}</div>
      </div>
    `;
  }

  function open(id) {
    const r = (state.data.opportunities || []).find((x) => x.id === id);
    if (!r) return;
    $("#drawer-body").innerHTML = drawer(r);
    const d = $("#drawer");
    d.setAttribute("aria-hidden", "false");
    document.body.style.overflow = "hidden";
  }

  function close() {
    $("#drawer").setAttribute("aria-hidden", "true");
    document.body.style.overflow = "";
  }

  function exportCsv() {
    const rows = filtered();
    const head = ["id", "status", "score", "title", "source", "country", "closing_at", "current_bid", "max_bid", "profit", "roi", "confidence", "mpn", "brand", "quantity", "url"];
    const lines = [head.join(",")];
    for (const r of rows) {
      const vals = [
        r.id, r.status, r.score, r.title, r.source, r.country, r.closing_at, r.current_bid, r.max_bid,
        r.profit, r.roi, r.confidence, (r.product || {}).mpn || "", (r.product || {}).brand || "",
        r.quantity, r.url,
      ];
      lines.push(vals.map((v) => `"${String(v ?? "").replace(/"/g, '""')}"`).join(","));
    }
    const blob = new Blob([lines.join("\n")], { type: "text/csv" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "auction-alpha-opportunities.csv";
    a.click();
    URL.revokeObjectURL(a.href);
  }

  // events
  $("#q").addEventListener("input", (e) => { state.q = e.target.value; render(); });
  $("#country").addEventListener("change", (e) => { state.country = e.target.value; render(); });
  $("#source").addEventListener("change", (e) => { state.source = e.target.value; render(); });
  $("#sort").addEventListener("change", (e) => { state.sort = e.target.value; render(); });
  $("#score").addEventListener("input", (e) => {
    state.minScore = Number(e.target.value);
    $("#score-val").textContent = state.minScore;
    render();
  });
  $("#status-chips").addEventListener("click", (e) => {
    const b = e.target.closest("[data-status]");
    if (!b) return;
    const s = b.dataset.status;
    state.status.has(s) ? state.status.delete(s) : state.status.add(s);
    b.classList.toggle("on");
    render();
  });
  $("#reset").addEventListener("click", () => {
    state.q = ""; state.status.clear(); state.country = ""; state.source = ""; state.minScore = 0;
    state.sort = "score";
    $("#q").value = ""; $("#country").value = ""; $("#source").value = ""; $("#sort").value = "score";
    $("#score").value = 0; $("#score-val").textContent = "0";
    document.querySelectorAll("#status-chips .chip").forEach((c) => c.classList.remove("on"));
    render();
  });
  $("#export").addEventListener("click", exportCsv);
  $("#rows").addEventListener("click", (e) => {
    const tr = e.target.closest("tr[data-id]");
    if (tr) open(tr.dataset.id);
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") close(); });
  document.querySelectorAll("[data-close]").forEach((el) => el.addEventListener("click", close));

  load();
})();

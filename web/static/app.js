const state = {
  summary: null,
  pollTimer: null,
};

function fmtEur(val) {
  if (val === null || val === undefined) return "—";
  return `${Number(val).toFixed(2)} €`;
}

function fmtInt(val) {
  if (val === null || val === undefined) return "—";
  return Number(val).toLocaleString("de-DE");
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

async function fetchJson(url, options = {}) {
  const res = await fetch(url, options);
  if (!res.ok) {
    const err = await res.json().catch(() => ({ error: res.statusText }));
    throw new Error(err.error || `HTTP ${res.status}`);
  }
  return res.json();
}

function populateSelect(selectId, values, keepFirstCount = 1) {
  const el = document.getElementById(selectId);
  if (!el) return;
  const current = el.value;
  while (el.options.length > keepFirstCount) {
    el.remove(keepFirstCount);
  }
  (values || []).forEach((v) => {
    const opt = document.createElement("option");
    opt.value = v;
    opt.textContent = v;
    el.appendChild(opt);
  });
  if (current) el.value = current;
}

function updateRunStatusUI(status) {
  const pill = document.getElementById("runStatusBadge");
  const btn = document.getElementById("btnStartSearch");
  if (!pill || !btn) return;

  pill.className = "status-pill";
  if (status && status.running) {
    pill.classList.add("status-running");
    pill.textContent = `Suchlauf aktiv (${status.provider})...`;
    btn.disabled = true;
    startStatusPolling();
  } else if (status && status.last_error) {
    pill.classList.add("status-error");
    pill.textContent = `Fehler: ${status.last_error.slice(0, 40)}`;
    btn.disabled = false;
    stopStatusPolling();
  } else {
    pill.classList.add("status-idle");
    pill.textContent =
      status && status.last_deals_found !== null
        ? `Bereit (${status.last_deals_found} Top-Deals)`
        : "Bereit";
    btn.disabled = false;
    stopStatusPolling();
  }
}

function startStatusPolling() {
  if (state.pollTimer) return;
  state.pollTimer = setInterval(async () => {
    try {
      const status = await fetchJson("/api/search/status");
      updateRunStatusUI(status);
      if (!status.running) {
        await refreshAll();
      }
    } catch (_) {
      stopStatusPolling();
    }
  }, 2500);
}

function stopStatusPolling() {
  if (state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
}

async function loadSummary() {
  const data = await fetchJson("/api/summary");
  state.summary = data;
  const k = data.kpis;

  document.getElementById("kpiCheapest").textContent = fmtEur(k.cheapest_price);
  document.getElementById("kpiBudgetSub").textContent = `Max-Budget: ${fmtEur(k.max_price_eur)}`;
  document.getElementById("kpiTopDeals").textContent = fmtInt(k.top_deals_count);
  document.getElementById("kpiValidDealsSub").textContent = `Gültige Deals gesamt: ${fmtInt(k.valid_deals_count)}`;
  document.getElementById("kpiCombos").textContent = fmtInt(k.total_combinations_evaluated);
  document.getElementById("kpiAirportsSub").textContent = `Flughäfen im Katalog: ${fmtInt(k.airports_total)}`;

  const totalObs =
    (k.leg_price_observations || 0) +
    (k.roundtrip_price_observations || 0) +
    (k.combination_observations || 0);
  document.getElementById("kpiObs").textContent = fmtInt(totalObs);
  document.getElementById("kpiObsSub").textContent =
    `${fmtInt(k.leg_price_observations)} Legs · ${fmtInt(k.roundtrip_price_observations)} RT · ${fmtInt(k.combination_observations)} Combos`;

  populateSelect("fOrigin", data.filter_options.origins, 1);
  populateSelect("fReturn", data.filter_options.returns, 1);
  populateSelect("fHub", data.filter_options.hubs, 2);

  renderExportCards(data.exportable_tables || []);
  updateRunStatusUI(data.search_status);
}

async function loadDeals() {
  const params = new URLSearchParams();
  const origin = document.getElementById("fOrigin").value;
  const ret = document.getElementById("fReturn").value;
  const hub = document.getElementById("fHub").value;
  const pattern = document.getElementById("fPattern").value;
  const pricing = document.getElementById("fPricing").value;
  const maxPrice = document.getElementById("fMaxPrice").value;

  if (origin) params.set("origin", origin);
  if (ret) params.set("return_airport", ret);
  if (hub) params.set("stopover_hub", hub);
  if (pattern) params.set("pattern", pattern);
  if (pricing) params.set("pricing_mode", pricing);
  if (maxPrice) params.set("max_price", maxPrice);
  params.set("limit", "50");

  const data = await fetchJson(`/api/deals?${params.toString()}`);
  document.getElementById("dealsCountLabel").textContent = `${data.count} Kombinationen angezeigt`;
  renderDeals(data.deals || []);
}

function renderDeals(deals) {
  const container = document.getElementById("dealsList");
  if (!deals.length) {
    container.innerHTML = `<div class="empty-state">Keine passenden Flugkombinationen für diese Filter gefunden. Starte oben rechts einen Suchlauf oder lockere die Filter.</div>`;
    return;
  }

  const topLimit = state.summary ? state.summary.kpis.top_deal_price_eur : 750;
  container.innerHTML = deals
    .map((d, idx) => {
      const isTop = d.total_price <= topLimit;
      const savings =
        d.one_way_total_price && d.one_way_total_price > d.total_price
          ? `−${(d.one_way_total_price - d.total_price).toFixed(0)} € vs. One-Way`
          : "";
      const stopoverText =
        d.pattern === "NO_STOPOVER"
          ? "Ohne Stopover"
          : d.second_stopover_hub && d.second_stopover_days > 0
            ? `${escapeHtml(d.stopover_hub_name)} (${d.stopover_days}T) + ${escapeHtml(d.second_stopover_hub_name)} (${d.second_stopover_days}T)`
            : `${escapeHtml(d.stopover_hub_name)} (${d.stopover_days} Tage)`;

      const legsRows = (d.legs || [])
        .map((leg, i) => {
          const airlines = (leg.airlines || []).join(", ") || "—";
          const stops = (leg.layover_airports || []).length
            ? `via ${leg.layover_airports.join(", ")}`
            : "Direkt";
          const depT = (leg.departure_time || "").includes("T")
            ? leg.departure_time.split("T")[1].slice(0, 5)
            : leg.departure_time || "";
          const arrT = (leg.arrival_time || "").includes("T")
            ? leg.arrival_time.split("T")[1].slice(0, 5)
            : leg.arrival_time || "";
          return `
            <tr>
              <td><strong>Leg ${i + 1}</strong></td>
              <td>${escapeHtml(leg.departure_date)}</td>
              <td><strong>${escapeHtml(leg.origin)}</strong> &rarr; <strong>${escapeHtml(leg.destination)}</strong></td>
              <td>${escapeHtml(depT)} &ndash; ${escapeHtml(arrT)}</td>
              <td>${escapeHtml(airlines)} <span class="muted">(${escapeHtml(stops)})</span></td>
              <td>${fmtEur(leg.price)}</td>
            </tr>
          `;
        })
        .join("");

      const links = d.deep_links || {};
      const linkButtons = [];
      if (links.google_flights) {
        linkButtons.push(`<a class="btn btn-primary btn-sm" target="_blank" rel="noopener" href="${escapeHtml(links.google_flights)}">✈️ Google Flights</a>`);
      }
      if (links.google_flights_roundtrip) {
        linkButtons.push(`<a class="btn btn-green btn-sm" target="_blank" rel="noopener" href="${escapeHtml(links.google_flights_roundtrip)}">🔄 Round-Trip prüfen</a>`);
      }
      if (links.kayak) {
        linkButtons.push(`<a class="btn btn-ghost btn-sm" target="_blank" rel="noopener" href="${escapeHtml(links.kayak)}">Kayak</a>`);
      }
      if (links.skyscanner) {
        linkButtons.push(`<a class="btn btn-ghost btn-sm" target="_blank" rel="noopener" href="${escapeHtml(links.skyscanner)}">Skyscanner</a>`);
      }

      return `
        <article class="deal-card">
          <div class="deal-head">
            <div class="badges">
              <span class="badge ${isTop ? "badge-top" : "badge-deal"}">#${idx + 1} ${isTop ? "TOP-DEAL" : "DEAL"}</span>
              <span class="badge badge-pattern">${escapeHtml(d.pattern)}</span>
              <span class="badge badge-mode">${escapeHtml(d.pricing_mode || "ONE_WAY_SUM")}</span>
              ${d.origin !== d.return_airport ? `<span class="badge badge-openjaw">Gabelflug ${escapeHtml(d.origin)} / ${escapeHtml(d.return_airport)}</span>` : ""}
            </div>
            <div class="price-box">
              <span class="price-main">${fmtEur(d.total_price)}</span>
              ${savings ? `<span class="price-savings">${escapeHtml(savings)}</span>` : ""}
            </div>
          </div>
          <div class="deal-body">
            <div class="route-summary">
              <strong>${escapeHtml(d.origin_name)}</strong> &rarr;
              Stopover: <strong>${stopoverText}</strong> &rarr;
              Ziel: <strong>${escapeHtml(d.vietnam_entry_name)} &rarr; ${escapeHtml(d.vietnam_exit_name)} (${d.vietnam_days} Tage)</strong> &rarr;
              <strong>${escapeHtml(d.return_airport_name)}</strong>
              <span class="muted"> | ${escapeHtml(d.outbound_date)} bis ${escapeHtml(d.return_arrival_date)}</span>
            </div>
            <table class="legs-table">
              <thead>
                <tr><th>Leg</th><th>Datum</th><th>Strecke</th><th>Zeiten</th><th>Airline</th><th>One-Way</th></tr>
              </thead>
              <tbody>${legsRows}</tbody>
            </table>
            <div class="deal-links">${linkButtons.join("")}</div>
          </div>
        </article>
      `;
    })
    .join("");
}

function renderHorizontalBarSvg(items, labelFn, valueFn, color = "#3b82f6") {
  if (!items.length) return `<div class="muted">Noch keine Daten vorhanden.</div>`;
  const maxVal = Math.max(...items.map(valueFn), 1);
  const rowH = 30;
  const h = items.length * rowH + 16;
  const bars = items
    .map((item, idx) => {
      const y = idx * rowH + 8;
      const val = valueFn(item);
      const pct = Math.max(4, Math.round((val / maxVal) * 62));
      return `
        <g transform="translate(0, ${y})">
          <text x="0" y="16" fill="#cbd5e1" font-size="12">${escapeHtml(labelFn(item))}</text>
          <rect x="210" y="4" width="${pct}%" height="16" rx="4" fill="${color}" opacity="0.85"></rect>
          <text x="98%" y="16" text-anchor="end" fill="#f8fafc" font-size="12" font-weight="700">${fmtEur(val)}</text>
        </g>
      `;
    })
    .join("");
  return `<svg width="100%" height="${h}" xmlns="http://www.w3.org/2000/svg">${bars}</svg>`;
}

function renderTrendSvg(series) {
  if (!series.length) return `<div class="muted">Keine Zeitreihen-Daten vorhanden.</div>`;
  const w = 900;
  const h = 230;
  const padL = 55;
  const padR = 20;
  const padT = 20;
  const padB = 42;
  const prices = series.map((s) => Number(s.min_price));
  const minP = Math.min(...prices) * 0.92;
  const maxP = Math.max(...prices) * 1.05;
  const spanP = Math.max(1, maxP - minP);

  const pts = series.map((s, i) => {
    const x = padL + (series.length === 1 ? (w - padL - padR) / 2 : (i / (series.length - 1)) * (w - padL - padR));
    const y = padT + (1 - (Number(s.min_price) - minP) / spanP) * (h - padT - padB);
    return { x, y, date: s.outbound_date, min: Number(s.min_price), avg: Number(s.avg_price) };
  });

  const polyline = pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
  const dots = pts
    .map(
      (p) =>
        `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="4.5" fill="#10b981"><title>${p.date}: Min ${p.min.toFixed(2)} € / Avg ${p.avg.toFixed(2)} €</title></circle>`
    )
    .join("");
  const labels = pts
    .filter((_, i) => i % Math.max(1, Math.ceil(pts.length / 10)) === 0 || i === pts.length - 1)
    .map(
      (p) =>
        `<text x="${p.x.toFixed(1)}" y="${h - 14}" text-anchor="middle" fill="#94a3b8" font-size="11">${p.date.slice(5)}</text>`
    )
    .join("");

  return `
    <svg viewBox="0 0 ${w} ${h}" width="100%" height="240" xmlns="http://www.w3.org/2000/svg">
      <line x1="${padL}" y1="${padT}" x2="${padL}" y2="${h - padB}" stroke="#334155" />
      <line x1="${padL}" y1="${h - padB}" x2="${w - padR}" y2="${h - padB}" stroke="#334155" />
      <text x="${padL - 8}" y="${padT + 8}" text-anchor="end" fill="#94a3b8" font-size="11">${maxP.toFixed(0)}€</text>
      <text x="${padL - 8}" y="${h - padB}" text-anchor="end" fill="#94a3b8" font-size="11">${minP.toFixed(0)}€</text>
      <polyline fill="none" stroke="#3b82f6" stroke-width="2.5" points="${polyline}" />
      ${dots}
      ${labels}
    </svg>
  `;
}

async function loadAnalytics() {
  const [patRes, hubRes] = await Promise.all([
    fetchJson("/api/analytics/patterns"),
    fetchJson("/api/analytics/hubs"),
  ]);

  const patterns = (patRes.patterns || []).filter((r) => r.min_total_price !== null);
  document.getElementById("patternChart").innerHTML = renderHorizontalBarSvg(
    patterns.slice(0, 8),
    (r) => `${r.pattern} (${r.pricing_mode})`,
    (r) => Number(r.min_total_price),
    "#3b82f6"
  );
  document.getElementById("patternTableWrap").innerHTML = `
    <table class="data-table">
      <thead><tr><th>Pattern</th><th>Tarifmodell</th><th>Deals</th><th>Min</th><th>Avg</th><th>Ø Ersparnis</th></tr></thead>
      <tbody>
        ${patterns
          .map(
            (r) => `<tr>
              <td><strong>${escapeHtml(r.pattern)}</strong></td>
              <td>${escapeHtml(r.pricing_mode)}</td>
              <td>${fmtInt(r.valid_deals)}</td>
              <td>${fmtEur(r.min_total_price)}</td>
              <td>${fmtEur(r.avg_total_price)}</td>
              <td class="accent-green">${fmtEur(r.avg_savings_vs_one_way)}</td>
            </tr>`
          )
          .join("")}
      </tbody>
    </table>
  `;

  const hubs = (hubRes.hubs || []).filter((r) => r.min_total_price !== null);
  document.getElementById("hubChart").innerHTML = renderHorizontalBarSvg(
    hubs.slice(0, 10),
    (r) => `${r.stopover_hub} · ${r.hub_city || ""}`.slice(0, 26),
    (r) => Number(r.min_total_price),
    "#10b981"
  );
  document.getElementById("hubTableWrap").innerHTML = `
    <table class="data-table">
      <thead><tr><th>Hub</th><th>Stadt / Land</th><th>Deals</th><th>Min</th><th>Avg</th></tr></thead>
      <tbody>
        ${hubs
          .map(
            (r) => `<tr>
              <td><strong>${escapeHtml(r.stopover_hub)}</strong></td>
              <td>${escapeHtml(r.hub_city || "—")} (${escapeHtml(r.hub_country || "—")})</td>
              <td>${fmtInt(r.valid_deals)}</td>
              <td>${fmtEur(r.min_total_price)}</td>
              <td>${fmtEur(r.avg_total_price)}</td>
            </tr>`
          )
          .join("")}
      </tbody>
    </table>
  `;

  await loadPriceTrend();
}

async function loadPriceTrend() {
  const pat = document.getElementById("trendPatternSelect").value;
  const url = pat ? `/api/analytics/price-trend?pattern=${encodeURIComponent(pat)}` : "/api/analytics/price-trend";
  const data = await fetchJson(url);
  document.getElementById("trendChart").innerHTML = renderTrendSvg(data.series || []);
}

function renderExportCards(tables) {
  const descriptions = {
    airports: "Geo-Dimensionstabelle (DACH + globale Hubs mit Lat/Lon)",
    leg_price_observations: "Append-only Zeitreihe aller Einzelstrecken-Preise",
    roundtrip_price_observations: "Append-only Zeitreihe aller Langstrecken-Round-Trips",
    route_combinations: "Aktueller Index aller evaluierten 2/3/4-Leg-Kombinationen",
    combination_price_observations: "Append-only Zeitreihe aller Kombinationspreise pro Run",
    deals: "Alle gefundenen Deals inkl. JSON-Legs & Deep-Links",
  };
  document.getElementById("exportGrid").innerHTML = tables
    .map(
      (t) => `
      <div class="export-card">
        <h4>${escapeHtml(t)}</h4>
        <div class="muted">${escapeHtml(descriptions[t] || "SQLite Analytics-Tabelle")}</div>
        <div class="export-actions">
          <a class="btn btn-primary btn-sm" href="/api/export?table=${encodeURIComponent(t)}&format=jsonl">⬇ JSONL</a>
          <a class="btn btn-ghost btn-sm" href="/api/export?table=${encodeURIComponent(t)}&format=csv">⬇ CSV</a>
        </div>
      </div>
    `
    )
    .join("");
}

async function refreshAll() {
  await Promise.all([loadSummary(), loadDeals(), loadAnalytics()]);
}

function setupEvents() {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      document.getElementById(`tab-${btn.dataset.tab}`).classList.add("active");
    });
  });

  document.getElementById("btnApplyFilters").addEventListener("click", loadDeals);
  document.getElementById("btnResetFilters").addEventListener("click", () => {
    ["fOrigin", "fReturn", "fHub", "fPattern", "fPricing", "fMaxPrice"].forEach((id) => {
      document.getElementById(id).value = "";
    });
    loadDeals();
  });
  document.getElementById("trendPatternSelect").addEventListener("change", loadPriceTrend);
  document.getElementById("btnRefresh").addEventListener("click", refreshAll);

  document.getElementById("btnStartSearch").addEventListener("click", async () => {
    const provider = document.getElementById("runProviderSelect").value;
    try {
      await fetchJson("/api/search/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider }),
      });
      const status = await fetchJson("/api/search/status");
      updateRunStatusUI(status);
    } catch (err) {
      alert(`Suchlauf konnte nicht gestartet werden: ${err.message}`);
    }
  });
}

document.addEventListener("DOMContentLoaded", () => {
  setupEvents();
  refreshAll().catch((err) => {
    console.error("Failed loading dashboard:", err);
  });
});

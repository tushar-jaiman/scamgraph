/* ScamGraph offline frontend (locally vendored Cytoscape.js only) */
const CAMP_COLORS = {
  "CAMP-01": "#2563eb",
  "CAMP-02": "#dc2626",
  "CAMP-03": "#0d9488",
  "CAMP-04": "#7c3aed",
  "CAMP-05": "#ea580c",
};

const TYPE_SHAPES = {
  domain: "round-rectangle",
  upi: "diamond",
  phone: "hexagon",
  channel: "triangle",
  tracking_id: "star",
  tls_cert: "octagon",
  ip: "ellipse",
};

let cy = null;
let currentTarget = null;
let lastPivot = null;
let campaignsCache = [];

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function bandBadge(band) {
  const b = (band || "").toLowerCase();
  if (b === "strong") return `<span class="badge badge-strong">Strong</span>`;
  if (b === "probable") return `<span class="badge badge-probable">Probable</span>`;
  if (b.includes("weak")) return `<span class="badge badge-weak">Weak lead</span>`;
  return `<span class="badge badge-unlinked">${esc(band || "Unlinked")}</span>`;
}

function nodeColor(campId, isWeak) {
  if (isWeak) return "#94a3b8";
  if (campId && CAMP_COLORS[campId]) return CAMP_COLORS[campId];
  return "#64748b";
}

function shortLabel(val) {
  if (!val) return "";
  let s = val.replace(/\.example$/i, "");
  return s.length > 20 ? s.slice(0, 17) + "..." : s;
}

function initGraph() {
  cy = cytoscape({
    container: document.getElementById("cy"),
    elements: [],
    wheelSensitivity: 0.25,
    style: [
      {
        selector: "node",
        style: {
          "background-color": "data(color)",
          shape: "data(shape)",
          label: "data(shortLabel)",
          "font-size": 9,
          "font-weight": 600,
          color: "#0f172a",
          "text-valign": "bottom",
          "text-margin-y": 5,
          "text-background-color": "#ffffff",
          "text-background-opacity": 0.92,
          "text-background-padding": "2px",
          "text-background-shape": "roundrectangle",
          "text-border-width": 0.6,
          "text-border-color": "#cbd5e1",
          "text-border-opacity": 0.85,
          width: "data(size)",
          height: "data(size)",
          "border-width": "data(borderW)",
          "border-color": "data(borderColor)",
          "transition-property": "opacity",
          "transition-duration": "0.15s",
        },
      },
      {
        selector: "edge",
        style: {
          width: "data(width)",
          "line-color": "data(color)",
          "line-style": "data(lineStyle)",
          "curve-style": "bezier",
          "target-arrow-shape": "data(arrow)",
          "target-arrow-color": "data(color)",
          "arrow-scale": 0.75,
          opacity: 0.72,
        },
      },
      {
        selector: ".dimmed",
        style: { opacity: 0.14 },
      },
      {
        selector: "node:selected",
        style: { "border-width": 4, "border-color": "#f59e0b", opacity: 1 },
      },
      {
        selector: "edge:selected",
        style: { "line-color": "#f59e0b", "target-arrow-color": "#f59e0b", opacity: 1, width: 4 },
      },
    ],
  });

  cy.on("tap", "node", (evt) => {
    const node = evt.target;
    const neighborhood = node.closedNeighborhood();
    cy.elements().addClass("dimmed");
    neighborhood.removeClass("dimmed");
    renderNodeEvidence(node.data());
  });

  cy.on("tap", "edge", (evt) => {
    const edge = evt.target;
    cy.elements().addClass("dimmed");
    edge.removeClass("dimmed");
    edge.connectedNodes().removeClass("dimmed");
    renderEdgeEvidence(edge.data());
  });

  cy.on("tap", (evt) => {
    if (evt.target === cy) {
      cy.elements().removeClass("dimmed");
    }
  });
}

function applyGraphLayout(seedId) {
  if (!cy || cy.nodes().length === 0) return;
  const mode = document.getElementById("layout-select").value;
  if (mode === "concentric") {
    cy.layout({
      name: "concentric",
      animate: false,
      padding: 36,
      minNodeSpacing: 46,
      avoidOverlap: true,
      concentric: (node) => {
        const hop = node.data("hop");
        return Math.max(1, 10 - (hop ?? 5));
      },
      levelWidth: () => 1,
    }).run();
  } else if (mode === "breadthfirst") {
    cy.layout({
      name: "breadthfirst",
      roots: seedId ? `[id = "${seedId}"]` : undefined,
      directed: false,
      circle: false,
      spacingFactor: 1.45,
      avoidOverlap: true,
      padding: 36,
      animate: false,
    }).run();
  } else {
    cy.layout({
      name: "cose",
      animate: false,
      padding: 40,
      nodeRepulsion: 24000,
      idealEdgeLength: 115,
      edgeElasticity: 90,
      gravity: 0.22,
      numIter: 600,
    }).run();
  }
  cy.fit(undefined, 32);
}

function renderPivotGraph(data) {
  if (!cy) initGraph();
  const showWeak = document.getElementById("toggle-weak").checked;
  const edgeMode = document.getElementById("edge-mode-select").value;
  const elements = [];
  const addedNodes = new Set();

  if (!data.found) {
    cy.elements().remove();
    document.getElementById("graph-title").textContent = "No matching indicator";
    document.getElementById("graph-subtitle").textContent = "Check synthetic format (.example, @fakepay, +91-00000-NNNNN)";
    return;
  }

  const seed = data.seed;
  addedNodes.add(seed);
  elements.push({
    data: {
      id: seed,
      shortLabel: "★ " + shortLabel(seed),
      type: data.seed_type,
      shape: TYPE_SHAPES[data.seed_type] || "ellipse",
      campaign: data.seed_campaign,
      confidence: 1.0,
      band: "Seed",
      hop: 0,
      color: nodeColor(data.seed_campaign, false),
      size: 34,
      borderW: 3.5,
      borderColor: "#f59e0b",
      raw: { indicator: seed, type: data.seed_type, confidence: 1.0, band: "Seed", reason: "Query anchor", evidence_ids: [] },
    },
  });

  // Cap displayed nodes at 45 for visual clarity; full list remains in grouped Pivot panel
  const displayLinks = data.links.slice(0, 45);
  for (const lk of displayLinks) {
    if (!addedNodes.has(lk.indicator)) {
      addedNodes.add(lk.indicator);
      const hopDepth = lk.hop_path ? Math.max(1, lk.hop_path.length - 1) : 1;
      const isBridgeType = lk.type === "upi" || lk.type === "phone" || lk.type === "channel";
      elements.push({
        data: {
          id: lk.indicator,
          shortLabel: shortLabel(lk.indicator),
          type: lk.type,
          shape: TYPE_SHAPES[lk.type] || "ellipse",
          campaign: lk.campaign,
          confidence: lk.confidence,
          band: lk.band,
          hop: hopDepth,
          color: nodeColor(lk.campaign, false),
          size: isBridgeType ? 24 : 18,
          borderW: 1.5,
          borderColor: "#0f172a",
          raw: lk,
        },
      });
    }
  }

  // Build edge lookup from traversed edges
  const edgeLookup = {};
  for (const e of data.edges || []) {
    edgeLookup[`${e.source}|${e.target}`] = e;
    edgeLookup[`${e.target}|${e.source}`] = e;
  }

  const addedEdgeKeys = new Set();
  if (edgeMode === "backbone") {
    // Clean pivot-tree edges from each accepted link's hop_path + direct seed edges
    for (const lk of displayLinks) {
      const hp = lk.hop_path || [];
      for (let i = 0; i < hp.length - 1; i++) {
        const u = hp[i];
        const v = hp[i + 1];
        if (!addedNodes.has(u) || !addedNodes.has(v)) continue;
        const ek = u < v ? `${u}|${v}` : `${v}|${u}`;
        if (addedEdgeKeys.has(ek)) continue;
        addedEdgeKeys.add(ek);
        const eInfo = edgeLookup[`${u}|${v}`] || {
          source: u,
          target: v,
          confidence: lk.confidence,
          band: lk.band,
          reason: lk.reason,
          evidence_ids: lk.evidence_ids,
          breakdown: {},
        };
        const conf = eInfo.confidence || 0.55;
        elements.push({
          data: {
            id: `e:${ek}`,
            source: u,
            target: v,
            width: Math.max(1.8, conf * 4.2),
            color: conf >= 0.8 ? "#1d4ed8" : "#64748b",
            lineStyle: "solid",
            arrow: "triangle",
            edgeInfo: eInfo,
          },
        });
      }
    }
  } else {
    for (const e of data.edges || []) {
      if (addedNodes.has(e.source) && addedNodes.has(e.target)) {
        const ek = e.source < e.target ? `${e.source}|${e.target}` : `${e.target}|${e.source}`;
        if (addedEdgeKeys.has(ek)) continue;
        addedEdgeKeys.add(ek);
        const conf = e.confidence || 0.55;
        elements.push({
          data: {
            id: `e:${ek}`,
            source: e.source,
            target: e.target,
            width: Math.max(1.2, conf * 3.8),
            color: conf >= 0.8 ? "#1d4ed8" : "#64748b",
            lineStyle: "solid",
            arrow: "none",
            edgeInfo: e,
          },
        });
      }
    }
  }

  if (showWeak) {
    for (const wl of (data.weak_leads || []).slice(0, 12)) {
      if (!addedNodes.has(wl.indicator)) {
        addedNodes.add(wl.indicator);
        elements.push({
          data: {
            id: wl.indicator,
            shortLabel: shortLabel(wl.indicator),
            type: wl.type,
            shape: TYPE_SHAPES[wl.type] || "ellipse",
            campaign: "Weak lead",
            confidence: wl.confidence,
            band: wl.band,
            hop: 4,
            color: "#94a3b8",
            size: 16,
            borderW: 1,
            borderColor: "#475569",
            raw: wl,
          },
        });
      }
      const prev = wl.hop_path && wl.hop_path.length >= 2 ? wl.hop_path[wl.hop_path.length - 2] : seed;
      if (addedNodes.has(prev)) {
        elements.push({
          data: {
            id: `w:${prev}->${wl.indicator}`,
            source: prev,
            target: wl.indicator,
            width: 1.6,
            color: "#d97706",
            lineStyle: "dashed",
            arrow: "triangle",
            edgeInfo: {
              source: prev,
              target: wl.indicator,
              confidence: wl.confidence,
              band: wl.band,
              reason: wl.reason,
              evidence_ids: wl.evidence_ids,
              breakdown: wl.arithmetic_breakdown,
            },
          },
        });
      }
    }
  }

  cy.elements().remove();
  cy.add(elements);
  applyGraphLayout(seed);

  document.getElementById("graph-title").textContent = `${seed} (${data.seed_campaign || "Unattributed"})`;
  document.getElementById("graph-subtitle").textContent =
    `Showing ${displayLinks.length} of ${data.links.length} Strong/Probable links • ${data.weak_leads.length} Weak leads • ${addedEdgeKeys.size} edges (${edgeMode})`;
}

function renderNodeEvidence(d) {
  const raw = d.raw || {};
  const ev = (raw.evidence_ids || []).map((id) => `<code>${esc(id)}</code>`).join(", ") || "Anchor / seed";
  const hopTxt = raw.hop_path ? raw.hop_path.join(" -> ") : raw.indicator;
  document.getElementById("evidence-panel").innerHTML = `
    <div class="card">
      <h4>${esc(raw.indicator || d.id)}</h4>
      <p>Type: <b>${esc(d.type)}</b> | Campaign: <b>${esc(d.campaign || "Unattributed")}</b></p>
      <p>Heuristic Score: <b>${Number(d.confidence || 0).toFixed(4)}</b> ${bandBadge(d.band)}</p>
      <p class="muted">Heuristic score only, not a probability.</p>
      <p><b>Path:</b> <span class="mono">${esc(hopTxt)}</span></p>
      <p><b>Reason:</b> ${esc(raw.reason || "")}</p>
      <p><b>Evidence IDs:</b> ${ev}</p>
      <button class="btn btn-primary" onclick="runPivotQuery('${esc(d.id)}')">Pivot from this indicator</button>
    </div>
  `;
}

function renderEdgeEvidence(d) {
  const e = d.edgeInfo || {};
  const ev = (e.evidence_ids || []).map((id) => `<code>${esc(id)}</code>`).join(", ") || "None";
  const fams = e.breakdown && e.breakdown.family_scores
    ? Object.entries(e.breakdown.family_scores).map(([k, v]) => `${k}=${v}`).join(", ")
    : "—";
  document.getElementById("evidence-panel").innerHTML = `
    <div class="card">
      <h4>Edge Evidence</h4>
      <p class="mono"><b>${esc(e.source)}</b> &lt;-&gt; <b>${esc(e.target)}</b></p>
      <p>Confidence: <b>${Number(e.confidence || 0).toFixed(4)}</b> ${bandBadge(e.band)}</p>
      <p><b>Family Scores:</b> ${esc(fams)}</p>
      <p><b>Reason:</b> ${esc(e.reason || "")}</p>
      <p><b>Evidence IDs:</b> ${ev}</p>
    </div>
  `;
}

function renderNarrationAndSnippets(data) {
  const steps = (data.narration && data.narration.steps) || [];
  let html = `<div class="card"><h4>Investigator Agent Narration</h4>
    <p class="muted">${esc(data.narration?.mode || "")}</p>`;
  for (const s of steps) {
    html += `<p><b>${s.step}. ${esc(s.action)}:</b> ${esc(s.detail)}</p>`;
  }
  html += `</div>`;

  if (data.snippets && data.snippets.length) {
    html += `<div class="card"><h4>Inert Page Snippets (Data Only)</h4>
      <p class="muted">Guardrail 6 &amp; 7: displayed as inert text, never executed or scored.</p>`;
    for (const sn of data.snippets) {
      html += `<p class="mono"><b>${esc(sn.indicator)}</b> (${esc(sn.id)}): ${esc(sn.text)}</p>`;
    }
    html += `</div>`;
  }
  document.getElementById("evidence-panel").innerHTML = html;
}

async function runPivotQuery(raw) {
  document.getElementById("seed-input").value = raw;
  switchTab("pivot");
  const resp = await fetch(`/api/pivot?q=${encodeURIComponent(raw)}`);
  const data = await resp.json();
  lastPivot = data;
  renderPivotGraph(data);

  const el = document.getElementById("pivot-content");
  if (!data.found) {
    currentTarget = null;
    updateDownloadButtons();
    el.innerHTML = `<div class="error-box"><b>Not found:</b> '${esc(raw)}' is not in the synthetic world.<br/>
      Try a <code>.example</code> domain, <code>@fakepay</code>/<code>@testupi</code> UPI ID, or <code>+91-00000-NNNNN</code> phone.</div>`;
    renderNarrationAndSnippets(data);
    return;
  }

  currentTarget = data.seed_campaign && data.seed_campaign.startsWith("CAMP-") ? data.seed_campaign : data.seed;
  updateDownloadButtons();

  const grouped = {};
  for (const lk of data.links) {
    (grouped[lk.type] = grouped[lk.type] || []).push(lk);
  }

  let html = `<div class="card">
    <h4>Seed: <span class="mono">${esc(data.seed)}</span></h4>
    <p>Type: <b>${esc(data.seed_type)}</b> | Cluster: <b>${esc(data.seed_campaign)}</b> | Time: <b>${data.elapsed_ms} ms</b></p>
    <p class="muted">${esc(data.score_disclaimer)}</p>
    <p><b>${data.links.length}</b> Strong/Probable links &nbsp;|&nbsp; <b>${data.weak_leads.length}</b> Weak leads (not expanded)</p>
  </div>`;

  if (!data.links.length) {
    html += `<div class="empty-state">No links &gt;= 0.55 found from this seed (isolated or decoy domain).</div>`;
  } else {
    for (const [typeName, items] of Object.entries(grouped)) {
      html += `<details open class="card"><summary class="group-summary">${esc(typeName.toUpperCase())} (${items.length})</summary>`;
      for (const item of items) {
        html += `<div class="link-row" onclick="runPivotQuery('${esc(item.indicator)}')">
          <div><span class="mono">${esc(item.indicator)}</span> ${bandBadge(item.band)} <b>${item.confidence.toFixed(2)}</b></div>
          <div class="muted">${esc(item.reason)}</div>
          <div class="muted">Evidence: ${esc(item.evidence_ids.slice(0, 4).join(", "))}</div>
        </div>`;
      }
      html += `</details>`;
    }
  }

  if (data.weak_leads.length) {
    html += `<details class="card"><summary class="group-summary">Weak Leads 0.35–0.54 (Not Expanded: ${data.weak_leads.length})</summary>`;
    for (const wl of data.weak_leads) {
      html += `<div class="link-row">
        <div><span class="mono">${esc(wl.indicator)}</span> ${bandBadge(wl.band)} <b>${wl.confidence.toFixed(2)}</b></div>
        <div class="muted">${esc(wl.reason)}</div>
      </div>`;
    }
    html += `</details>`;
  }

  el.innerHTML = html;
  renderNarrationAndSnippets(data);
}

function updateDownloadButtons() {
  const has = Boolean(currentTarget);
  document.getElementById("btn-download-pdf").disabled = !has;
  document.getElementById("btn-download-json").disabled = !has;
}

async function loadCampaigns() {
  const resp = await fetch("/api/campaigns");
  const data = await resp.json();
  campaignsCache = data.campaigns || [];
  const el = document.getElementById("campaigns-content");
  const sel = document.getElementById("disrupt-select");
  sel.innerHTML = "";

  let html = `<p class="muted">Unmasked ${campaignsCache.length} clusters; ${data.unattributed_count} tiny/benign indicators labelled Unattributed.</p>`;
  for (const c of campaignsCache) {
    sel.innerHTML += `<option value="${esc(c.campaign_id)}">${esc(c.campaign_id)} — ${esc(c.name)}</option>`;
    const seedPick = (c.members.domain && c.members.domain[0]) || c.all_members[0];
    html += `<div class="card">
      <h4>${esc(c.campaign_id)}: ${esc(c.name)}</h4>
      <p><b>Lure:</b> ${esc(c.lure_type)} | <b>Cohesion:</b> ${c.cohesion_score}</p>
      <p>Domains: ${c.indicator_counts.domain} | UPIs: ${c.indicator_counts.upi} | Phones: ${c.indicator_counts.phone} | Channels: ${c.indicator_counts.channel}</p>
      <p class="muted">Window: ${esc(c.first_seen)} to ${esc(c.last_seen)} (${c.rotation_waves.length} wave(s))</p>
      <div style="display:flex; gap:6px; flex-wrap:wrap; margin-top:6px;">
        <button class="btn btn-primary" onclick="runPivotQuery('${esc(seedPick)}')">Explore Graph</button>
        <button class="btn btn-secondary" onclick="window.open('/api/casefile/${esc(c.campaign_id)}.pdf')">PDF</button>
        <button class="btn btn-secondary" onclick="window.open('/api/casefile/${esc(c.campaign_id)}.json')">JSON</button>
      </div>
    </div>`;
  }
  el.innerHTML = html;
  if (campaignsCache.length) {
    loadDisruption(campaignsCache[0].campaign_id);
  }
}

async function runWhyNot() {
  const a = document.getElementById("wn-a").value.trim();
  const b = document.getElementById("wn-b").value.trim();
  if (!a || !b) return;
  const resp = await fetch(`/api/why-not?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`);
  const d = await resp.json();
  const el = document.getElementById("whynot-content");
  if (!d.found) {
    el.innerHTML = `<div class="error-box">${esc(d.error)}</div>`;
    return;
  }
  let rows = "";
  for (const c of d.shared_clues || []) {
    rows += `<tr>
      <td>${esc(c.clue_type)}</td>
      <td class="mono">${esc(c.clue_value)}</td>
      <td>${c.base_weight}</td>
      <td>${c.degree}</td>
      <td>${c.final_weight.toFixed(3)}</td>
      <td>${esc(c.discount_reason)}</td>
    </tr>`;
  }
  el.innerHTML = `<div class="card">
    <h4>Pair Score: ${d.direct_score.toFixed(4)} ${bandBadge(d.direct_band)}</h4>
    <p>${esc(d.summary)}</p>
    ${d.cap_applied ? `<p><b>Cap applied:</b> ${esc(d.cap_applied)}</p>` : ""}
    ${rows ? `<table class="mini"><thead><tr><th>Type</th><th>Shared</th><th>Base</th><th>Deg</th><th>Final</th><th>Discount</th></tr></thead><tbody>${rows}</tbody></table>` : ""}
  </div>`;
}

async function loadDisruption(campId) {
  if (!campId) return;
  const resp = await fetch(`/api/disrupt/${encodeURIComponent(campId)}`);
  const d = await resp.json();
  let html = `<div class="card">
    <h4>${esc(d.headline)}</h4>
    <p class="muted">${esc(d.simulation_disclaimer)}</p>
  </div>`;
  for (const a of d.actions || []) {
    html += `<div class="card">
      <h4>#${a.rank} [${esc(a.type)}] <span class="mono">${esc(a.target)}</span></h4>
      <p><b>Agency:</b> ${esc(a.agency)} | <b>Urgency:</b> ${esc(a.urgency)}</p>
      <p>${esc(a.rationale)} (Cumulative: <b>${a.cumulative_affected_count}/${d.total_count}</b> = ${a.cumulative_pct}%)</p>
      <p class="muted">Evidence: ${esc(a.evidence_ids.slice(0, 6).join(", "))}</p>
    </div>`;
  }
  if (d.excluded_shared_infra && d.excluded_shared_infra.length) {
    html += `<div class="card"><h4>Excluded Shared Infrastructure (Safety Guard)</h4>`;
    for (const ex of d.excluded_shared_infra) {
      html += `<p class="muted"><span class="mono">${esc(ex.target)}</span> (${esc(ex.type)}): ${esc(ex.reason)}</p>`;
    }
    html += `</div>`;
  }
  document.getElementById("disrupt-content").innerHTML = html;
}

async function loadScores(heldOut = false) {
  const el = document.getElementById("scores-content");
  el.innerHTML = `<div class="empty-state">Computing B-cubed metrics${heldOut ? " + 5 held-out seeds" : ""}...</div>`;
  const resp = await fetch(`/api/scores?held_out=${heldOut}`);
  const s = await resp.json();
  const m = s.main;
  let html = `<div class="card">
    <h4>Main System (B-Cubed)</h4>
    <p><b>Overall:</b> P=${m.overall_precision} R=${m.overall_recall} <b>F1=${m.overall_f1}</b></p>
    <p><b>Campaign-Only:</b> P=${m.campaign_precision} R=${m.campaign_recall} <b>F1=${m.campaign_f1}</b></p>
    <p class="muted">Clusters: ${m.clusters_found} | Mis-grouped items: ${m.error_count}</p>
  </div>`;

  html += `<div class="card"><h4>Baselines</h4><table class="mini">
    <thead><tr><th>System</th><th>Overall F1</th><th>Camp P</th><th>Camp R</th><th>Camp F1</th></tr></thead><tbody>`;
  for (const [k, v] of Object.entries(s.baselines)) {
    html += `<tr><td>${esc(k)}</td><td>${v.overall_f1}</td><td>${v.campaign_precision}</td><td>${v.campaign_recall}</td><td>${v.campaign_f1}</td></tr>`;
  }
  html += `</tbody></table></div>`;

  html += `<div class="card"><h4>Family Ablation</h4><table class="mini">
    <thead><tr><th>Ablation</th><th>Overall F1</th><th>Camp P</th><th>Camp R</th><th>Camp F1</th></tr></thead><tbody>`;
  for (const [k, v] of Object.entries(s.ablation)) {
    html += `<tr><td>${esc(k)}</td><td>${v.overall_f1}</td><td>${v.campaign_precision}</td><td>${v.campaign_recall}</td><td>${v.campaign_f1}</td></tr>`;
  }
  html += `</tbody></table></div>`;

  if (s.held_out && s.held_out.mean_campaign_f1 !== undefined) {
    const h = s.held_out;
    html += `<div class="card"><h4>Held-Out 5 Seeds (Frozen Weights)</h4>
      <p>Mean Overall F1: <b>${h.mean_overall_f1}</b> (Worst: ${h.worst_overall_f1})</p>
      <p>Mean Campaign F1: <b>${h.mean_campaign_f1}</b> (Worst: ${h.worst_campaign_f1})</p>
    </div>`;
  }
  el.innerHTML = html;
}

async function runKundli() {
  const q = document.getElementById("kundli-input").value.trim();
  if (!q) return;
  const resp = await fetch("/api/kundli", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ q }),
  });
  const d = await resp.json();
  const el = document.getElementById("kundli-content");

  const verdictColor = d.verdict === "Consistent with records"
    ? "badge-strong"
    : (d.verdict === "Likely impersonation" ? "badge-weak" : "badge-unlinked");

  let html = `<div class="card">
    <h4>Verdict: <span class="badge ${verdictColor}">${esc(d.verdict)}</span> | Trust Score: <b>${d.trust_score}/100</b></h4>
    <p class="muted">${esc(d.synthetic_notice)}</p>
  </div>`;

  if (d.ignored_instructions && d.ignored_instructions.length) {
    html += `<div class="error-box"><b>Prompt Injection Ignored (Data Only):</b> ${esc(d.ignored_instructions.join("; "))}</div>`;
  }

  if (d.part_a_pivots && d.part_a_pivots.length) {
    html += `<div class="card"><h4>Part A Campaign Pivot Links</h4>`;
    for (const p of d.part_a_pivots) {
      html += `<p><span class="mono">${esc(p.indicator)}</span> (${esc(p.type)}):
        ${p.campaign_id ? `<b>${esc(p.campaign_id)}</b> (${p.linked_count} linked)` : (p.in_part_a_graph ? "In graph (Unattributed)" : "Not in Part A world")}
        ${p.in_part_a_graph ? `<button class="chip small" onclick="runPivotQuery('${esc(p.indicator)}')">Open Campaign in Graph</button>` : ""}
      </p>`;
    }
    html += `</div>`;
  }

  if (d.disambiguation_required) {
    html += `<div class="card"><h4>Same-Name Disambiguation (${d.matched_businesses.length} firms)</h4>
      <p class="muted">Multiple entities match this name; both are listed without guessing.</p>`;
    for (const mb of d.matched_businesses) {
      html += `<div class="card"><h4>${esc(mb.name)} (${esc(mb.business_id)})</h4>
        <p>Registry: <b>${esc(mb.sections.registry.status)}</b> (${esc(mb.sections.registry.record_id)})</p>
        <p>GST: <b>${esc(mb.sections.gst.status)}</b> (${esc(mb.sections.gst.record_id)})</p>
        <p>Regulator: <b>${esc(mb.sections.regulator.status)}</b> (${esc(mb.sections.regulator.record_id)})</p>
        <p>Official Domain: <span class="mono">${esc(mb.sections.footprint.official_domain.value)}</span></p>
      </div>`;
    }
    html += `</div>`;
  } else if (d.sections) {
    const s = d.sections;
    html += `<div class="card"><h4>4-Section Verification Record</h4>
      <p><b>Registry:</b> ${esc(s.registry.status)} — ${esc(s.registry.record_id)} (${esc(s.registry.entity_status)})</p>
      <p><b>GST:</b> ${esc(s.gst.status)} — ${esc(s.gst.record_id)} (${esc(s.gst.gst_status)})</p>
      <p><b>Regulator:</b> ${esc(s.regulator.status)} — ${esc(s.regulator.record_id)} (${esc(s.regulator.registration_status)})</p>
      <p><b>Footprint Domain:</b> ${esc(s.footprint.official_domain.status)} (<span class="mono">${esc(s.footprint.official_domain.value)}</span>)</p>
      <p><b>Footprint Phone:</b> ${esc(s.footprint.official_phone.status)} (<span class="mono">${esc(s.footprint.official_phone.value)}</span>)</p>
      <p><b>Footprint UPI:</b> ${esc(s.footprint.official_upi.status)} (<span class="mono">${esc(s.footprint.official_upi.value)}</span>)</p>
      <p class="muted">Not checked: ${esc((s.not_checked || []).join("; "))}</p>
    </div>`;
  }

  if (d.claim_checks && d.claim_checks.length) {
    html += `<div class="card"><h4>Claim-by-Claim Checks</h4><table class="mini"><thead><tr><th>Claim</th><th>Status</th><th>Detail</th></tr></thead><tbody>`;
    for (const c of d.claim_checks) {
      html += `<tr><td>${esc(c.claim)}</td><td><b>${esc(c.status)}</b></td><td>${esc(c.detail)}</td></tr>`;
    }
    html += `</tbody></table></div>`;
  }

  html += `<div class="card"><h4>Trust Score Arithmetic (0–100)</h4><table class="mini"><thead><tr><th>Delta</th><th>Reason</th><th>Evidence</th></tr></thead><tbody>`;
  for (const b of d.score_breakdown || []) {
    const sign = b.delta >= 0 ? `+${b.delta}` : `${b.delta}`;
    html += `<tr><td><b>${sign}</b></td><td>${esc(b.reason)}</td><td class="mono">${esc(b.evidence)}</td></tr>`;
  }
  html += `</tbody></table></div>`;

  el.innerHTML = html;
}

function switchTab(name) {
  document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${name}`));
}

async function refreshHealth() {
  const resp = await fetch("/api/health");
  const h = await resp.json();
  document.getElementById("status-pill").textContent =
    `${h.observations} obs | ${h.indicators} nodes | ${h.campaigns} clusters`;
}

document.addEventListener("DOMContentLoaded", async () => {
  initGraph();
  await refreshHealth();
  await loadCampaigns();
  loadScores(false);

  // Auto-load initial Courier multi-hop chain for an immediately clean visual
  await runPivotQuery("+91-00000-33001");

  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  document.getElementById("search-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const q = document.getElementById("seed-input").value.trim();
    if (q) runPivotQuery(q);
  });

  document.querySelectorAll(".sample-strip .chip").forEach((btn) => {
    btn.addEventListener("click", () => runPivotQuery(btn.dataset.seed));
  });

  document.getElementById("toggle-weak").addEventListener("change", () => {
    if (lastPivot) renderPivotGraph(lastPivot);
  });

  document.getElementById("layout-select").addEventListener("change", () => {
    if (lastPivot && lastPivot.found) applyGraphLayout(lastPivot.seed);
  });

  document.getElementById("edge-mode-select").addEventListener("change", () => {
    if (lastPivot) renderPivotGraph(lastPivot);
  });

  document.getElementById("btn-fit").addEventListener("click", () => {
    if (cy) {
      cy.elements().removeClass("dimmed");
      cy.fit(undefined, 32);
    }
  });

  document.getElementById("btn-whynot").addEventListener("click", runWhyNot);
  document.querySelectorAll(".wn-presets .chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.getElementById("wn-a").value = btn.dataset.a;
      document.getElementById("wn-b").value = btn.dataset.b;
      runWhyNot();
    });
  });

  document.getElementById("disrupt-select").addEventListener("change", (e) => {
    loadDisruption(e.target.value);
  });

  document.getElementById("btn-run-heldout").addEventListener("click", () => loadScores(true));

  document.getElementById("btn-kundli").addEventListener("click", runKundli);
  document.querySelectorAll(".kundli-preset").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.getElementById("kundli-input").value = btn.dataset.q;
      runKundli();
    });
  });

  document.getElementById("btn-download-pdf").addEventListener("click", () => {
    if (currentTarget) window.open(`/api/casefile/${encodeURIComponent(currentTarget)}.pdf`);
  });
  document.getElementById("btn-download-json").addEventListener("click", () => {
    if (currentTarget) window.open(`/api/casefile/${encodeURIComponent(currentTarget)}.json`);
  });

  document.getElementById("upload-input").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    const resp = await fetch("/api/upload", { method: "POST", body: fd });
    const res = await resp.json();
    if (!resp.ok) {
      document.getElementById("evidence-panel").innerHTML =
        `<div class="error-box"><b>Upload Rejected:</b> ${esc(res.detail)}</div>`;
    } else {
      await refreshHealth();
      await loadCampaigns();
      document.getElementById("evidence-panel").innerHTML = `<div class="card">
        <h4>Live Upload Accepted</h4>
        <p>Added <b>${res.added_observations}</b> observation(s), <b>${res.new_indicators_count}</b> new indicator(s).</p>
        <p class="muted">New sample: ${esc((res.new_indicators_sample || []).join(", "))}</p>
      </div>`;
    }
    e.target.value = "";
  });
});

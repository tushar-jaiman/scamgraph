/* ScamGraph Investigator Console — Safe DOM rendering only, 100% offline */
"use strict";

const SVG_NS = "http:/" + "/www.w3.org/2000/svg";

// Okabe-Ito color-blind-safe campaign palette
const CAMP_COLORS = {
  "CAMP-01": "#0072B2",
  "CAMP-02": "#D55E00",
  "CAMP-03": "#009E73",
  "CAMP-04": "#CC79A7",
  "CAMP-05": "#E69F00",
};

const TYPE_SHAPES = {
  domain: "round-rectangle",
  upi: "diamond",
  phone: "hexagon",
  channel: "triangle",
  domain_group: "round-rectangle",
  hub: "octagon",
};

function makeSvgIcon(pathD) {
  const svg = `<svg xmlns="${SVG_NS}" viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="#f8fafc" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${pathD}</svg>`;
  return "data:image/svg+xml;utf8," + encodeURIComponent(svg);
}

const TYPE_ICONS = {
  domain: makeSvgIcon('<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>'),
  upi: makeSvgIcon('<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 10h18M7 15h4"/>'),
  phone: makeSvgIcon('<path d="M22 16.92v3a2 2 0 0 1-2.18 2A19.8 19.8 0 0 1 3.08 5.18 2 2 0 0 1 5.06 3h3a2 2 0 0 1 2 1.72c.12.9.34 1.77.65 2.6a2 2 0 0 1-.45 2.11L9 10.7a16 16 0 0 0 4.3 4.3l1.27-1.26a2 2 0 0 1 2.11-.45c.83.31 1.7.53 2.6.65A2 2 0 0 1 22 16.92z"/>'),
  channel: makeSvgIcon('<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>'),
  domain_group: makeSvgIcon('<rect x="4" y="4" width="12" height="12" rx="2"/><rect x="8" y="8" width="12" height="12" rx="2"/>'),
  hub: makeSvgIcon('<rect x="3" y="4" width="18" height="6" rx="1"/><rect x="3" y="14" width="18" height="6" rx="1"/>'),
};

// Safe DOM helper (never uses raw HTML string injection)
function el(tag, attrs, children) {
  const node = document.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v === undefined || v === null) continue;
      if (k === "className") node.className = v;
      else if (k === "textContent") node.textContent = v;
      else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
      else node.setAttribute(k, String(v));
    }
  }
  if (children !== undefined && children !== null) {
    const arr = Array.isArray(children) ? children : [children];
    for (const ch of arr) {
      if (ch === undefined || ch === null) continue;
      if (typeof ch === "string" || typeof ch === "number") {
        node.appendChild(document.createTextNode(String(ch)));
      } else {
        node.appendChild(ch);
      }
    }
  }
  return node;
}

function clearNode(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
}

function bandBadgeEl(band) {
  const b = String(band || "Unlinked").toLowerCase();
  let cls = "badge badge-unlinked";
  if (b === "strong") cls = "badge badge-strong";
  else if (b === "probable") cls = "badge badge-probable";
  else if (b.includes("weak")) cls = "badge badge-weak";
  return el("span", { className: cls, textContent: band || "Unlinked" });
}

function detectIndicatorType(raw) {
  const s = String(raw || "").trim();
  if (!s) return "Auto-detect";
  if (s.includes("@")) return "UPI ID";
  if (/^\+?91[\s-]*0{5}[\s-]*\d{5}$/.test(s) || /^0{5}\d{5}$/.test(s)) return "Phone";
  if (/^(?:\d{1,3}\.){3}\d{1,3}$/.test(s)) return "IP";
  if (/^(tg|wa)-/i.test(s)) return "Channel";
  if (/^TRK-/i.test(s)) return "Tracking ID";
  if (/^cert-fp-/i.test(s)) return "TLS Cert";
  if (s.toLowerCase().includes(".example") || s.includes("://")) return "Domain";
  return "Text";
}

function nodeColor(campId, isWeak, isHub) {
  if (isHub) return "#475569";
  if (isWeak) return "#64748b";
  if (campId && CAMP_COLORS[campId]) return CAMP_COLORS[campId];
  return "#64748b";
}

function boundSizeByDegree(deg, isSeed, isGroup, isHub) {
  if (isSeed) return 44;
  if (isGroup) return 38;
  if (isHub) return 30;
  const d = Number(deg || 1);
  return Math.max(22, Math.min(42, Math.round(20 + Math.sqrt(d) * 4.2)));
}

function shortLabel(val) {
  if (!val) return "";
  const s = String(val).replace(/\.example$/i, "");
  return s.length > 22 ? s.slice(0, 19) + "..." : s;
}

// Application state
const appState = {
  cy: null,
  lastPivot: null,
  currentTarget: null,
  campaigns: [],
  expandedGroups: new Set(),
  worldMode: false,
  replaySteps: [],
  replayTimer: null,
  replayIndex: 0,
  disruptDimActive: false,
  lastDisruption: null,
};

function getFilters() {
  const types = new Set(Array.from(document.querySelectorAll(".flt-type:checked")).map((c) => c.value));
  const bands = new Set(Array.from(document.querySelectorAll(".flt-band:checked")).map((c) => c.value));
  const camps = new Set(Array.from(document.querySelectorAll(".flt-camp:checked")).map((c) => c.value));
  return {
    types,
    bands,
    camps,
    showWeak: document.getElementById("toggle-weak").checked,
    groupDomains: document.getElementById("toggle-group-domains").checked,
    showHubs: document.getElementById("toggle-hubs").checked,
    backboneOnly: document.getElementById("toggle-backbone").checked,
  };
}

function initGraph() {
  appState.cy = cytoscape({
    container: document.getElementById("cy"),
    elements: [],
    wheelSensitivity: 0.25,
    textureOnViewport: true,
    hideEdgesOnViewport: false,
    style: [
      {
        selector: "node",
        style: {
          "background-color": "data(color)",
          "background-image": "data(icon)",
          "background-width": "58%",
          "background-height": "58%",
          shape: "data(shape)",
          label: "data(shortLabel)",
          "font-size": 10,
          "font-weight": 600,
          color: "#f8fafc",
          "text-valign": "bottom",
          "text-margin-y": 5,
          "text-background-color": "#0f172a",
          "text-background-opacity": 0.9,
          "text-background-padding": "2px",
          "text-background-shape": "roundrectangle",
          "text-border-width": 0.6,
          "text-border-color": "#334155",
          "text-opacity": "data(labelOpacity)",
          width: "data(size)",
          height: "data(size)",
          "border-width": "data(borderW)",
          "border-color": "data(borderColor)",
          "border-style": "data(borderStyle)",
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
          "arrow-scale": 0.72,
          opacity: 0.72,
        },
      },
      { selector: ".dimmed", style: { opacity: 0.14 } },
      { selector: ".label-on", style: { "text-opacity": 1 } },
      {
        selector: "node.path-hi",
        style: { "border-width": 4, "border-color": "#38bdf8", "text-opacity": 1, opacity: 1 },
      },
      {
        selector: "edge.path-hi",
        style: { "line-color": "#38bdf8", "target-arrow-color": "#38bdf8", width: 4.5, opacity: 1 },
      },
      {
        selector: "node.replay-hi",
        style: { "border-width": 5, "border-color": "#facc15", "text-opacity": 1, opacity: 1 },
      },
      {
        selector: "edge.replay-hi",
        style: { "line-color": "#facc15", "target-arrow-color": "#facc15", width: 5, opacity: 1 },
      },
      {
        selector: "node:selected",
        style: { "border-width": 4, "border-color": "#facc15", "text-opacity": 1, opacity: 1 },
      },
    ],
  });

  const cy = appState.cy;

  // Hover: highlight neighbors & show labels, fade rest
  cy.on("mouseover", "node", (evt) => {
    if (cy.elements(".path-hi").length > 0) return;
    const node = evt.target;
    const nbrs = node.closedNeighborhood();
    cy.elements().addClass("dimmed");
    nbrs.removeClass("dimmed").addClass("label-on");
  });

  cy.on("mouseout", "node", () => {
    if (cy.elements(".path-hi").length > 0) return;
    cy.elements().removeClass("dimmed label-on");
  });

  // Zoom threshold: labels appear on zoom >= 1.15 or hover/selection
  cy.on("zoom", () => {
    const showAll = cy.zoom() >= 1.15 && cy.nodes().length <= 160;
    cy.batch(() => {
      cy.nodes().forEach((n) => {
        const base = n.data("alwaysLabel") ? 1 : (showAll ? 1 : 0);
        n.data("labelOpacity", base);
      });
    });
  });

  // Click node: highlight seed-to-node path and open Evidence drawer
  cy.on("tap", "node", (evt) => {
    const node = evt.target;
    const d = node.data();
    highlightSeedPath(d);
    renderNodeEvidence(d);
  });

  // Click edge: highlight edge + show reason, evidence IDs & arithmetic
  cy.on("tap", "edge", (evt) => {
    const edge = evt.target;
    cy.elements().removeClass("path-hi label-on").addClass("dimmed");
    edge.removeClass("dimmed").addClass("path-hi");
    edge.connectedNodes().removeClass("dimmed").addClass("label-on");
    renderEdgeEvidence(edge.data());
  });

  // Double-click node: expand group or fetch 1-hop neighbors from /api/neighbors
  cy.on("dbltap", "node", async (evt) => {
    const d = evt.target.data();
    if (d.type === "domain_group") {
      appState.expandedGroups.add(d.groupKey);
      if (appState.lastPivot) renderPivotGraph(appState.lastPivot);
      return;
    }
    if (d.type === "hub") return;
    await expandNodeNeighbors(d.id);
  });

  // Click canvas background: clear highlights
  cy.on("tap", (evt) => {
    if (evt.target === cy) {
      cy.elements().removeClass("dimmed path-hi label-on replay-hi");
    }
  });
}

function highlightSeedPath(nodeData) {
  const cy = appState.cy;
  cy.elements().removeClass("path-hi label-on replay-hi");
  const raw = nodeData.raw || {};
  const hopPath = raw.hop_path || (appState.lastPivot?.seed ? [appState.lastPivot.seed, nodeData.id] : [nodeData.id]);

  if (hopPath.length >= 1) {
    cy.elements().addClass("dimmed");
    for (let i = 0; i < hopPath.length; i++) {
      const n = cy.getElementById(hopPath[i]);
      if (n.length) n.removeClass("dimmed").addClass("path-hi");
      if (i < hopPath.length - 1) {
        const u = hopPath[i];
        const v = hopPath[i + 1];
        const e1 = cy.edges(`[source="${u}"][target="${v}"], [source="${v}"][target="${u}"]`);
        if (e1.length) e1.removeClass("dimmed").addClass("path-hi");
      }
    }
  }
}

async function expandNodeNeighbors(nodeId) {
  const resp = await fetch(`/api/neighbors?q=${encodeURIComponent(nodeId)}`);
  const data = await resp.json();
  if (!data.found || !data.neighbors.length) return;
  const cy = appState.cy;
  const parentNode = cy.getElementById(nodeId);
  const parentHop = parentNode.length ? (parentNode.data("hop") || 1) : 1;
  const toAdd = [];
  for (const nb of data.neighbors.slice(0, 25)) {
    if (cy.getElementById(nb.indicator).length === 0) {
      const isWeak = nb.band === "Weak lead";
      toAdd.push({
        group: "nodes",
        data: {
          id: nb.indicator,
          shortLabel: shortLabel(nb.indicator),
          type: nb.type,
          shape: TYPE_SHAPES[nb.type] || "ellipse",
          icon: TYPE_ICONS[nb.type] || TYPE_ICONS.domain,
          campaign: nb.campaign,
          confidence: nb.confidence,
          band: nb.band,
          hop: parentHop + 1,
          degree: nb.degree,
          color: nodeColor(nb.campaign, isWeak, false),
          size: boundSizeByDegree(nb.degree, false, false, false),
          borderW: 1.5,
          borderColor: "#0b1120",
          borderStyle: "solid",
          alwaysLabel: false,
          labelOpacity: 1,
          raw: { ...nb, hop_path: [appState.lastPivot?.seed || nodeId, nodeId, nb.indicator] },
        },
      });
    }
    const existingEdge = cy.edges(`[source="${nodeId}"][target="${nb.indicator}"], [source="${nb.indicator}"][target="${nodeId}"]`);
    if (existingEdge.length === 0) {
      const isWeak = nb.band === "Weak lead";
      toAdd.push({
        group: "edges",
        data: {
          id: `exp:${nodeId}->${nb.indicator}`,
          source: nodeId,
          target: nb.indicator,
          width: 1.5 + nb.confidence * 3.2,
          color: isWeak ? "#E69F00" : "#38bdf8",
          lineStyle: isWeak ? "dashed" : "solid",
          arrow: "triangle",
          edgeInfo: {
            source: nodeId,
            target: nb.indicator,
            confidence: nb.confidence,
            band: nb.band,
            reason: nb.reason,
            evidence_ids: nb.evidence_ids,
            breakdown: nb.breakdown,
          },
        },
      });
    }
  }
  if (toAdd.length) {
    cy.add(toAdd);
    applyGraphLayout(appState.lastPivot?.seed);
  }
}

function applyGraphLayout(seedId) {
  const cy = appState.cy;
  if (!cy || cy.nodes().length === 0) return;
  const mode = document.getElementById("layout-select").value;
  if (cy.nodes().length > 180 || mode === "by-hop") {
    cy.layout({
      name: "concentric",
      animate: false,
      padding: 34,
      minNodeSpacing: cy.nodes().length > 180 ? 18 : 48,
      avoidOverlap: true,
      concentric: (node) => {
        if (node.id() === seedId) return 100;
        const hop = node.data("hop");
        return Math.max(1, 50 - (hop ?? 4) * 10);
      },
      levelWidth: () => 1,
    }).run();
  } else {
    cy.layout({
      name: "cose",
      animate: false,
      randomize: false,
      padding: 36,
      nodeRepulsion: 26000,
      idealEdgeLength: 120,
      edgeElasticity: 90,
      gravity: 0.25,
      numIter: 800,
    }).run();
  }
  cy.fit(undefined, 28);
}

function showGraphOverlay(title, msg) {
  const ov = document.getElementById("graph-overlay");
  clearNode(ov);
  ov.appendChild(el("div", {}, [
    el("h3", { textContent: title }),
    el("p", { className: "muted", textContent: msg }),
  ]));
  ov.classList.remove("hidden");
}

function hideGraphOverlay() {
  document.getElementById("graph-overlay").classList.add("hidden");
}

function renderPivotGraph(data) {
  const cy = appState.cy;
  if (!cy) return;
  appState.worldMode = false;
  const flt = getFilters();

  if (!data || !data.found) {
    cy.elements().remove();
    showGraphOverlay(
      "Indicator not found",
      `No record matched "${data?.query || ""}". Try a .example domain, @fakepay/@testupi UPI, or +91-00000-NNNNN phone.`
    );
    return;
  }
  hideGraphOverlay();

  const seed = data.seed;
  const degrees = data.node_degrees || {};
  const elements = [];
  const addedNodes = new Set();

  addedNodes.add(seed);
  elements.push({
    group: "nodes",
    data: {
      id: seed,
      shortLabel: shortLabel(seed),
      type: data.seed_type,
      shape: TYPE_SHAPES[data.seed_type] || "ellipse",
      icon: TYPE_ICONS[data.seed_type] || TYPE_ICONS.domain,
      campaign: data.seed_campaign,
      confidence: 1.0,
      band: "Seed",
      hop: 0,
      degree: degrees[seed] || 1,
      color: nodeColor(data.seed_campaign, false, false),
      size: boundSizeByDegree(degrees[seed], true, false, false),
      borderW: 4,
      borderColor: "#facc15",
      borderStyle: "solid",
      alwaysLabel: true,
      labelOpacity: 1,
      raw: { indicator: seed, type: data.seed_type, confidence: 1.0, band: "Seed", reason: "Investigation anchor", evidence_ids: [], hop_path: [seed] },
    },
  });

  // Filter links by left-rail filters
  const filteredLinks = (data.links || []).filter((lk) => {
    if (!flt.types.has(lk.type)) return false;
    if (!flt.bands.has(lk.band)) return false;
    const campKey = lk.campaign && lk.campaign.startsWith("CAMP-") ? lk.campaign : "Unattributed";
    if (flt.camps.size > 0 && !flt.camps.has(campKey)) return false;
    return true;
  });

  // Identify intermediate bridge nodes used in hop_paths so we never collapse a bridge domain
  const bridgeNodes = new Set();
  for (const lk of filteredLinks) {
    const hp = lk.hop_path || [];
    for (let i = 0; i < hp.length - 1; i++) bridgeNodes.add(hp[i]);
  }

  // Group large leaf domain sets sharing the same parent + band when enabled
  const leafBuckets = {};
  const nonGroupedLinks = [];
  for (const lk of filteredLinks) {
    const hp = lk.hop_path || [seed, lk.indicator];
    const parent = hp.length >= 2 ? hp[hp.length - 2] : seed;
    if (flt.groupDomains && lk.type === "domain" && !bridgeNodes.has(lk.indicator)) {
      const gKey = `${parent}::${lk.band}::${lk.campaign}`;
      if (!leafBuckets[gKey]) leafBuckets[gKey] = { parent, band: lk.band, campaign: lk.campaign, items: [] };
      leafBuckets[gKey].items.push(lk);
    } else {
      nonGroupedLinks.push(lk);
    }
  }

  const renderLinks = [...nonGroupedLinks];
  const groupNodes = [];
  for (const [gKey, bucket] of Object.entries(leafBuckets)) {
    if (bucket.items.length > 8 && !appState.expandedGroups.has(gKey)) {
      // Keep top 3 exemplar domains visible; collapse the rest into 1 expandable group node
      renderLinks.push(...bucket.items.slice(0, 3));
      const rest = bucket.items.slice(3);
      groupNodes.push({ gKey, parent: bucket.parent, band: bucket.band, campaign: bucket.campaign, items: rest });
    } else {
      renderLinks.push(...bucket.items);
    }
  }

  for (const lk of renderLinks) {
    if (addedNodes.has(lk.indicator)) continue;
    addedNodes.add(lk.indicator);
    const hopDepth = lk.hop_path ? Math.max(1, lk.hop_path.length - 1) : 1;
    const deg = degrees[lk.indicator] || 1;
    elements.push({
      group: "nodes",
      data: {
        id: lk.indicator,
        shortLabel: shortLabel(lk.indicator),
        type: lk.type,
        shape: TYPE_SHAPES[lk.type] || "ellipse",
        icon: TYPE_ICONS[lk.type] || TYPE_ICONS.domain,
        campaign: lk.campaign,
        confidence: lk.confidence,
        band: lk.band,
        hop: hopDepth,
        degree: deg,
        color: nodeColor(lk.campaign, false, false),
        size: boundSizeByDegree(deg, false, false, false),
        borderW: 1.5,
        borderColor: "#0b1120",
        borderStyle: "solid",
        alwaysLabel: false,
        labelOpacity: 0,
        raw: lk,
      },
    });
  }

  for (const grp of groupNodes) {
    const gid = `group::${grp.gKey}`;
    addedNodes.add(gid);
    const rep = grp.items[0];
    const evAll = Array.from(new Set(grp.items.flatMap((x) => x.evidence_ids || []))).slice(0, 12);
    elements.push({
      group: "nodes",
      data: {
        id: gid,
        groupKey: grp.gKey,
        shortLabel: `+${grp.items.length} similar domains`,
        type: "domain_group",
        shape: TYPE_SHAPES.domain_group,
        icon: TYPE_ICONS.domain_group,
        campaign: grp.campaign,
        confidence: rep.confidence,
        band: grp.band,
        hop: rep.hop_path ? Math.max(1, rep.hop_path.length - 1) : 1,
        degree: grp.items.length,
        color: nodeColor(grp.campaign, false, false),
        size: boundSizeByDegree(grp.items.length, false, true, false),
        borderW: 2,
        borderColor: "#38bdf8",
        borderStyle: "dashed",
        alwaysLabel: true,
        labelOpacity: 1,
        raw: {
          indicator: `${grp.items.length} grouped domains (${grp.campaign})`,
          type: "domain_group",
          confidence: rep.confidence,
          band: grp.band,
          reason: `Grouped ${grp.items.length} sibling domains linked via ${grp.parent}. Double-click node to expand all.`,
          evidence_ids: evAll,
          hop_path: [seed, grp.parent, gid],
          grouped_items: grp.items,
          groupKey: grp.gKey,
        },
      },
    });
    if (addedNodes.has(grp.parent)) {
      elements.push({
        group: "edges",
        data: {
          id: `eg:${grp.parent}->${gid}`,
          source: grp.parent,
          target: gid,
          width: 1.5 + rep.confidence * 3.2,
          color: "#38bdf8",
          lineStyle: "solid",
          arrow: "triangle",
          edgeInfo: {
            source: grp.parent,
            target: `${grp.items.length} grouped domains`,
            confidence: rep.confidence,
            band: grp.band,
            reason: rep.reason,
            evidence_ids: evAll,
            breakdown: rep.arithmetic_breakdown,
          },
        },
      });
    }
  }

  // Edges for accepted nodes
  const edgeLookup = {};
  for (const e of data.edges || []) {
    edgeLookup[`${e.source}|${e.target}`] = e;
    edgeLookup[`${e.target}|${e.source}`] = e;
  }
  const addedEdgeKeys = new Set();
  const addGraphEdge = (u, v, eInfo) => {
    if (!addedNodes.has(u) || !addedNodes.has(v)) return;
    const ek = u < v ? `${u}|${v}` : `${v}|${u}`;
    if (addedEdgeKeys.has(ek)) return;
    addedEdgeKeys.add(ek);
    const conf = eInfo.confidence || 0.55;
    elements.push({
      group: "edges",
      data: {
        id: `e:${ek}`,
        source: u,
        target: v,
        width: 1.5 + conf * 3.5,
        color: conf >= 0.8 ? "#38bdf8" : "#64748b",
        lineStyle: "solid",
        arrow: flt.backboneOnly ? "triangle" : "none",
        edgeInfo: eInfo,
      },
    });
  };

  if (flt.backboneOnly) {
    for (const lk of renderLinks) {
      const hp = lk.hop_path || [];
      for (let i = 0; i < hp.length - 1; i++) {
        const u = hp[i], v = hp[i + 1];
        const eInfo = edgeLookup[`${u}|${v}`] || {
          source: u, target: v, confidence: lk.confidence, band: lk.band,
          reason: lk.reason, evidence_ids: lk.evidence_ids, breakdown: lk.arithmetic_breakdown,
        };
        addGraphEdge(u, v, eInfo);
      }
    }
  } else {
    for (const e of data.edges || []) addGraphEdge(e.source, e.target, e);
  }

  // Weak leads (dashed lines)
  if (flt.showWeak) {
    for (const wl of (data.weak_leads || []).slice(0, 15)) {
      if (!flt.types.has(wl.type)) continue;
      if (!addedNodes.has(wl.indicator)) {
        addedNodes.add(wl.indicator);
        elements.push({
          group: "nodes",
          data: {
            id: wl.indicator,
            shortLabel: shortLabel(wl.indicator),
            type: wl.type,
            shape: TYPE_SHAPES[wl.type] || "ellipse",
            icon: TYPE_ICONS[wl.type] || TYPE_ICONS.domain,
            campaign: "Weak lead",
            confidence: wl.confidence,
            band: wl.band,
            hop: 4,
            degree: degrees[wl.indicator] || 1,
            color: nodeColor(null, true, false),
            size: boundSizeByDegree(degrees[wl.indicator], false, false, false),
            borderW: 1.5,
            borderColor: "#E69F00",
            borderStyle: "dashed",
            alwaysLabel: false,
            labelOpacity: 0,
            raw: wl,
          },
        });
      }
      const prev = wl.hop_path && wl.hop_path.length >= 2 ? wl.hop_path[wl.hop_path.length - 2] : seed;
      if (addedNodes.has(prev)) {
        elements.push({
          group: "edges",
          data: {
            id: `w:${prev}->${wl.indicator}`,
            source: prev,
            target: wl.indicator,
            width: 1.8,
            color: "#E69F00",
            lineStyle: "dashed",
            arrow: "triangle",
            edgeInfo: {
              source: prev, target: wl.indicator, confidence: wl.confidence, band: wl.band,
              reason: wl.reason, evidence_ids: wl.evidence_ids, breakdown: wl.arithmetic_breakdown,
            },
          },
        });
      }
    }
  }

  // Hub infrastructure nodes shown as "not expanded", with reason
  if (flt.showHubs) {
    for (const hub of (data.hub_infra_not_expanded || []).slice(0, 5)) {
      const hid = `hub::${hub.type}::${hub.id}`;
      const anchor = addedNodes.has(hub.attached_to) ? hub.attached_to : seed;
      if (!addedNodes.has(hid)) {
        addedNodes.add(hid);
        elements.push({
          group: "nodes",
          data: {
            id: hid,
            shortLabel: `${shortLabel(hub.id)} [not expanded]`,
            type: "hub",
            shape: TYPE_SHAPES.hub,
            icon: TYPE_ICONS.hub,
            campaign: "Hub (not expanded)",
            confidence: hub.score,
            band: hub.band,
            hop: 2,
            degree: hub.degree,
            color: nodeColor(null, false, true),
            size: boundSizeByDegree(hub.degree, false, false, true),
            borderW: 2,
            borderColor: "#E69F00",
            borderStyle: "dotted",
            alwaysLabel: true,
            labelOpacity: 1,
            raw: {
              indicator: `${hub.id} [${hub.type}, deg=${hub.degree}]`,
              type: "hub",
              confidence: hub.score,
              band: "Not expanded",
              reason: hub.reason,
              evidence_ids: hub.evidence_ids,
              hop_path: [seed, anchor, hid],
            },
          },
        });
      }
      elements.push({
        group: "edges",
        data: {
          id: `eh:${anchor}->${hid}`,
          source: anchor,
          target: hid,
          width: 1.4,
          color: "#64748b",
          lineStyle: "dotted",
          arrow: "none",
          edgeInfo: {
            source: anchor, target: hub.id, confidence: hub.score, band: "Not expanded",
            reason: hub.reason, evidence_ids: hub.evidence_ids, breakdown: {},
          },
        },
      });
    }
  }

  cy.batch(() => {
    cy.elements().remove();
    cy.add(elements);
  });
  applyGraphLayout(seed);

  if (elements.length <= 1) {
    showGraphOverlay(
      "Isolated indicator (0 links >= 0.55)",
      `${seed} has no strong or probable links matching the current filters. Toggle Weak leads or inspect Why Not Linked.`
    );
  }
}

async function load600NodeWorld() {
  const cy = appState.cy;
  appState.worldMode = true;
  hideGraphOverlay();
  const resp = await fetch("/api/world-graph?limit=600");
  const w = await resp.json();
  const elements = [];
  const campRingMap = { "CAMP-01": 0, "CAMP-02": 1, "CAMP-03": 2, "CAMP-04": 3, "CAMP-05": 4 };
  for (const n of w.nodes) {
    const camp = n.campaign && n.campaign.startsWith("CAMP-") ? n.campaign : "Unattributed";
    const ring = camp in campRingMap ? campRingMap[camp] : 5;
    elements.push({
      group: "nodes",
      data: {
        id: n.id,
        shortLabel: shortLabel(n.id),
        type: n.type,
        shape: TYPE_SHAPES[n.type] || "ellipse",
        icon: TYPE_ICONS[n.type] || TYPE_ICONS.domain,
        campaign: camp,
        confidence: 1,
        band: "World",
        hop: ring,
        degree: n.degree,
        color: nodeColor(camp, camp === "Unattributed", false),
        size: boundSizeByDegree(n.degree, false, false, false),
        borderW: 1,
        borderColor: "#0b1120",
        borderStyle: "solid",
        alwaysLabel: false,
        labelOpacity: 0,
        raw: { indicator: n.id, type: n.type, confidence: 1, band: camp, reason: `World node (degree=${n.degree})`, evidence_ids: [] },
      },
    });
  }
  for (const e of w.edges) {
    elements.push({
      group: "edges",
      data: {
        id: `wg:${e.source}|${e.target}`,
        source: e.source,
        target: e.target,
        width: 1.2 + e.confidence * 2.2,
        color: e.confidence >= 0.8 ? "#38bdf8" : "#475569",
        lineStyle: "solid",
        arrow: "none",
        edgeInfo: { ...e, reason: `World edge (w=${e.confidence})`, breakdown: {} },
      },
    });
  }
  cy.batch(() => {
    cy.elements().remove();
    cy.add(elements);
  });
  applyGraphLayout(null);
  document.getElementById("replay-caption").textContent =
    `Loaded ${w.total_nodes} world nodes and ${w.total_edges} edges (>= 0.55). Zoom in or hover to view labels.`;
}

function updateSummaryStrip(data) {
  const s = data.summary || {};
  document.getElementById("sum-seed").textContent = data.found ? data.seed : (data.query || "—");
  document.getElementById("sum-connected").textContent = data.found ? `${s.connected_count} (+${s.weak_count} weak)` : "0";
  document.getElementById("sum-campaign").textContent = data.found ? `${s.campaign_id} — ${s.campaign_name}` : "Not found";
  document.getElementById("sum-band").textContent = data.found ? s.confidence_band : "—";
  const c = s.counts || {};
  document.getElementById("sum-routes").textContent = data.found
    ? `${c.domain || 0} dom · ${c.upi || 0} UPI · ${(c.phone || 0) + (c.channel || 0)} contact`
    : "—";
  const d = s.active_dates || {};
  document.getElementById("sum-dates").textContent = (d.first_seen && d.last_seen) ? `${d.first_seen} → ${d.last_seen}` : "—";
}

function renderNodeEvidence(d) {
  const body = document.getElementById("evidence-body");
  clearNode(body);
  document.getElementById("drawer-sub").textContent = d.type || "Node";

  const raw = d.raw || {};
  const conf = Number(d.confidence || 0);
  const card = el("div", { className: "card" }, [
    el("h4", { className: "mono", textContent: raw.indicator || d.id }),
    el("p", { className: "muted", textContent: `Type: ${d.type} · Cluster: ${d.campaign || "Unattributed"} · Degree: ${d.degree ?? 1}` }),
    el("div", { style: "display:flex;align-items:center;gap:8px;margin-top:4px;" }, [
      bandBadgeEl(d.band),
      el("strong", { textContent: conf.toFixed(4) }),
      el("span", { className: "muted", textContent: "heuristic score (not probability)" }),
    ]),
    el("div", { className: "conf-bar-track" }, [
      el("div", { className: "conf-bar-fill", style: `width:${Math.min(100, Math.round(conf * 100))}%` }),
    ]),
    el("p", { textContent: raw.reason || "Investigation anchor." }),
  ]);

  if (raw.hop_path && raw.hop_path.length > 1) {
    const ol = el("ol", { className: "path-list" });
    raw.hop_path.forEach((stepNode) => ol.appendChild(el("li", { className: "mono", textContent: stepNode })));
    card.appendChild(el("strong", { textContent: "Path from seed:" }));
    card.appendChild(ol);
  }

  if (d.type === "domain_group" && raw.grouped_items) {
    card.appendChild(el("button", {
      className: "btn btn-primary btn-full",
      textContent: `Expand ${raw.grouped_items.length} grouped domains`,
      onclick: () => {
        appState.expandedGroups.add(raw.groupKey);
        if (appState.lastPivot) renderPivotGraph(appState.lastPivot);
      },
    }));
  } else if (d.type !== "hub") {
    card.appendChild(el("button", {
      className: "btn btn-primary btn-full",
      textContent: "Pivot from this indicator",
      onclick: () => runPivotQuery(d.id),
    }));
  }

  const evIds = raw.evidence_ids || [];
  const details = el("details", { style: "margin-top:8px;" }, [
    el("summary", { className: "muted", textContent: `Arithmetic & Evidence (${evIds.length} IDs)` }),
    el("p", { className: "mono", style: "margin-top:6px;", textContent: evIds.join(", ") || "None (anchor)" }),
  ]);
  if (raw.arithmetic_breakdown) {
    details.appendChild(el("pre", {
      className: "mono",
      style: "white-space:pre-wrap;margin-top:6px;",
      textContent: JSON.stringify(raw.arithmetic_breakdown, null, 2),
    }));
  }
  card.appendChild(details);
  body.appendChild(card);
}

function renderDefaultDrawer(data) {
  const body = document.getElementById("evidence-body");
  clearNode(body);
  if (!data || !data.found) {
    document.getElementById("drawer-sub").textContent = "Not found";
    body.appendChild(el("div", { className: "error-box", textContent: `No synthetic indicator matched "${data?.query || ""}".` }));
    return;
  }
  document.getElementById("drawer-sub").textContent = `${data.links.length} links`;
  const steps = data.narration?.steps || [];
  const narCard = el("div", { className: "card" }, [
    el("h4", { textContent: "Rule-Based Explainer" }),
    el("p", { className: "muted", textContent: data.narration?.mode || "" }),
  ]);
  for (const st of steps) {
    narCard.appendChild(el("p", { style: "margin:4px 0;font-size:0.77rem;", textContent: `${st.step}. ${st.action}: ${st.detail}` }));
  }
  body.appendChild(narCard);

  if (data.snippets && data.snippets.length) {
    const snipCard = el("div", { className: "card" }, [
      el("h4", { textContent: "Inert Page Snippets (Untrusted Data)" }),
      el("p", { className: "muted", textContent: "Rendered strictly via textContent; never obeyed or scored." }),
    ]);
    for (const sn of data.snippets) {
      snipCard.appendChild(el("p", { className: "mono", textContent: `${sn.indicator} (${sn.id}): ${sn.text}` }));
    }
    body.appendChild(snipCard);
  }

  // Grouped linked indicators list for quick keyboard/click navigation
  if (data.links && data.links.length) {
    const grouped = {};
    for (const lk of data.links) {
      (grouped[lk.type] = grouped[lk.type] || []).push(lk);
    }
    for (const [tName, items] of Object.entries(grouped)) {
      const det = el("details", { className: "card", open: items.length <= 8 ? "open" : null }, [
        el("summary", { className: "group-summary", textContent: `${tName.toUpperCase()} (${items.length})` }),
      ]);
      for (const it of items.slice(0, 30)) {
        const row = el("div", {
          className: "link-row",
          tabindex: "0",
          onclick: () => {
            const cyNode = appState.cy?.getElementById(it.indicator);
            if (cyNode && cyNode.length) {
              highlightSeedPath(cyNode.data());
              renderNodeEvidence(cyNode.data());
            } else {
              renderNodeEvidence({ id: it.indicator, type: it.type, campaign: it.campaign, confidence: it.confidence, band: it.band, degree: 1, raw: it });
            }
          },
        }, [
          el("div", { style: "display:flex;align-items:center;justify-content:space-between;gap:6px;" }, [
            el("span", { className: "mono", textContent: it.indicator }),
            bandBadgeEl(it.band),
          ]),
          el("div", { className: "muted", textContent: `${it.confidence.toFixed(2)} — ${it.reason}` }),
        ]);
        det.appendChild(row);
      }
      body.appendChild(det);
    }
  }
}

function renderEdgeEvidence(d) {
  const body = document.getElementById("evidence-body");
  clearNode(body);
  const e = d.edgeInfo || {};
  document.getElementById("drawer-sub").textContent = "Edge evidence";
  const conf = Number(e.confidence || 0);
  const evIds = e.evidence_ids || [];
  const card = el("div", { className: "card" }, [
    el("h4", { textContent: "Connection Evidence" }),
    el("p", { className: "mono", textContent: `${e.source} <-> ${e.target}` }),
    el("div", { style: "display:flex;align-items:center;gap:8px;margin-top:4px;" }, [
      bandBadgeEl(e.band),
      el("strong", { textContent: conf.toFixed(4) }),
      el("span", { className: "muted", textContent: "heuristic score" }),
    ]),
    el("div", { className: "conf-bar-track" }, [
      el("div", { className: "conf-bar-fill", style: `width:${Math.min(100, Math.round(conf * 100))}%` }),
    ]),
    el("p", { style: "font-weight:600;", textContent: e.reason || "" }),
    el("details", { style: "margin-top:8px;" }, [
      el("summary", { className: "muted", textContent: `Score Arithmetic & Evidence (${evIds.length} IDs)` }),
      el("p", { className: "mono", style: "margin-top:6px;", textContent: `Evidence: ${evIds.join(", ") || "None"}` }),
      el("pre", { className: "mono", style: "white-space:pre-wrap;", textContent: JSON.stringify(e.breakdown || {}, null, 2) }),
    ]),
  ]);
  body.appendChild(card);
}

async function runPivotQuery(raw) {
  document.getElementById("seed-input").value = raw;
  document.getElementById("detected-type-pill").textContent = detectIndicatorType(raw);
  appState.expandedGroups.clear();
  switchTab("investigate");

  const body = document.getElementById("evidence-body");
  clearNode(body);
  body.appendChild(el("div", { className: "empty-box", textContent: `Investigating ${raw}...` }));

  try {
    const resp = await fetch(`/api/pivot?q=${encodeURIComponent(raw)}`);
    const data = await resp.json();
    appState.lastPivot = data;
    buildReplaySteps(data);
    resetReplay();
    updateSummaryStrip(data);
    renderPivotGraph(data);
    renderDefaultDrawer(data);

    appState.currentTarget = data.found
      ? (data.seed_campaign && data.seed_campaign.startsWith("CAMP-") ? data.seed_campaign : data.seed)
      : null;
    document.getElementById("btn-download-pdf").disabled = !appState.currentTarget;
    document.getElementById("btn-download-json").disabled = !appState.currentTarget;
  } catch (err) {
    clearNode(body);
    body.appendChild(el("div", { className: "error-box", textContent: `Request error: ${err.message}` }));
  }
}

function switchTab(tabName) {
  document.querySelectorAll(".tab").forEach((t) => {
    const active = t.dataset.tab === tabName;
    t.classList.toggle("active", active);
    t.setAttribute("aria-selected", active ? "true" : "false");
  });

  const ws = document.getElementById("workspace");
  const isGraphMode = tabName === "investigate" || tabName === "disrupt";
  ws.classList.toggle("mode-graph", isGraphMode);
  ws.classList.toggle("mode-panel", !isGraphMode);

  document.getElementById("left-rail").classList.toggle("hidden", !isGraphMode);
  document.getElementById("center-graph-pane").classList.toggle("hidden", !isGraphMode);
  document.getElementById("right-drawer").classList.toggle("hidden", !isGraphMode);
  document.getElementById("center-panel-pane").classList.toggle("hidden", isGraphMode);

  document.getElementById("drawer-investigate").classList.toggle("hidden", tabName !== "investigate");
  document.getElementById("drawer-disrupt").classList.toggle("hidden", tabName !== "disrupt");

  document.querySelectorAll("#center-panel-pane .subpanel").forEach((p) => {
    p.classList.toggle("hidden", p.id !== `panel-${tabName}`);
  });

  if (isGraphMode && appState.cy) {
    appState.cy.resize();
    appState.cy.fit(undefined, 28);
  }
  if (tabName === "disrupt" && appState.campaigns.length) {
    const sel = document.getElementById("disrupt-select");
    if (sel.value) loadDisruption(sel.value);
  } else if (tabName !== "disrupt" && appState.disruptDimActive) {
    appState.disruptDimActive = false;
    if (appState.cy) appState.cy.elements().removeClass("dimmed path-hi replay-hi");
  }
  if (tabName === "scores" && document.getElementById("panel-scores").childElementCount === 0) {
    loadScoresPanel(false);
  }
}

function buildCampaignFilters(campaigns) {
  const box = document.getElementById("campaign-filters");
  clearNode(box);
  for (const c of campaigns) {
    const cb = el("input", { type: "checkbox", className: "flt-camp", value: c.campaign_id, checked: "checked" });
    cb.addEventListener("change", () => { if (appState.lastPivot) renderPivotGraph(appState.lastPivot); });
    box.appendChild(el("label", { className: "chk" }, [cb, `${c.campaign_id} (${c.indicator_counts.total})`]));
  }
  const cbUn = el("input", { type: "checkbox", className: "flt-camp", value: "Unattributed", checked: "checked" });
  cbUn.addEventListener("change", () => { if (appState.lastPivot) renderPivotGraph(appState.lastPivot); });
  box.appendChild(el("label", { className: "chk" }, [cbUn, "Unattributed"]));
}

async function refreshHealthAndCampaigns() {
  const [hResp, cResp] = await Promise.all([fetch("/api/health"), fetch("/api/campaigns")]);
  const h = await hResp.json();
  const cData = await cResp.json();
  appState.campaigns = cData.campaigns || [];
  document.getElementById("status-pill").textContent = `${h.observations} obs · ${h.indicators} nodes · ${h.campaigns} clusters`;
  buildCampaignFilters(appState.campaigns);
  renderCampaignsPanel(appState.campaigns, cData.unattributed_count || 0);

  const dSel = document.getElementById("disrupt-select");
  clearNode(dSel);
  for (const c of appState.campaigns) {
    dSel.appendChild(el("option", { value: c.campaign_id, textContent: `${c.campaign_id} — ${c.name}` }));
  }
}

// Stage 2: Investigator Replay ("Rule-based explainer") & Why Not Linked
function buildReplaySteps(data) {
  appState.replaySteps = [];
  if (!data || !data.found) return;
  const steps = [];
  steps.push({
    nodes: [data.seed],
    edges: [],
    caption: `Start at ${data.seed_type} "${data.seed}" (heuristic baseline 1.00).`,
  });

  const byHop = {};
  for (const lk of data.links || []) {
    const hp = lk.hop_path || [data.seed, lk.indicator];
    const hopNum = Math.max(1, hp.length - 1);
    if (!byHop[hopNum]) byHop[hopNum] = [];
    byHop[hopNum].push(lk);
  }
  for (const hopNum of Object.keys(byHop).map(Number).sort((a, b) => a - b)) {
    const items = byHop[hopNum];
    const nodes = [];
    const edges = [];
    for (const it of items) {
      nodes.push(it.indicator);
      const hp = it.hop_path || [];
      if (hp.length >= 2) edges.push([hp[hp.length - 2], hp[hp.length - 1]]);
    }
    const sample = items[0];
    steps.push({
      nodes,
      edges,
      caption: `Hop ${hopNum}: Accepted ${items.length} indicator(s) >= 0.55 (e.g. ${sample.indicator} @ ${sample.confidence.toFixed(2)}, ${sample.band}).`,
    });
  }

  if (data.weak_leads && data.weak_leads.length) {
    const w0 = data.weak_leads[0];
    steps.push({
      nodes: data.weak_leads.map((w) => w.indicator),
      edges: [],
      caption: `Rejected for expansion: held ${data.weak_leads.length} Weak lead(s) (0.35–0.54, e.g. ${w0.indicator} @ ${w0.confidence.toFixed(2)}).`,
    });
  }

  if (data.hub_infra_not_expanded && data.hub_infra_not_expanded.length) {
    const h0 = data.hub_infra_not_expanded[0];
    steps.push({
      nodes: data.hub_infra_not_expanded.map((h) => `hub::${h.type}::${h.id}`),
      edges: [],
      caption: `Skipped hub infra: ${h0.id} (degree=${h0.degree}, score=${h0.score.toFixed(3)} < 0.55).`,
    });
  }
  appState.replaySteps = steps;
}

// SVG element builder for hand-drawn charts (labels, values, tooltips)
function svgEl(tag, attrs, children) {
  const node = document.createElementNS(SVG_NS, tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v !== undefined && v !== null) node.setAttribute(k, String(v));
    }
  }
  if (children !== undefined && children !== null) {
    const arr = Array.isArray(children) ? children : [children];
    for (const ch of arr) {
      if (ch === undefined || ch === null) continue;
      if (typeof ch === "string" || typeof ch === "number") {
        node.appendChild(document.createTextNode(String(ch)));
      } else {
        node.appendChild(ch);
      }
    }
  }
  return node;
}

function buildWavesTimelineSvg(waves, accentColor) {
  if (!waves || !waves.length) return el("p", { className: "muted", textContent: "Single-wave or undated cluster." });
  const parseD = (iso) => new Date(iso + "T00:00:00Z").getTime();
  const minT = Math.min(...waves.map((w) => parseD(w.first_seen)));
  const maxT = Math.max(...waves.map((w) => parseD(w.last_seen)));
  const span = Math.max(1, maxT - minT);

  const W = 440, rowH = 26, padL = 64, padR = 54, padT = 18;
  const H = padT + waves.length * rowH + 22;
  const plotW = W - padL - padR;

  const svg = svgEl("svg", { className: "svg-chart", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Domain rotation waves timeline" });
  svg.appendChild(svgEl("line", { x1: padL, y1: padT - 4, x2: W - padR, y2: padT - 4, stroke: "#334155", "stroke-width": 1 }));

  waves.forEach((w, idx) => {
    const y = padT + idx * rowH;
    const x1 = padL + ((parseD(w.first_seen) - minT) / span) * plotW;
    const x2 = padL + ((parseD(w.last_seen) - minT) / span) * plotW;
    const barW = Math.max(10, x2 - x1);

    svg.appendChild(svgEl("text", { x: 4, y: y + 13, fill: "#94a3b8", "font-size": 10 }, `Wave ${w.wave}`));
    const rect = svgEl("rect", {
      x: x1.toFixed(1), y: y + 3, width: barW.toFixed(1), height: 14, rx: 4, fill: accentColor, opacity: 0.88,
    }, [svgEl("title", {}, `Wave ${w.wave}: ${w.first_seen} to ${w.last_seen} (${w.count} indicators)`)]);
    svg.appendChild(rect);
    svg.appendChild(svgEl("text", { x: (x1 + barW + 5).toFixed(1), y: y + 13, fill: "#f1f5f9", "font-size": 10 }, `${w.count}`));
  });

  const minLabel = waves[0].first_seen;
  const maxLabel = waves[waves.length - 1].last_seen;
  const axisY = padT + waves.length * rowH + 12;
  svg.appendChild(svgEl("text", { x: padL, y: axisY, fill: "#94a3b8", "font-size": 9 }, minLabel));
  svg.appendChild(svgEl("text", { x: W - padR, y: axisY, fill: "#94a3b8", "font-size": 9, "text-anchor": "end" }, maxLabel));
  return svg;
}

function renderCampaignsPanel(campaigns, unattributedCount) {
  const container = document.getElementById("panel-campaigns");
  clearNode(container);

  container.appendChild(el("div", { className: "panel-card" }, [
    el("h2", { textContent: "Unmasked Campaigns" }),
    el("p", { className: "muted", textContent: `${campaigns.length} campaign cluster(s) detected on >= 0.55 links; ${unattributedCount} tiny/benign indicators labelled Unattributed.` }),
  ]));

  const grid = el("div", { className: "card-grid" });
  for (const c of campaigns) {
    const color = CAMP_COLORS[c.campaign_id] || "#38bdf8";
    const seedPick = (c.members?.domain && c.members.domain[0]) || c.all_members[0];
    const card = el("div", { className: "card", style: `border-top: 3px solid ${color};` }, [
      el("div", { style: "display:flex;justify-content:space-between;align-items:center;gap:8px;" }, [
        el("h4", { textContent: `${c.campaign_id}: ${c.name}` }),
        el("span", { className: "badge badge-probable", textContent: `Cohesion ${c.cohesion_score}` }),
      ]),
      el("p", { className: "muted", textContent: `Lure: ${c.lure_type} · ${c.first_seen} → ${c.last_seen}` }),
      el("p", { style: "font-size:0.79rem;margin:6px 0;", textContent: `Domains: ${c.indicator_counts.domain} · UPIs: ${c.indicator_counts.upi} · Phones: ${c.indicator_counts.phone} · Channels: ${c.indicator_counts.channel}` }),
      el("div", { style: "margin:6px 0;" }, [
        el("strong", { className: "muted", textContent: "Rotation Waves Timeline:" }),
        buildWavesTimelineSvg(c.rotation_waves || [], color),
      ]),
      el("div", { style: "display:flex;gap:6px;flex-wrap:wrap;margin-top:8px;" }, [
        el("button", { className: "btn btn-primary", textContent: "Investigate Graph", onclick: () => runPivotQuery(seedPick) }),
        el("button", { className: "btn btn-accent", textContent: "Disrupt", onclick: () => { document.getElementById("disrupt-select").value = c.campaign_id; loadDisruption(c.campaign_id); switchTab("disrupt"); } }),
        el("button", { className: "btn btn-ghost", textContent: "PDF", onclick: () => window.open(`/api/casefile/${encodeURIComponent(c.campaign_id)}.pdf`) }),
        el("button", { className: "btn btn-ghost", textContent: "JSON", onclick: () => window.open(`/api/casefile/${encodeURIComponent(c.campaign_id)}.json`) }),
      ]),
    ]);
    grid.appendChild(card);
  }
  container.appendChild(grid);
}

function buildDisruptBarChartSvg(actions, totalCount) {
  const W = 280, rowH = 34, padL = 6, padR = 38, padT = 8;
  const H = padT + actions.length * rowH + 8;
  const barMax = W - padL - padR;
  const denom = Math.max(1, totalCount);

  const svg = svgEl("svg", { className: "svg-chart", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Ranked disruption targets bar chart" });
  actions.forEach((a, i) => {
    const y = padT + i * rowH;
    const cumW = Math.max(4, (a.cumulative_affected_count / denom) * barMax);
    const indW = Math.max(4, (a.total_affected_by_target / denom) * barMax);

    svg.appendChild(svgEl("text", { x: padL, y: y + 10, fill: "#f1f5f9", "font-size": 9.5, "font-weight": 600 }, `#${a.rank} ${shortLabel(a.target)}`));
    svg.appendChild(svgEl("rect", { x: padL, y: y + 14, width: barMax, height: 11, rx: 3, fill: "#0b1120", stroke: "#2b384e" }));
    svg.appendChild(svgEl("rect", {
      x: padL, y: y + 14, width: cumW.toFixed(1), height: 11, rx: 3, fill: "#38bdf8", opacity: 0.35,
    }, [svgEl("title", {}, `Cumulative: ${a.cumulative_affected_count}/${totalCount} (${a.cumulative_pct}%)`)]));
    svg.appendChild(svgEl("rect", {
      x: padL, y: y + 14, width: indW.toFixed(1), height: 11, rx: 3, fill: "#009E73",
    }, [svgEl("title", {}, `${a.target} (${a.type}): directly affects ${a.total_affected_by_target}/${totalCount}`)]));
    svg.appendChild(svgEl("text", { x: padL + barMax + 4, y: y + 23, fill: "#38bdf8", "font-size": 9.5, "font-weight": 700 }, `${a.cumulative_pct}%`));
  });
  return svg;
}

function applyDisruptDimming() {
  const cy = appState.cy;
  const d = appState.lastDisruption;
  if (!cy || !d) return;
  if (!appState.disruptDimActive) {
    cy.elements().removeClass("dimmed replay-hi path-hi");
    return;
  }
  const affected = new Set(d.affected_indicators || []);
  const targets = new Set((d.actions || []).map((a) => a.target));
  cy.batch(() => {
    cy.elements().removeClass("replay-hi path-hi").addClass("dimmed");
    cy.nodes().forEach((n) => {
      if (targets.has(n.id())) {
        n.removeClass("dimmed").addClass("replay-hi");
      } else if (affected.has(n.id())) {
        n.removeClass("dimmed").addClass("path-hi");
      }
    });
    cy.edges().forEach((e) => {
      if (affected.has(e.source().id()) && affected.has(e.target().id())) {
        e.removeClass("dimmed").addClass("path-hi");
      }
    });
  });
}

async function loadDisruption(campId) {
  if (!campId) return;
  const body = document.getElementById("disrupt-body");
  clearNode(body);
  body.appendChild(el("div", { className: "empty-box", textContent: `Simulating disruption for ${campId}...` }));

  const resp = await fetch(`/api/disrupt/${encodeURIComponent(campId)}`);
  const d = await resp.json();
  appState.lastDisruption = d;
  clearNode(body);

  // Ensure the corresponding campaign is loaded into the center graph if different
  if (d.seed_hint && appState.lastPivot?.seed_campaign !== campId) {
    const pResp = await fetch(`/api/pivot?q=${encodeURIComponent(d.seed_hint)}`);
    const pData = await pResp.json();
    appState.lastPivot = pData;
    updateSummaryStrip(pData);
    renderPivotGraph(pData);
  }

  const dimChk = el("input", { type: "checkbox" });
  dimChk.checked = appState.disruptDimActive;
  dimChk.addEventListener("change", () => {
    appState.disruptDimActive = dimChk.checked;
    applyDisruptDimming();
  });

  body.appendChild(el("div", { className: "card" }, [
    el("h4", { textContent: d.headline }),
    el("p", { className: "muted", textContent: d.simulation_disclaimer }),
    el("label", { className: "chk", style: "margin-top:8px;" }, [dimChk, "Dim unaffected nodes in graph"]),
  ]));

  if (d.actions && d.actions.length) {
    body.appendChild(el("div", { className: "card" }, [
      el("h4", { textContent: "Target Impact (Direct vs Cumulative %)" }),
      buildDisruptBarChartSvg(d.actions, d.total_count),
    ]));
  }

  for (const a of d.actions || []) {
    body.appendChild(el("div", { className: "card" }, [
      el("h4", { textContent: `#${a.rank} [${a.type}] ${a.target}` }),
      el("p", { className: "muted", textContent: `${a.agency} · Urgency: ${a.urgency}` }),
      el("p", { style: "font-size:0.78rem;margin:4px 0;", textContent: `${a.rationale} (Cumulative: ${a.cumulative_affected_count}/${d.total_count} = ${a.cumulative_pct}%)` }),
      el("p", { className: "mono muted", textContent: `Evidence: ${(a.evidence_ids || []).slice(0, 6).join(", ")}` }),
    ]));
  }

  if (d.excluded_shared_infra && d.excluded_shared_infra.length) {
    const exCard = el("div", { className: "card" }, [
      el("h4", { textContent: "Excluded Shared Infrastructure" }),
    ]);
    for (const ex of d.excluded_shared_infra.slice(0, 6)) {
      exCard.appendChild(el("p", { className: "muted", textContent: `${ex.target} (${ex.type}): ${ex.reason}` }));
    }
    body.appendChild(exCard);
  }

  applyDisruptDimming();
}

function buildScoresBaselineSvg(s) {
  const m = s.main;
  const rows = [
    { name: "ScamGraph (Campaign)", p: m.campaign_precision, r: m.campaign_recall, f1: m.campaign_f1 },
    { name: "ScamGraph (Overall)", p: m.overall_precision, r: m.overall_recall, f1: m.overall_f1 },
    { name: "No Rarity/Caps (Camp)", p: s.baselines.no_rarity_or_caps.campaign_precision, r: s.baselines.no_rarity_or_caps.campaign_recall, f1: s.baselines.no_rarity_or_caps.campaign_f1 },
    { name: "Any Shared Attr (Camp)", p: s.baselines.any_shared_attribute.campaign_precision, r: s.baselines.any_shared_attribute.campaign_recall, f1: s.baselines.any_shared_attribute.campaign_f1 },
  ];
  const W = 540, rowH = 38, padL = 152, padR = 40, padT = 22;
  const H = padT + rows.length * rowH + 14;
  const barMax = W - padL - padR;

  const svg = svgEl("svg", { className: "svg-chart", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Precision Recall F1 comparison chart" });
  const legendItems = [
    ["Precision", "#38bdf8", 0],
    ["Recall", "#009E73", 80],
    ["F1", "#E69F00", 150],
  ];
  for (const [lbl, clr, dx] of legendItems) {
    svg.appendChild(svgEl("rect", { x: padL + dx, y: 4, width: 9, height: 9, rx: 2, fill: clr }));
    svg.appendChild(svgEl("text", { x: padL + dx + 13, y: 12, fill: "#94a3b8", "font-size": 10 }, lbl));
  }

  rows.forEach((row, idx) => {
    const y = padT + idx * rowH;
    svg.appendChild(svgEl("text", { x: 4, y: y + 18, fill: "#f1f5f9", "font-size": 10.5 }, row.name));
    [
      { val: row.p, clr: "#38bdf8", dy: 4, name: "Precision" },
      { val: row.r, clr: "#009E73", dy: 13, name: "Recall" },
      { val: row.f1, clr: "#E69F00", dy: 22, name: "F1" },
    ].forEach((mItem) => {
      const w = Math.max(2, mItem.val * barMax);
      svg.appendChild(svgEl("rect", {
        x: padL, y: y + mItem.dy, width: w.toFixed(1), height: 7, rx: 2, fill: mItem.clr,
      }, [svgEl("title", {}, `${row.name} ${mItem.name}: ${mItem.val.toFixed(4)}`)]));
      svg.appendChild(svgEl("text", { x: (padL + w + 4).toFixed(1), y: y + mItem.dy + 7, fill: "#94a3b8", "font-size": 8.5 }, mItem.val.toFixed(3)));
    });
  });
  return svg;
}

function buildAblationSvg(ablation, fullF1) {
  const entries = [
    { name: "Full System", f1: fullF1, clr: "#009E73" },
    ...Object.entries(ablation).map(([k, v]) => ({ name: k, f1: v.campaign_f1, clr: v.campaign_f1 < fullF1 - 0.02 ? "#D55E00" : "#38bdf8" })),
  ];
  const W = 500, rowH = 24, padL = 148, padR = 54, padT = 10;
  const H = padT + entries.length * rowH + 8;
  const barMax = W - padL - padR;

  const svg = svgEl("svg", { className: "svg-chart", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Family ablation F1 chart" });
  entries.forEach((e, i) => {
    const y = padT + i * rowH;
    const w = Math.max(3, e.f1 * barMax);
    svg.appendChild(svgEl("text", { x: 4, y: y + 14, fill: "#f1f5f9", "font-size": 10 }, e.name));
    svg.appendChild(svgEl("rect", {
      x: padL, y: y + 4, width: w.toFixed(1), height: 12, rx: 3, fill: e.clr,
    }, [svgEl("title", {}, `${e.name}: Campaign F1 = ${e.f1.toFixed(4)}`)]));
    svg.appendChild(svgEl("text", { x: (padL + w + 6).toFixed(1), y: y + 14, fill: "#f1f5f9", "font-size": 9.5 }, e.f1.toFixed(4)));
  });
  return svg;
}

function buildHeldOutSvg(heldOut) {
  const seeds = heldOut.per_seed || [];
  const W = 540, rowH = 24, padL = 74, padR = 96, padT = 8;
  const H = padT + seeds.length * rowH + 8;
  const barMax = W - padL - padR;
  const svg = svgEl("svg", { className: "svg-chart", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Held-out seeds Campaign F1" });
  seeds.forEach((s, i) => {
    const y = padT + i * rowH;
    const w = Math.max(3, s.campaign_f1 * barMax);
    svg.appendChild(svgEl("text", { x: 4, y: y + 14, fill: "#f1f5f9", "font-size": 10 }, `Seed ${s.seed}`));
    svg.appendChild(svgEl("rect", {
      x: padL, y: y + 4, width: w.toFixed(1), height: 12, rx: 3, fill: "#38bdf8",
    }, [svgEl("title", {}, `Seed ${s.seed}: Campaign F1=${s.campaign_f1}, Overall F1=${s.overall_f1}, Errors=${s.error_count}`)]));
    svg.appendChild(svgEl("text", { x: (padL + w + 6).toFixed(1), y: y + 14, fill: "#f1f5f9", "font-size": 9.5 }, `${s.campaign_f1.toFixed(4)} (${s.error_count} err)`));
  });
  return svg;
}

async function loadScoresPanel(includeHeldOut = false) {
  const container = document.getElementById("panel-scores");
  clearNode(container);
  container.appendChild(el("div", { className: "empty-box", textContent: `Evaluating B-cubed metrics${includeHeldOut ? " + 5 held-out seeds" : ""}...` }));

  const resp = await fetch(`/api/scores?held_out=${includeHeldOut}`);
  const s = await resp.json();
  clearNode(container);

  const m = s.main;
  const hdrCard = el("div", { className: "panel-card" }, [
    el("div", { style: "display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;" }, [
      el("h2", { textContent: "B-Cubed Evaluation & Ablation" }),
      el("button", { className: "btn btn-primary", textContent: includeHeldOut ? "Re-run 5 Held-Out Seeds" : "Run 5 Held-Out Seeds Check", onclick: () => loadScoresPanel(true) }),
    ]),
    el("p", { className: "muted", textContent: `Overall: P=${m.overall_precision}, R=${m.overall_recall}, F1=${m.overall_f1} · Campaign-Only: P=${m.campaign_precision}, R=${m.campaign_recall}, F1=${m.campaign_f1} · Clusters=${m.clusters_found} · Errors=${m.error_count}` }),
  ]);
  container.appendChild(hdrCard);

  const chartGrid = el("div", { className: "card-grid" }, [
    el("div", { className: "card" }, [
      el("h4", { textContent: "Precision / Recall / F1 vs Baselines" }),
      buildScoresBaselineSvg(s),
    ]),
    el("div", { className: "card" }, [
      el("h4", { textContent: "Single-Family Ablation (Campaign F1)" }),
      buildAblationSvg(s.ablation, m.campaign_f1),
    ]),
  ]);
  container.appendChild(chartGrid);

  if (s.held_out && s.held_out.per_seed) {
    const h = s.held_out;
    const heldCard = el("div", { className: "card" }, [
      el("h4", { textContent: `Held-Out 5 Seeds (Frozen Weights): Mean Campaign F1 = ${h.mean_campaign_f1} (Worst = ${h.worst_campaign_f1})` }),
      el("p", { className: "muted", textContent: `Mean Overall F1 = ${h.mean_overall_f1} (Worst = ${h.worst_overall_f1})` }),
      buildHeldOutSvg(h),
    ]);
    if (s.errors && s.errors.length) {
      const errCard = el("div", { className: "card" }, [
        el("h4", { textContent: `Sample Mis-Grouped Indicators (${s.errors.length} shown)` }),
      ]);
      const tbl = el("table", { className: "mini" }, [
        el("thead", {}, [el("tr", {}, [
          el("th", { textContent: "Indicator" }),
          el("th", { textContent: "Gold" }),
          el("th", { textContent: "Pred" }),
          el("th", { textContent: "P / R" }),
          el("th", { textContent: "Why" }),
        ])]),
      ]);
      const tb = el("tbody");
      for (const er of s.errors.slice(0, 10)) {
        tb.appendChild(el("tr", {}, [
          el("td", { className: "mono", textContent: er.indicator }),
          el("td", { textContent: er.gold_label }),
          el("td", { textContent: er.pred_label }),
          el("td", { textContent: `${er.precision_i} / ${er.recall_i}` }),
          el("td", { textContent: er.why }),
        ]));
      }
      tbl.appendChild(tb);
      errCard.appendChild(tbl);
      container.appendChild(el("div", { className: "card-grid" }, [heldCard, errCard]));
    } else {
      container.appendChild(heldCard);
    }
  } else if (s.errors && s.errors.length) {
    const errCard = el("div", { className: "card" }, [
      el("h4", { textContent: `Sample Mis-Grouped Indicators (${s.errors.length} shown)` }),
    ]);
    const tbl = el("table", { className: "mini" }, [
      el("thead", {}, [el("tr", {}, [
        el("th", { textContent: "Indicator" }),
        el("th", { textContent: "Gold" }),
        el("th", { textContent: "Pred" }),
        el("th", { textContent: "P / R" }),
        el("th", { textContent: "Why" }),
      ])]),
    ]);
    const tb = el("tbody");
    for (const er of s.errors.slice(0, 10)) {
      tb.appendChild(el("tr", {}, [
        el("td", { className: "mono", textContent: er.indicator }),
        el("td", { textContent: er.gold_label }),
        el("td", { textContent: er.pred_label }),
        el("td", { textContent: `${er.precision_i} / ${er.recall_i}` }),
        el("td", { textContent: er.why }),
      ]));
    }
    tbl.appendChild(tb);
    errCard.appendChild(tbl);
    container.appendChild(errCard);
  }
}

async function runKundli() {
  const q = document.getElementById("kundli-input").value.trim();
  const out = document.getElementById("kundli-results");
  clearNode(out);
  if (!q) {
    out.appendChild(el("div", { className: "empty-box", textContent: "Enter a synthetic business name or paste a message." }));
    return;
  }
  out.appendChild(el("div", { className: "empty-box", textContent: "Checking synthetic records and running Part A pivots..." }));
  const resp = await fetch("/api/kundli", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ q }),
  });
  const d = await resp.json();
  clearNode(out);

  const badgeCls = d.verdict === "Consistent with records"
    ? "badge badge-strong"
    : (d.verdict === "Likely impersonation" ? "badge badge-weak" : "badge badge-unlinked");

  out.appendChild(el("div", { className: "card" }, [
    el("div", { style: "display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;" }, [
      el("span", { className: badgeCls, textContent: d.verdict }),
      el("strong", { textContent: `Trust Score: ${d.trust_score} / 100` }),
    ]),
    el("div", { className: "conf-bar-track" }, [
      el("div", { className: "conf-bar-fill", style: `width:${d.trust_score}%` }),
    ]),
    el("p", { className: "muted", textContent: d.synthetic_notice }),
  ]));

  if (d.ignored_instructions && d.ignored_instructions.length) {
    out.appendChild(el("div", {
      className: "error-box",
      textContent: `Prompt Injection Ignored (Data Only): ${d.ignored_instructions.join("; ")}`,
    }));
  }

  if (d.part_a_pivots && d.part_a_pivots.length) {
    const pCard = el("div", { className: "card" }, [el("h4", { textContent: "Part A Campaign Pivot Links" })]);
    for (const p of d.part_a_pivots) {
      const row = el("div", { style: "display:flex;align-items:center;justify-content:space-between;gap:8px;margin:4px 0;flex-wrap:wrap;" }, [
        el("span", { className: "mono", textContent: `${p.indicator} (${p.type}) — ${p.campaign_id ? `${p.campaign_id} (${p.linked_count} linked)` : (p.in_part_a_graph ? "In graph" : "Not in world")}` }),
      ]);
      if (p.in_part_a_graph) {
        row.appendChild(el("button", { className: "chip small", textContent: "Open in Investigate", onclick: () => runPivotQuery(p.indicator) }));
      }
      pCard.appendChild(row);
    }
    out.appendChild(pCard);
  }

  if (d.disambiguation_required) {
    const dCard = el("div", { className: "card" }, [
      el("h4", { textContent: `Same-Name Disambiguation (${d.matched_businesses.length} firms)` }),
      el("p", { className: "muted", textContent: "Multiple entities share this name; both are listed without guessing." }),
    ]);
    const grid = el("div", { className: "card-grid" });
    for (const mb of d.matched_businesses) {
      grid.appendChild(el("div", { className: "card" }, [
        el("h4", { textContent: `${mb.name} (${mb.business_id})` }),
        el("p", { textContent: `Registry: ${mb.sections.registry.status} (${mb.sections.registry.record_id})` }),
        el("p", { textContent: `GST: ${mb.sections.gst.status} (${mb.sections.gst.record_id})` }),
        el("p", { textContent: `Regulator: ${mb.sections.regulator.status} (${mb.sections.regulator.record_id})` }),
        el("p", { className: "mono", textContent: `Domain: ${mb.sections.footprint.official_domain.value}` }),
      ]));
    }
    dCard.appendChild(grid);
    out.appendChild(dCard);
  } else if (d.sections) {
    const s = d.sections;
    out.appendChild(el("div", { className: "card" }, [
      el("h4", { textContent: "4-Section Verification Record" }),
      el("p", { textContent: `Registry: ${s.registry.status} — ${s.registry.record_id} (${s.registry.entity_status})` }),
      el("p", { textContent: `GST: ${s.gst.status} — ${s.gst.record_id} (${s.gst.gst_status})` }),
      el("p", { textContent: `Regulator: ${s.regulator.status} — ${s.regulator.record_id} (${s.regulator.registration_status})` }),
      el("p", { className: "mono", textContent: `Footprint Domain: ${s.footprint.official_domain.status} (${s.footprint.official_domain.value})` }),
      el("p", { className: "mono", textContent: `Footprint Phone: ${s.footprint.official_phone.status} (${s.footprint.official_phone.value})` }),
      el("p", { className: "mono", textContent: `Footprint UPI: ${s.footprint.official_upi.status} (${s.footprint.official_upi.value})` }),
      el("p", { className: "muted", textContent: `Not checked: ${(s.not_checked || []).join("; ")}` }),
    ]));
  }

  const twoCol = el("div", { className: "card-grid" });
  if (d.claim_checks && d.claim_checks.length) {
    const cCard = el("div", { className: "card" }, [el("h4", { textContent: "Claim-by-Claim Checks" })]);
    const tbl = el("table", { className: "mini" }, [
      el("thead", {}, [el("tr", {}, [el("th", { textContent: "Claim" }), el("th", { textContent: "Status" }), el("th", { textContent: "Detail" })])]),
    ]);
    const tb = el("tbody");
    for (const c of d.claim_checks) {
      tb.appendChild(el("tr", {}, [el("td", { textContent: c.claim }), el("td", { textContent: c.status }), el("td", { textContent: c.detail })]));
    }
    tbl.appendChild(tb);
    cCard.appendChild(tbl);
    twoCol.appendChild(cCard);
  }

  const sCard = el("div", { className: "card" }, [el("h4", { textContent: "Trust Score Arithmetic (0–100)" })]);
  const sTbl = el("table", { className: "mini" }, [
    el("thead", {}, [el("tr", {}, [el("th", { textContent: "Delta" }), el("th", { textContent: "Reason" }), el("th", { textContent: "Evidence" })])]),
  ]);
  const sTb = el("tbody");
  for (const b of d.score_breakdown || []) {
    sTb.appendChild(el("tr", {}, [
      el("td", { textContent: b.delta >= 0 ? `+${b.delta}` : String(b.delta) }),
      el("td", { textContent: b.reason }),
      el("td", { className: "mono", textContent: b.evidence }),
    ]));
  }
  sTbl.appendChild(sTb);
  sCard.appendChild(sTbl);
  twoCol.appendChild(sCard);
  out.appendChild(twoCol);
}

function resetReplay() {
  if (appState.replayTimer) {
    clearInterval(appState.replayTimer);
    appState.replayTimer = null;
  }
  document.getElementById("btn-replay-play").textContent = "Play";
  appState.replayIndex = 0;
  if (appState.cy) {
    appState.cy.elements().removeClass("dimmed replay-hi path-hi label-on");
  }
  document.getElementById("replay-caption").textContent = appState.replaySteps.length
    ? `Ready (${appState.replaySteps.length} steps). Press Play or Step to trace hop by hop.`
    : "No replay steps for current seed.";
}

function stepReplay() {
  const cy = appState.cy;
  const steps = appState.replaySteps;
  if (!cy || !steps.length) return;
  if (appState.replayIndex >= steps.length) {
    resetReplay();
    return;
  }
  if (appState.replayIndex === 0) {
    cy.elements().removeClass("replay-hi path-hi label-on").addClass("dimmed");
  }
  const st = steps[appState.replayIndex];
  for (const nid of st.nodes) {
    const n = cy.getElementById(nid);
    if (n.length) n.removeClass("dimmed").addClass("replay-hi");
  }
  for (const [u, v] of st.edges) {
    const e = cy.edges(`[source="${u}"][target="${v}"], [source="${v}"][target="${u}"]`);
    if (e.length) e.removeClass("dimmed").addClass("replay-hi");
  }
  document.getElementById("replay-caption").textContent = `Step ${appState.replayIndex + 1}/${steps.length}: ${st.caption}`;
  appState.replayIndex += 1;
  if (appState.replayIndex >= steps.length && appState.replayTimer) {
    clearInterval(appState.replayTimer);
    appState.replayTimer = null;
    document.getElementById("btn-replay-play").textContent = "Play";
  }
}

function toggleReplayPlay() {
  if (appState.replayTimer) {
    clearInterval(appState.replayTimer);
    appState.replayTimer = null;
    document.getElementById("btn-replay-play").textContent = "Play";
    return;
  }
  if (appState.replayIndex >= appState.replaySteps.length) resetReplay();
  document.getElementById("btn-replay-play").textContent = "Pause";
  stepReplay();
  appState.replayTimer = setInterval(stepReplay, 950);
}

async function runWhyNot() {
  const a = document.getElementById("wn-a").value.trim();
  const b = document.getElementById("wn-b").value.trim();
  const out = document.getElementById("whynot-results");
  clearNode(out);
  if (!a || !b) {
    out.appendChild(el("div", { className: "empty-box", textContent: "Enter both Indicator A and Indicator B to compare." }));
    return;
  }
  out.appendChild(el("div", { className: "empty-box", textContent: "Comparing shared clues and discounts..." }));
  const resp = await fetch(`/api/why-not?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`);
  const d = await resp.json();
  clearNode(out);
  if (!d.found) {
    out.appendChild(el("div", { className: "error-box", textContent: d.error || "Unknown indicator(s)." }));
    return;
  }

  const summaryCard = el("div", { className: "card" }, [
    el("div", { style: "display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;" }, [
      el("h4", { className: "mono", textContent: `${d.a} vs ${d.b}` }),
      el("div", { style: "display:flex;align-items:center;gap:8px;" }, [
        bandBadgeEl(d.direct_band),
        el("strong", { textContent: `Score: ${d.direct_score.toFixed(4)} (threshold ${d.link_threshold.toFixed(2)})` }),
      ]),
    ]),
    el("div", { className: "conf-bar-track" }, [
      el("div", { className: "conf-bar-fill", style: `width:${Math.min(100, Math.round(d.direct_score * 100))}%` }),
    ]),
    el("p", { textContent: d.summary }),
  ]);
  if (d.cap_applied) {
    summaryCard.appendChild(el("p", { className: "muted", textContent: `Cap applied: ${d.cap_applied}` }));
  }
  out.appendChild(summaryCard);

  if (!d.shared_clues || !d.shared_clues.length) {
    out.appendChild(el("div", { className: "empty-box", textContent: "Zero direct shared attributes or observations between these two indicators." }));
    return;
  }

  const grid = el("div", { className: "card-grid" });
  for (const c of d.shared_clues) {
    const card = el("div", { className: "card" }, [
      el("div", { style: "display:flex;justify-content:space-between;align-items:center;" }, [
        el("strong", { textContent: `${c.clue_type.toUpperCase()} (${c.family})` }),
        el("span", { className: "badge badge-weak", textContent: `${c.base_weight.toFixed(2)} -> ${c.final_weight.toFixed(3)}` }),
      ]),
      el("p", { className: "mono", style: "margin:6px 0;", textContent: c.clue_value }),
      el("p", { style: "margin:4px 0;font-size:0.79rem;", textContent: `How discounted: ${c.discount_reason}` }),
      el("p", { className: "muted", textContent: `Degree: ${c.degree} · Rarity x${c.rarity_multiplier} · Gap ${c.gap_days}d (x${c.time_multiplier}) · Evidence: ${(c.evidence_ids || []).join(", ")}` }),
    ]);
    grid.appendChild(card);
  }
  out.appendChild(grid);
}

document.addEventListener("DOMContentLoaded", async () => {
  initGraph();
  await refreshHealthAndCampaigns();
  await runPivotQuery("+91-00000-33001");

  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  const seedInp = document.getElementById("seed-input");
  seedInp.addEventListener("input", () => {
    document.getElementById("detected-type-pill").textContent = detectIndicatorType(seedInp.value);
  });

  document.getElementById("search-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const q = seedInp.value.trim();
    if (q) runPivotQuery(q);
  });

  document.querySelectorAll(".seed-presets .chip").forEach((btn) => {
    btn.addEventListener("click", () => runPivotQuery(btn.dataset.seed));
  });

  document.querySelectorAll(".flt-type, .flt-band, #toggle-weak, #toggle-group-domains, #toggle-hubs, #toggle-backbone").forEach((inp) => {
    inp.addEventListener("change", () => {
      if (appState.lastPivot && !appState.worldMode) renderPivotGraph(appState.lastPivot);
    });
  });

  document.getElementById("layout-select").addEventListener("change", () => {
    applyGraphLayout(appState.lastPivot?.seed);
  });

  document.getElementById("graph-search").addEventListener("input", (e) => {
    const q = e.target.value.trim().toLowerCase();
    const cy = appState.cy;
    if (!cy) return;
    cy.elements().removeClass("dimmed path-hi label-on");
    if (!q) return;
    const matches = cy.nodes().filter((n) => n.id().toLowerCase().includes(q));
    if (matches.length > 0) {
      cy.elements().addClass("dimmed");
      matches.removeClass("dimmed").addClass("path-hi label-on");
      cy.animate({ center: { eles: matches[0] } }, { duration: 200 });
    }
  });

  document.getElementById("btn-zoom-in").addEventListener("click", () => {
    if (appState.cy) appState.cy.zoom(appState.cy.zoom() * 1.25);
  });
  document.getElementById("btn-zoom-out").addEventListener("click", () => {
    if (appState.cy) appState.cy.zoom(appState.cy.zoom() * 0.8);
  });
  document.getElementById("btn-fit").addEventListener("click", () => {
    if (appState.cy) {
      appState.cy.elements().removeClass("dimmed path-hi label-on replay-hi");
      appState.cy.fit(undefined, 28);
    }
  });
  document.getElementById("btn-reset-graph").addEventListener("click", () => {
    appState.expandedGroups.clear();
    if (appState.lastPivot) renderPivotGraph(appState.lastPivot);
  });
  document.getElementById("btn-export-png").addEventListener("click", () => {
    if (!appState.cy) return;
    const url = appState.cy.png({ full: true, bg: "#0b1120", scale: 2 });
    const a = el("a", { href: url, download: `scamgraph-${appState.lastPivot?.seed || "graph"}.png` });
    document.body.appendChild(a);
    a.click();
    a.remove();
  });

  document.getElementById("btn-load-world").addEventListener("click", load600NodeWorld);
  document.getElementById("btn-replay-play").addEventListener("click", toggleReplayPlay);
  document.getElementById("btn-replay-step").addEventListener("click", stepReplay);
  document.getElementById("btn-replay-reset").addEventListener("click", resetReplay);

  document.getElementById("btn-whynot").addEventListener("click", runWhyNot);
  document.querySelectorAll("#panel-whynot .wn-presets .chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.getElementById("wn-a").value = btn.dataset.a;
      document.getElementById("wn-b").value = btn.dataset.b;
      runWhyNot();
    });
  });

  document.getElementById("disrupt-select").addEventListener("change", (e) => {
    loadDisruption(e.target.value);
  });

  document.getElementById("btn-kundli").addEventListener("click", runKundli);
  document.querySelectorAll(".kundli-preset").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.getElementById("kundli-input").value = btn.dataset.q;
      runKundli();
    });
  });

  document.getElementById("btn-download-pdf").addEventListener("click", () => {
    if (appState.currentTarget) window.open(`/api/casefile/${encodeURIComponent(appState.currentTarget)}.pdf`);
  });
  document.getElementById("btn-download-json").addEventListener("click", () => {
    if (appState.currentTarget) window.open(`/api/casefile/${encodeURIComponent(appState.currentTarget)}.json`);
  });

  document.getElementById("upload-input").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    const resp = await fetch("/api/upload", { method: "POST", body: fd });
    const res = await resp.json();
    const body = document.getElementById("evidence-body");
    clearNode(body);
    if (!resp.ok) {
      body.appendChild(el("div", { className: "error-box", textContent: `Upload rejected: ${res.detail}` }));
    } else {
      await refreshHealthAndCampaigns();
      body.appendChild(el("div", { className: "card" }, [
        el("h4", { textContent: "Live Upload Accepted" }),
        el("p", { textContent: `Added ${res.added_observations} observations, ${res.new_indicators_count} new indicators.` }),
      ]));
    }
    e.target.value = "";
  });
});

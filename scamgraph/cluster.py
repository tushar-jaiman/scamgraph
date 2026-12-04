"""Campaign unmasking via connected components and seeded Louvain bridge splitting."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date
from typing import Any

import networkx as nx

from scamgraph.graph import ScamGraphIndex
from scamgraph.score import SCORING_CONFIG, window_gap_days

LOUVAIN_SEED = 42


def _infer_lure_and_name(
    members: list[str], index: ScamGraphIndex, camp_num: int
) -> tuple[str, str]:
    text = " ".join(members)
    for m in members:
        for s in index.node_snippets.get(m, []):
            text += " " + s["text"]
    low = text.lower()
    if "challan" in low or "traffic" in low:
        return "Fake e-Challan / Traffic Fine", f"Suspected e-Challan Cluster #{camp_num}"
    if "kyc" in low or "novabank" in low or "bank" in low:
        return "KYC Update Impersonation", f"Suspected KYC Update Cluster #{camp_num}"
    if "parcel" in low or "courier" in low or "customs" in low:
        return "Courier / Customs Fee Scam", f"Suspected Courier Scam Cluster #{camp_num}"
    if "task" in low or "loan" in low:
        return "Task Job / Loan App", f"Suspected Task & Loan Cluster #{camp_num}"
    return "Unclassified Infrastructure Cluster", f"Suspected Campaign Cluster #{camp_num}"


def _build_threshold_graph(
    index: ScamGraphIndex, threshold: float, *, split_temporal_bridges: bool = True
) -> nx.Graph:
    g = nx.Graph()
    for node, data in index.graph.nodes(data=True):
        g.add_node(node, **data)

    # Identify recycled primary nodes whose incident >= threshold edges span > 90d gaps
    suppressed_edges: set[tuple[str, str]] = set()
    if split_temporal_bridges:
        gap_thresh = SCORING_CONFIG["time_decay"]["gap_days_threshold"]
        for node in index.graph.nodes():
            direct_neighbors = []
            for nbr in index.graph.neighbors(node):
                key = (node, nbr) if node <= nbr else (nbr, node)
                if key in index.direct_links and index.graph[node][nbr]["weight"] >= threshold:
                    recs = index.direct_links[key]
                    win = (
                        min(r["window"][0] for r in recs),
                        max(r["window"][1] for r in recs),
                    )
                    direct_neighbors.append((nbr, win))
            if len(direct_neighbors) < 2:
                continue
            # Check if there is a >90d gap among incident direct edges
            wins = sorted(direct_neighbors, key=lambda x: x[1][0])
            # Group into temporal eras separated by > 90d
            eras: list[list[tuple[str, tuple[date, date]]]] = [[wins[0]]]
            for nbr, win in wins[1:]:
                prev_end = max(w[1][1] for w in eras[-1])
                if (win[0] - prev_end).days > gap_thresh:
                    eras.append([(nbr, win)])
                else:
                    eras[-1].append((nbr, win))
            if len(eras) > 1:
                # Keep largest era (tie-break: earliest); suppress later/minority bridges
                primary_era = max(eras, key=lambda er: (len(er), -er[0][1][0].toordinal()))
                keep_nbrs = {nbr for nbr, _ in primary_era}
                for nbr, _ in direct_neighbors:
                    if nbr not in keep_nbrs:
                        e_key = (node, nbr) if node <= nbr else (nbr, node)
                        suppressed_edges.add(e_key)

    for u, v, data in index.graph.edges(data=True):
        if data["weight"] < threshold:
            continue
        e_key = (u, v) if u <= v else (v, u)
        if e_key in suppressed_edges:
            continue
        g.add_edge(u, v, **data)
    return g


def _split_weakly_bridged(
    comp_graph: nx.Graph,
    *,
    weak_bridge_max_weight: float = 0.75,
) -> list[set[str]]:
    """Split a component via seeded Louvain only if bridge is weak and single-family."""
    if comp_graph.number_of_nodes() < 6:
        return [set(comp_graph.nodes())]

    communities = list(
        nx.community.louvain_communities(comp_graph, weight="weight", seed=LOUVAIN_SEED)
    )
    if len(communities) <= 1:
        return [set(comp_graph.nodes())]

    # Check whether ALL inter-community bridges are weak AND rest on a single family
    cross_edges = []
    for u, v, data in comp_graph.edges(data=True):
        cu = next(i for i, c in enumerate(communities) if u in c)
        cv = next(i for i, c in enumerate(communities) if v in c)
        if cu != cv:
            cross_edges.append((u, v, data))

    if not cross_edges:
        return [set(c) for c in communities]

    cross_families: set[str] = set()
    max_cross_w = 0.0
    for _, _, data in cross_edges:
        max_cross_w = max(max_cross_w, float(data.get("weight", 0.0)))
        for fam in data.get("family_scores", {}):
            cross_families.add(fam)

    if len(cross_families) == 1 and max_cross_w < weak_bridge_max_weight:
        return [set(c) for c in communities]

    return [set(comp_graph.nodes())]


def _detect_rotation_waves(
    members: list[str], index: ScamGraphIndex
) -> list[dict[str, Any]]:
    dated = []
    for m in members:
        if index.node_types.get(m) == "domain" and m in index.node_windows:
            s, e = index.node_windows[m]
            dated.append((s, e, m))
    if not dated:
        # Fall back to all member windows
        for m in members:
            if m in index.node_windows:
                s, e = index.node_windows[m]
                dated.append((s, e, m))
    if not dated:
        return []

    dated.sort(key=lambda x: x[0])
    waves: list[dict[str, Any]] = []
    cur_start, cur_end, cur_items = dated[0][0], dated[0][1], [dated[0][2]]
    for s, e, m in dated[1:]:
        # Start new wave if start date jumps >= 14 days from current wave start
        if (s - cur_start).days >= 14:
            waves.append(
                {
                    "wave": len(waves) + 1,
                    "first_seen": cur_start.isoformat(),
                    "last_seen": cur_end.isoformat(),
                    "count": len(cur_items),
                    "sample_indicators": cur_items[:5],
                }
            )
            cur_start, cur_end, cur_items = s, e, [m]
        else:
            cur_end = max(cur_end, e)
            cur_items.append(m)
    waves.append(
        {
            "wave": len(waves) + 1,
            "first_seen": cur_start.isoformat(),
            "last_seen": cur_end.isoformat(),
            "count": len(cur_items),
            "sample_indicators": cur_items[:5],
        }
    )
    return waves


def cluster_campaigns(
    index: ScamGraphIndex,
    *,
    min_campaign_size: int = 3,
    use_louvain_split: bool = True,
    split_temporal_bridges: bool = True,
) -> dict[str, Any]:
    """Unmask campaigns from links >= 0.55 and build structured campaign profiles."""
    threshold = SCORING_CONFIG["traversal"]["link_threshold"]
    cg = _build_threshold_graph(
        index, threshold, split_temporal_bridges=split_temporal_bridges
    )

    raw_clusters: list[set[str]] = []
    for comp in nx.connected_components(cg):
        sub = cg.subgraph(comp)
        if use_louvain_split:
            raw_clusters.extend(_split_weakly_bridged(sub))
        else:
            raw_clusters.append(set(comp))

    # Separate real campaigns from tiny/benign ("Unattributed") clusters
    campaign_sets = [c for c in raw_clusters if len(c) >= min_campaign_size]
    campaign_sets.sort(key=lambda c: (-len(c), sorted(c)[0]))

    unattributed_sets = [c for c in raw_clusters if len(c) < min_campaign_size]

    campaigns: list[dict[str, Any]] = []
    assignments: dict[str, str] = {}

    for idx_c, members_set in enumerate(campaign_sets, start=1):
        members = sorted(members_set)
        camp_id = f"CAMP-{idx_c:02d}"
        for m in members:
            assignments[m] = camp_id

        sub = cg.subgraph(members_set)
        weights = [float(d["weight"]) for _, _, d in sub.edges(data=True)]
        cohesion = round(sum(weights) / len(weights), 4) if weights else 1.0

        # Weakest link along a maximum spanning tree (critical bridge)
        weakest_link = None
        if sub.number_of_edges() > 0:
            mst = nx.maximum_spanning_tree(sub, weight="weight")
            mst_edges = sorted(
                mst.edges(data=True), key=lambda x: float(x[2]["weight"])
            )
            if mst_edges:
                wu, wv, wd = mst_edges[0]
                weakest_link = {
                    "u": wu,
                    "v": wv,
                    "confidence": round(float(wd["weight"]), 4),
                    "evidence_ids": wd.get("evidence_ids", []),
                }

        type_counts = Counter(index.node_types.get(m, "unknown") for m in members)
        # Reused fingerprints: non-infrastructure attributes shared by >=2 members, plus reused payment/contact nodes
        fp_counts: dict[str, int] = {}
        for m in members:
            for (a_type, a_val) in index.node_attrs.get(m, {}):
                if a_type in {"tracking_id", "tls_cert"}:
                    fp_counts[f"{a_type}:{a_val}"] = fp_counts.get(f"{a_type}:{a_val}", 0) + 1
            if index.node_types.get(m) in {"upi", "phone", "channel"}:
                deg = sum(1 for nbr in sub.neighbors(m))
                if deg >= 2:
                    fp_counts[f"{index.node_types[m]}:{m}"] = deg
        reused_fps = [
            {"fingerprint": k, "count": v}
            for k, v in sorted(fp_counts.items(), key=lambda kv: (-kv[1], kv[0]))
            if v >= 2
        ][:10]

        wins = [index.node_windows[m] for m in members if m in index.node_windows]
        first_seen = min(w[0] for w in wins).isoformat() if wins else ""
        last_seen = max(w[1] for w in wins).isoformat() if wins else ""

        ev_ids = sorted(
            {
                eid
                for _, _, d in sub.edges(data=True)
                for eid in d.get("evidence_ids", [])
            }
        )

        lure_type, name = _infer_lure_and_name(members, index, idx_c)
        grouped: dict[str, list[str]] = defaultdict(list)
        for m in members:
            grouped[index.node_types.get(m, "unknown")].append(m)

        campaigns.append(
            {
                "campaign_id": camp_id,
                "name": name,
                "lure_type": lure_type,
                "indicator_counts": {
                    "domain": type_counts.get("domain", 0),
                    "upi": type_counts.get("upi", 0),
                    "phone": type_counts.get("phone", 0),
                    "channel": type_counts.get("channel", 0),
                    "total": len(members),
                },
                "reused_fingerprints": reused_fps,
                "first_seen": first_seen,
                "last_seen": last_seen,
                "rotation_waves": _detect_rotation_waves(members, index),
                "cohesion_score": cohesion,
                "weakest_link": weakest_link,
                "evidence_ids": ev_ids,
                "members": dict(grouped),
                "all_members": members,
            }
        )

    unattributed_nodes = sorted(m for c in unattributed_sets for m in c)
    for m in unattributed_nodes:
        # Each unattributed item stays its own singleton label for B-cubed accuracy
        assignments[m] = f"Unattributed::{m}"

    return {
        "campaigns": campaigns,
        "unattributed_count": len(unattributed_nodes),
        "unattributed_sample": unattributed_nodes[:25],
        "assignments": assignments,
        "threshold_graph": cg,
    }

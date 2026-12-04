"""Best-first pivot engine and 'Why NOT linked?' diagnostic."""
from __future__ import annotations

import heapq
import time
from datetime import date
from typing import Any

from scamgraph.graph import ScamGraphIndex
from scamgraph.score import SCORING_CONFIG, get_band, score_clue, window_gap_days


def _edge_window(index: ScamGraphIndex, u: str, v: str) -> tuple[date, date] | None:
    key = (u, v) if u <= v else (v, u)
    direct = index.direct_links.get(key)
    if direct:
        s = min(r["window"][0] for r in direct)
        e = max(r["window"][1] for r in direct)
        return (s, e)
    return index.node_windows.get(v)


def _format_edge_reason(u: str, v: str, breakdown: dict[str, Any], time_halved: bool, gap: int) -> str:
    clues = breakdown.get("clues", [])
    best_clues = sorted(clues, key=lambda c: c.get("final_weight", 0.0), reverse=True)[:2]
    parts = []
    for c in best_clues:
        val = c.get("clue_value", c.get("attr_type"))
        parts.append(f"{c['attr_type']} ({val}, w={c['final_weight']:.2f})")
    desc = "; ".join(parts) if parts else "shared clues"
    if time_halved:
        desc += f" [halved x0.5 due to {gap}d time gap across pivot]"
    return f"{u} <-> {v} via {desc}"


def run_pivot(index: ScamGraphIndex, raw_seed: str) -> dict[str, Any]:
    """Run best-first pivot from any indicator (domain, upi, phone, channel, or attribute)."""
    t0 = time.perf_counter()
    seed, seed_type = index.resolve_seed(raw_seed)
    if seed is None or seed_type is None:
        return {
            "found": False,
            "query": raw_seed,
            "seed": None,
            "seed_type": None,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
            "score_disclaimer": "All scores are deterministic heuristic scores, not probabilities.",
            "links": [],
            "weak_leads": [],
            "edges": [],
            "snippets": [],
        }

    cfg = SCORING_CONFIG["traversal"]
    max_depth = cfg["max_depth"]
    hub_limit = cfg["hub_degree_limit"]
    link_min = cfg["link_threshold"]
    weak_min = cfg["weak_threshold"]
    gap_thresh = SCORING_CONFIG["time_decay"]["gap_days_threshold"]
    td_mult = SCORING_CONFIG["time_decay"]["multiplier"]

    pq: list[tuple[float, int, str, int, list[str], list[dict[str, Any]], list[str], tuple[date, date] | None]] = []
    tie = 0

    best_conf: dict[str, float] = {}
    accepted: dict[str, dict[str, Any]] = {}
    weak_leads: dict[str, dict[str, Any]] = {}
    traversed_edges: dict[tuple[str, str], dict[str, Any]] = {}

    if seed in index.graph:
        best_conf[seed] = 1.0
        heapq.heappush(pq, (-1.0, tie, seed, 0, [seed], [], [], None))
    else:
        attached = sorted(index.attr_nodes.get((seed_type, seed), set()))
        deg = len(attached)
        attr_score = score_clue(seed_type, deg, enabled_families=index.enabled_families)
        w = attr_score["final_weight"]
        if seed_type == "kit_hash":
            w = min(w, SCORING_CONFIG["caps"]["code_only"])
        elif seed_type in SCORING_CONFIG["rarity_thresholds"]["infrastructure_types"]:
            w = min(w, SCORING_CONFIG["caps"]["infrastructure_only"])
        band = get_band(w)
        for node in attached:
            rec = index.node_attrs[node][(seed_type, seed)]
            ev = list(rec["obs_ids"])
            hop_detail = {
                "from": seed,
                "to": node,
                "hop_confidence": round(w, 4),
                "path_confidence": round(w, 4),
                "family_scores": {attr_score["family"]: round(w, 4)} if attr_score["family"] else {},
                "reasons": attr_score["reasons"],
                "evidence_ids": ev,
            }
            entry = {
                "indicator": node,
                "type": index.node_types.get(node, "unknown"),
                "confidence": round(w, 4),
                "band": band,
                "band_note": "Heuristic score, not a probability",
                "reason": f"Connected via {seed_type} {seed} (degree={deg}, score={w:.2f})",
                "evidence_ids": ev,
                "hop_path": [seed, node],
                "arithmetic_breakdown": {
                    "hops": [hop_detail],
                    "path_product": round(w, 4),
                },
            }
            if w >= link_min:
                best_conf[node] = w
                accepted[node] = entry
                tie += 1
                heapq.heappush(pq, (-w, tie, node, 1, [seed, node], [hop_detail], ev, rec["window"]))
            elif w >= weak_min:
                weak_leads[node] = entry

    while pq:
        neg_conf, _, u, depth, path, hop_details, ev_ids, active_win = heapq.heappop(pq)
        cur_conf = -neg_conf
        if cur_conf < best_conf.get(u, 0.0) - 1e-9:
            continue
        if depth >= max_depth:
            continue

        if depth > 0:
            strong_deg = sum(
                1 for nbr in index.graph.neighbors(u)
                if index.graph[u][nbr]["weight"] >= link_min
            )
            if strong_deg > hub_limit:
                continue

        for v in index.graph.neighbors(u):
            if v in path:
                continue
            edata = index.graph[u][v]
            hop_w = float(edata["weight"])
            if hop_w < weak_min:
                continue

            out_win = _edge_window(index, u, v)
            time_halved = False
            gap = 0
            if active_win is not None and out_win is not None:
                key_uv = (u, v) if u <= v else (v, u)
                if key_uv in index.direct_links:
                    gap = window_gap_days(active_win, out_win)
                    if gap > gap_thresh:
                        hop_w *= td_mult
                        time_halved = True

            next_conf = round(cur_conf * hop_w, 4)
            if next_conf < weak_min:
                continue

            edge_ev = list(edata["evidence_ids"])
            merged_ev = list(dict.fromkeys(ev_ids + edge_ev))
            next_path = path + [v]
            hop_detail = {
                "from": u,
                "to": v,
                "base_hop_confidence": round(float(edata["weight"]), 4),
                "time_gap_days": gap,
                "time_halved": time_halved,
                "hop_confidence": round(hop_w, 4),
                "path_confidence": next_conf,
                "family_scores": edata["family_scores"],
                "cap_applied": edata["breakdown"].get("cap_applied"),
                "evidence_ids": edge_ev,
            }
            next_details = hop_details + [hop_detail]
            reason = _format_edge_reason(u, v, edata["breakdown"], time_halved, gap)

            e_key = (u, v) if u <= v else (v, u)
            if e_key not in traversed_edges or next_conf > traversed_edges[e_key]["confidence"]:
                traversed_edges[e_key] = {
                    "source": u,
                    "target": v,
                    "confidence": round(hop_w, 4),
                    "band": get_band(hop_w),
                    "reason": reason,
                    "evidence_ids": edge_ev[:10],
                    "breakdown": {
                        "family_scores": edata["breakdown"].get("family_scores", {}),
                        "cap_applied": edata["breakdown"].get("cap_applied"),
                    },
                }

            entry = {
                "indicator": v,
                "type": index.node_types.get(v, "unknown"),
                "confidence": next_conf,
                "band": get_band(next_conf),
                "band_note": "Heuristic score, not a probability",
                "reason": reason,
                "evidence_ids": merged_ev,
                "hop_path": next_path,
                "arithmetic_breakdown": {
                    "hops": next_details,
                    "path_product": next_conf,
                },
            }

            if next_conf >= link_min:
                if next_conf > best_conf.get(v, 0.0):
                    best_conf[v] = next_conf
                    accepted[v] = entry
                    weak_leads.pop(v, None)
                    tie += 1
                    next_win = out_win or active_win
                    heapq.heappush(
                        pq,
                        (-next_conf, tie, v, depth + 1, next_path, next_details, merged_ev, next_win),
                    )
            else:
                if v not in accepted and next_conf > weak_leads.get(v, {}).get("confidence", 0.0):
                    weak_leads[v] = entry

    links_sorted = sorted(accepted.values(), key=lambda x: (-x["confidence"], x["indicator"]))
    weak_sorted = sorted(weak_leads.values(), key=lambda x: (-x["confidence"], x["indicator"]))

    snippets: list[dict[str, str]] = []
    for node in [seed] + [x["indicator"] for x in links_sorted[:20]]:
        for snip in index.node_snippets.get(node, []):
            snippets.append({"indicator": node, **snip})

    return {
        "found": True,
        "query": raw_seed,
        "seed": seed,
        "seed_type": seed_type,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
        "score_disclaimer": "All scores are deterministic heuristic scores, not probabilities.",
        "links": links_sorted,
        "weak_leads": weak_sorted,
        "edges": list(traversed_edges.values()),
        "snippets": snippets,
    }


def why_not_linked(index: ScamGraphIndex, raw_a: str, raw_b: str) -> dict[str, Any]:
    """Explain what two indicators share, why each clue was discounted, and final score."""
    a, a_type = index.resolve_seed(raw_a)
    b, b_type = index.resolve_seed(raw_b)
    if a is None or b is None:
        missing = [x for x, resolved in ((raw_a, a), (raw_b, b)) if resolved is None]
        return {
            "found": False,
            "error": f"Unknown indicator(s): {', '.join(missing)}",
            "a": raw_a,
            "b": raw_b,
        }

    pair = index.score_pair(a, b)
    shared_details = []
    for c in pair["clues"]:
        shared_details.append(
            {
                "clue_type": c["attr_type"],
                "clue_value": c.get("clue_value", ""),
                "family": c["family"],
                "base_weight": c["base_weight"],
                "degree": c["degree"],
                "rarity_multiplier": c["rarity_multiplier"],
                "gap_days": c["gap_days"],
                "time_multiplier": c["time_multiplier"],
                "final_weight": c["final_weight"],
                "discount_reason": "; ".join(c["reasons"]),
                "evidence_ids": c.get("obs_ids", []),
            }
        )

    pivot_a = run_pivot(index, a)
    indirect_match = next((x for x in pivot_a["links"] + pivot_a["weak_leads"] if x["indicator"] == b), None)

    threshold = SCORING_CONFIG["traversal"]["link_threshold"]
    direct_score = pair["score"]
    if not shared_details and indirect_match is None:
        summary = (
            f"{a} and {b} share zero infrastructure, fingerprint, payment, or contact attributes."
        )
    elif direct_score < threshold and indirect_match is None:
        reasons_txt = ", ".join(
            f"{d['clue_type']} ({d['discount_reason']} -> {d['final_weight']:.3f})"
            for d in shared_details
        )
        cap_txt = f"; cap applied: {pair['cap_applied']}" if pair["cap_applied"] else ""
        summary = (
            f"Direct heuristic score is {direct_score:.3f} ({pair['band']}), below the {threshold:.2f} link threshold. "
            f"Shared clues discounted: {reasons_txt}{cap_txt}."
        )
    elif indirect_match is not None and indirect_match["band"] == "Weak lead":
        summary = (
            f"Indirect path via {' -> '.join(indirect_match['hop_path'])} scored {indirect_match['confidence']:.3f} "
            f"(Weak lead, below {threshold:.2f}), so it was not linked or expanded. "
            f"Last-hop note: {indirect_match['reason']}."
        )
    else:
        summary = (
            f"These two indicators ARE linked (direct={direct_score:.3f}, "
            f"indirect={indirect_match['confidence'] if indirect_match else direct_score:.3f})."
        )

    return {
        "found": True,
        "a": a,
        "a_type": a_type,
        "b": b,
        "b_type": b_type,
        "direct_score": direct_score,
        "direct_band": pair["band"],
        "link_threshold": threshold,
        "family_scores": pair["family_scores"],
        "cap_applied": pair["cap_applied"],
        "shared_clues": shared_details,
        "indirect_match": indirect_match,
        "evidence_ids": pair["evidence_ids"],
        "summary": summary,
        "score_disclaimer": "All scores are deterministic heuristic scores, not probabilities.",
    }

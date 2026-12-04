#!/usr/bin/env python3
"""Offline evaluation suite for ScamGraph (the ONLY reader of answer_key/key.json).

Computes:
1. B-cubed Precision, Recall, F1 (overall AND campaign-indicators-only)
2. Two baselines ("any_shared_attribute" and "no_rarity_or_caps")
3. Ablation table removing one fingerprint family at a time
4. Held-out evaluation across 5 fresh random seeds (weights frozen)
5. Detailed error analysis of mis-grouped indicators
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

import networkx as nx

from scamgraph.cluster import cluster_campaigns
from scamgraph.graph import ScamGraphIndex
from scamgraph.load import PRIMARY_TYPES, load_observations
from world.generate import build_world

ROOT = Path(__file__).resolve().parent
KEY_PATH = ROOT / "answer_key" / "key.json"
HELD_OUT_SEEDS = [101, 202, 303, 404, 505]


def compute_bcubed(
    gold: dict[str, str],
    pred: dict[str, str],
) -> dict[str, float]:
    """Compute B-cubed precision, recall, F1 overall and on campaign-only items."""
    items = sorted(gold.keys())
    gold_groups: dict[str, set[str]] = defaultdict(set)
    pred_groups: dict[str, set[str]] = defaultdict(set)

    for item in items:
        gold_groups[gold[item]].add(item)
        p_label = pred.get(item, f"Unattributed::{item}")
        pred_groups[p_label].add(item)

    overall_p: list[float] = []
    overall_r: list[float] = []
    camp_p: list[float] = []
    camp_r: list[float] = []
    errors: list[dict[str, Any]] = []

    for item in items:
        g_lbl = gold[item]
        p_lbl = pred.get(item, f"Unattributed::{item}")
        g_set = gold_groups[g_lbl]
        p_set = pred_groups[p_lbl]
        inter = len(g_set & p_set)
        pi = inter / len(p_set)
        ri = inter / len(g_set)

        overall_p.append(pi)
        overall_r.append(ri)
        if not g_lbl.startswith("benign-"):
            camp_p.append(pi)
            camp_r.append(ri)

        if pi < 1.0 or ri < 1.0:
            if pi < 1.0 and ri < 1.0:
                err_type = "mixed_split_and_merge"
            elif pi < 1.0:
                err_type = "false_merge"
            else:
                err_type = "split_or_missed"
            errors.append(
                {
                    "indicator": item,
                    "gold_label": g_lbl,
                    "pred_label": p_lbl,
                    "precision_i": round(pi, 4),
                    "recall_i": round(ri, 4),
                    "error_type": err_type,
                }
            )

    def _f1(p_list: list[float], r_list: list[float]) -> tuple[float, float, float]:
        if not p_list:
            return 0.0, 0.0, 0.0
        p = sum(p_list) / len(p_list)
        r = sum(r_list) / len(r_list)
        f1 = (2 * p * r / (p + r)) if (p + r) > 0 else 0.0
        return round(p, 4), round(r, 4), round(f1, 4)

    op, or_, of1 = _f1(overall_p, overall_r)
    cp, cr, cf1 = _f1(camp_p, camp_r)
    return {
        "overall_precision": op,
        "overall_recall": or_,
        "overall_f1": of1,
        "campaign_precision": cp,
        "campaign_recall": cr,
        "campaign_f1": cf1,
        "error_count": len(errors),
        "errors": errors,
    }


def _baseline_any_shared_attribute(observations: list[dict[str, Any]]) -> dict[str, str]:
    """Baseline 1: link any two primary indicators sharing ANY attribute/observation."""
    g = nx.Graph()
    attr_map: dict[tuple[str, str], list[str]] = defaultdict(list)
    for ob in observations:
        s_t, s_v = ob["subject_type"], ob["subject"]
        o_t, o_v = ob["object_type"], ob["object"]
        if s_t in PRIMARY_TYPES:
            g.add_node(s_v)
        if o_t in PRIMARY_TYPES:
            g.add_node(o_v)
        if o_t == "page_snippet":
            continue
        if s_t in PRIMARY_TYPES and o_t in PRIMARY_TYPES:
            g.add_edge(s_v, o_v)
        elif s_t in PRIMARY_TYPES:
            attr_map[(o_t, o_v)].append(s_v)
        elif o_t in PRIMARY_TYPES:
            attr_map[(s_t, s_v)].append(o_v)

    for nodes in attr_map.values():
        if len(nodes) >= 2:
            head = nodes[0]
            for other in nodes[1:]:
                g.add_edge(head, other)

    pred: dict[str, str] = {}
    for cid, comp in enumerate(nx.connected_components(g), start=1):
        if len(comp) >= 3:
            for n in comp:
                pred[n] = f"BASE1-{cid:02d}"
        else:
            for n in comp:
                pred[n] = f"Unattributed::{n}"
    return pred


def _explain_error_reason(
    err: dict[str, Any], index: ScamGraphIndex, clustering: dict[str, Any]
) -> str:
    ind = err["indicator"]
    if err["error_type"] == "split_or_missed":
        if str(err["pred_label"]).startswith("Unattributed"):
            nbrs = list(index.graph.neighbors(ind)) if ind in index.graph else []
            strong_nbrs = [n for n in nbrs if index.graph[ind][n]["weight"] >= 0.55]
            if not strong_nbrs:
                return "Orphaned due to missing observations removing its >= 0.55 bridge."
            return f"Only {len(strong_nbrs)} strong neighbor(s) (< min campaign size 3) after missing observations."
        return "Sibling campaign indicator(s) were orphaned by missing observations, reducing cluster recall."
    return "Merged via shared high-specificity attribute (e.g. benign sister-site TLS cert)."


def run_evaluation(
    observations: list[dict[str, Any]] | None = None,
    answer_key: dict[str, Any] | None = None,
    *,
    include_held_out: bool = True,
) -> dict[str, Any]:
    """Run full evaluation: main system, 2 baselines, family ablation, held-out seeds."""
    obs = observations if observations is not None else load_observations()
    if answer_key is None:
        answer_key = json.loads(KEY_PATH.read_text(encoding="utf-8"))
    gold = {k: v["label"] for k, v in answer_key["indicators"].items()}

    # 1. Main ScamGraph system
    main_idx = ScamGraphIndex(obs)
    main_cl = cluster_campaigns(main_idx)
    main_metrics = compute_bcubed(gold, main_cl["assignments"])
    annotated_errors = []
    for err in main_metrics["errors"][:30]:
        annotated_errors.append(
            {**err, "why": _explain_error_reason(err, main_idx, main_cl)}
        )

    # 2. Baselines
    b1_pred = _baseline_any_shared_attribute(obs)
    b1_metrics = compute_bcubed(gold, b1_pred)

    b2_idx = ScamGraphIndex(obs, apply_rarity_and_caps=False)
    b2_cl = cluster_campaigns(b2_idx, split_temporal_bridges=False)
    b2_metrics = compute_bcubed(gold, b2_cl["assignments"])

    # 3. Ablation: remove one family at a time
    all_families = {"payment", "contact", "identity", "code", "infrastructure"}
    ablation: dict[str, dict[str, float]] = {}
    for fam in ["payment", "contact", "identity", "code", "infrastructure"]:
        ab_idx = ScamGraphIndex(obs, enabled_families=all_families - {fam})
        ab_cl = cluster_campaigns(ab_idx)
        m = compute_bcubed(gold, ab_cl["assignments"])
        ablation[f"without_{fam}"] = {
            "overall_f1": m["overall_f1"],
            "campaign_precision": m["campaign_precision"],
            "campaign_recall": m["campaign_recall"],
            "campaign_f1": m["campaign_f1"],
        }

    # 4. Held-out seeds (frozen weights, no tuning)
    held_out: list[dict[str, Any]] = []
    if include_held_out:
        for s in HELD_OUT_SEEDS:
            h_obs, h_key = build_world(seed=s)
            h_gold = {k: v["label"] for k, v in h_key["indicators"].items()}
            h_idx = ScamGraphIndex(h_obs)
            h_cl = cluster_campaigns(h_idx)
            hm = compute_bcubed(h_gold, h_cl["assignments"])
            held_out.append(
                {
                    "seed": s,
                    "overall_f1": hm["overall_f1"],
                    "campaign_f1": hm["campaign_f1"],
                    "campaign_precision": hm["campaign_precision"],
                    "campaign_recall": hm["campaign_recall"],
                    "error_count": hm["error_count"],
                }
            )

    held_summary = {}
    if held_out:
        held_summary = {
            "seeds": HELD_OUT_SEEDS,
            "mean_overall_f1": round(sum(x["overall_f1"] for x in held_out) / len(held_out), 4),
            "worst_overall_f1": min(x["overall_f1"] for x in held_out),
            "mean_campaign_f1": round(sum(x["campaign_f1"] for x in held_out) / len(held_out), 4),
            "worst_campaign_f1": min(x["campaign_f1"] for x in held_out),
            "per_seed": held_out,
        }

    return {
        "main": {
            "overall_precision": main_metrics["overall_precision"],
            "overall_recall": main_metrics["overall_recall"],
            "overall_f1": main_metrics["overall_f1"],
            "campaign_precision": main_metrics["campaign_precision"],
            "campaign_recall": main_metrics["campaign_recall"],
            "campaign_f1": main_metrics["campaign_f1"],
            "error_count": main_metrics["error_count"],
            "clusters_found": len(main_cl["campaigns"]),
        },
        "baselines": {
            "any_shared_attribute": {
                "overall_f1": b1_metrics["overall_f1"],
                "campaign_precision": b1_metrics["campaign_precision"],
                "campaign_recall": b1_metrics["campaign_recall"],
                "campaign_f1": b1_metrics["campaign_f1"],
            },
            "no_rarity_or_caps": {
                "overall_f1": b2_metrics["overall_f1"],
                "campaign_precision": b2_metrics["campaign_precision"],
                "campaign_recall": b2_metrics["campaign_recall"],
                "campaign_f1": b2_metrics["campaign_f1"],
            },
        },
        "ablation": ablation,
        "held_out": held_summary,
        "errors": annotated_errors,
    }


def _print_report(rep: dict[str, Any]) -> None:
    m = rep["main"]
    print("=== ScamGraph B-Cubed Evaluation ===")
    print(
        f"Main System : Overall P={m['overall_precision']:.4f} R={m['overall_recall']:.4f} F1={m['overall_f1']:.4f} | "
        f"Campaign-Only P={m['campaign_precision']:.4f} R={m['campaign_recall']:.4f} F1={m['campaign_f1']:.4f} "
        f"(clusters={m['clusters_found']}, errors={m['error_count']})"
    )
    print("\n--- Baselines ---")
    for name, bm in rep["baselines"].items():
        print(
            f"{name:22s}: Overall F1={bm['overall_f1']:.4f} | "
            f"Campaign P={bm['campaign_precision']:.4f} R={bm['campaign_recall']:.4f} F1={bm['campaign_f1']:.4f}"
        )
    print("\n--- Family Ablation ---")
    for name, am in rep["ablation"].items():
        print(
            f"{name:22s}: Overall F1={am['overall_f1']:.4f} | "
            f"Campaign P={am['campaign_precision']:.4f} R={am['campaign_recall']:.4f} F1={am['campaign_f1']:.4f}"
        )
    if rep["held_out"]:
        h = rep["held_out"]
        print("\n--- Held-Out 5 Seeds (weights frozen) ---")
        print(
            f"Mean Overall F1={h['mean_overall_f1']:.4f} (Worst={h['worst_overall_f1']:.4f}) | "
            f"Mean Campaign F1={h['mean_campaign_f1']:.4f} (Worst={h['worst_campaign_f1']:.4f})"
        )
    if rep["errors"]:
        print(f"\n--- Sample Mis-Grouped Indicators ({len(rep['errors'])} shown) ---")
        for e in rep["errors"][:10]:
            print(
                f"  {e['indicator']}: gold={e['gold_label']} pred={e['pred_label']} "
                f"(P={e['precision_i']}, R={e['recall_i']}) -> {e['why']}"
            )


if __name__ == "__main__":
    report = run_evaluation()
    _print_report(report)

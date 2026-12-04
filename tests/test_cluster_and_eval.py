"""Phase 3 tests: campaign clustering, Louvain bridge split, and B-cubed evaluation."""
from __future__ import annotations

import networkx as nx

from evaluate import compute_bcubed, run_evaluation
from scamgraph.cluster import _split_weakly_bridged, cluster_campaigns
from scamgraph.graph import ScamGraphIndex
from scamgraph.load import load_observations


def test_cluster_campaigns_produces_profiles() -> None:
    obs = load_observations()
    idx = ScamGraphIndex(obs)
    res = cluster_campaigns(idx)
    assert len(res["campaigns"]) >= 4
    for camp in res["campaigns"]:
        assert camp["campaign_id"].startswith("CAMP-")
        assert camp["indicator_counts"]["total"] >= 3
        assert camp["evidence_ids"]
        assert 0.0 <= camp["cohesion_score"] <= 1.0
        assert camp["first_seen"] <= camp["last_seen"]
        # Ensure benign shared hosting & look-alike are NOT in any campaign
        assert "legit-shared-001.example" not in camp["all_members"]
        assert "echallan-gov-verify-lookalike.example" not in camp["all_members"]
        assert "legit-shop-01.example" not in camp["all_members"]


def test_louvain_splits_weak_single_family_bridge_only() -> None:
    # Build two tight 4-node cliques joined by ONE weak (0.60) single-family bridge
    g = nx.Graph()
    for grp in (["a1", "a2", "a3", "a4"], ["b1", "b2", "b3", "b4"]):
        for i in range(len(grp)):
            for j in range(i + 1, len(grp)):
                g.add_edge(grp[i], grp[j], weight=0.90, family_scores={"payment": 0.90})
    g.add_edge("a4", "b1", weight=0.60, family_scores={"contact": 0.60})
    split_parts = _split_weakly_bridged(g)
    assert len(split_parts) == 2

    # If the bridge rests on TWO families, do NOT keep the split
    g["a4"]["b1"]["family_scores"] = {"contact": 0.60, "identity": 0.55}
    kept_together = _split_weakly_bridged(g)
    assert len(kept_together) == 1


def test_bcubed_evaluation_beats_baselines() -> None:
    rep = run_evaluation(include_held_out=False)
    main = rep["main"]
    b1 = rep["baselines"]["any_shared_attribute"]
    b2 = rep["baselines"]["no_rarity_or_caps"]
    assert main["overall_f1"] > b2["overall_f1"] > b1["overall_f1"]
    assert main["campaign_f1"] > b2["campaign_f1"] > b1["campaign_f1"]
    assert main["campaign_f1"] >= 0.90
    assert set(rep["ablation"].keys()) == {
        "without_payment",
        "without_contact",
        "without_identity",
        "without_code",
        "without_infrastructure",
    }


def test_bcubed_math_sanity() -> None:
    gold = {"a": "C1", "b": "C1", "c": "benign-1"}
    pred = {"a": "P1", "b": "P1", "c": "Unattributed::c"}
    m = compute_bcubed(gold, pred)
    assert m["overall_f1"] == 1.0
    assert m["campaign_f1"] == 1.0

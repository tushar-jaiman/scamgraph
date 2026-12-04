"""Greedy disruption planner for campaign infrastructure and payment/contact routes."""
from __future__ import annotations

from typing import Any

from scamgraph.graph import ScamGraphIndex

AGENCY_BY_TYPE = {
    "upi": ("Payment Provider (PSP / NPCI)", "High (24h)"),
    "phone": ("Telecom Operator", "High (24h)"),
    "channel": ("Messaging Platform", "Medium-High (48h)"),
    "ip": ("Hosting Provider", "Medium (48-72h)"),
    "tls_cert": ("Certificate Authority / Host", "Medium (72h)"),
    "tracking_id": ("Analytics / Tag Provider", "Low-Medium (72h)"),
}


def plan_disruption(
    index: ScamGraphIndex,
    campaign: dict[str, Any],
    *,
    max_targets: int = 3,
) -> dict[str, Any]:
    """Rank takedown targets greedily by campaign domains/indicators & connectivity cut.

    Never recommends acting on shared legitimate infrastructure (hosting IPs,
    popular registrars/nameservers, CDN certs, or popular analytics tags).
    """
    members = set(campaign.get("all_members", []))
    domains = {m for m in members if index.node_types.get(m) == "domain"}
    # Target set to cover: campaign domains (or all operational members if domain count is small)
    target_universe = domains if len(domains) >= 3 else members
    universe_label = "domains" if len(domains) >= 3 else "indicators"

    cg = index.graph
    sub_nodes = members & set(cg.nodes())

    candidates: list[dict[str, Any]] = []
    excluded_shared_infra: list[dict[str, Any]] = []
    seen_excluded: set[str] = set()

    # 1. Operational primary targets inside campaign (upi, phone, channel)
    for m in sorted(members):
        m_type = index.node_types.get(m, "")
        if m_type not in {"upi", "phone", "channel"}:
            continue
        # Check if node has outside (non-campaign) direct links in >=0.55 or recycled usage
        outside_links = [
            nbr for nbr in cg.neighbors(m)
            if nbr not in members and cg[m][nbr]["weight"] >= 0.55
        ]
        if outside_links:
            if m not in seen_excluded:
                seen_excluded.add(m)
                excluded_shared_infra.append(
                    {
                        "target": m,
                        "type": m_type,
                        "reason": f"Connected to {len(outside_links)} outside/recycled site(s); excluded to avoid collateral disruption.",
                    }
                )
            continue

        # Which target_universe nodes connect directly to m (or within 1 hop inside campaign)?
        covered = set()
        ev_ids: list[str] = []
        edges_cut = 0
        for nbr in cg.neighbors(m):
            if nbr in sub_nodes and cg[m][nbr]["weight"] >= 0.55:
                edges_cut += 1
                ev_ids.extend(cg[m][nbr].get("evidence_ids", []))
                if nbr in target_universe:
                    covered.add(nbr)
        # Also include direct attribute-like reach via m (e.g. channel -> phone/upi -> domain)
        for nbr in list(covered):
            pass
        if m in target_universe:
            covered.add(m)

        if covered or edges_cut > 0:
            agency, urgency = AGENCY_BY_TYPE[m_type]
            candidates.append(
                {
                    "target": m,
                    "type": m_type,
                    "agency": agency,
                    "urgency": urgency,
                    "covered": covered,
                    "edges_cut": edges_cut,
                    "evidence_ids": sorted(set(ev_ids)),
                }
            )

    # 2. Dedicated attribute targets (tracking_id, tls_cert, ip) ONLY if campaign-exclusive
    attr_candidates: dict[tuple[str, str], set[str]] = {}
    for m in members:
        for (a_type, a_val) in index.node_attrs.get(m, {}):
            if a_type in {"registrar", "nameserver", "upi_handle", "kit_hash"}:
                if a_val not in seen_excluded:
                    seen_excluded.add(a_val)
                    deg = index.attribute_degree(a_type, a_val)
                    excluded_shared_infra.append(
                        {
                            "target": a_val,
                            "type": a_type,
                            "reason": f"Shared utility/code ({a_type}, global degree={deg}); never targeted for takedown.",
                        }
                    )
                continue
            if a_type in {"ip", "tls_cert", "tracking_id"}:
                attr_candidates.setdefault((a_type, a_val), set()).add(m)

    for (a_type, a_val), camp_holders in sorted(attr_candidates.items()):
        global_holders = index.attr_nodes.get((a_type, a_val), set())
        outside = global_holders - members
        if outside:
            if a_val not in seen_excluded:
                seen_excluded.add(a_val)
                excluded_shared_infra.append(
                    {
                        "target": a_val,
                        "type": a_type,
                        "reason": f"Shared with {len(outside)} outside/legitimate indicator(s) (global degree={len(global_holders)}); excluded.",
                    }
                )
            continue

        covered = {h for h in camp_holders if h in target_universe}
        ev_ids = []
        for h in camp_holders:
            rec = index.node_attrs[h].get((a_type, a_val))
            if rec:
                ev_ids.extend(rec["obs_ids"])
        if covered:
            agency, urgency = AGENCY_BY_TYPE[a_type]
            candidates.append(
                {
                    "target": a_val,
                    "type": a_type,
                    "agency": agency,
                    "urgency": urgency,
                    "covered": covered,
                    "edges_cut": len(camp_holders),
                    "evidence_ids": sorted(set(ev_ids)),
                }
            )

    # Greedy selection maximizing newly covered target_universe items, then operational priority
    priority_bonus = {"upi": 3, "phone": 2, "channel": 2, "tracking_id": 1, "tls_cert": 1, "ip": 0}
    selected: list[dict[str, Any]] = []
    already_covered: set[str] = set()
    remaining = list(candidates)

    while remaining and len(selected) < max_targets:
        best_idx = -1
        best_key = (-1, -1, -1, "")
        for i, cand in enumerate(remaining):
            new_cov = len(cand["covered"] - already_covered)
            key = (
                new_cov,
                cand["edges_cut"],
                priority_bonus.get(cand["type"], 0),
                cand["target"],
            )
            if key > best_key:
                best_key = key
                best_idx = i
        if best_idx < 0:
            break
        chosen = remaining.pop(best_idx)
        newly = sorted(chosen["covered"] - already_covered)
        already_covered |= chosen["covered"]
        total_u = max(1, len(target_universe))
        selected.append(
            {
                "rank": len(selected) + 1,
                "target": chosen["target"],
                "type": chosen["type"],
                "agency": chosen["agency"],
                "urgency": chosen["urgency"],
                "newly_affected_count": len(newly),
                "total_affected_by_target": len(chosen["covered"]),
                "cumulative_affected_count": len(already_covered),
                "cumulative_pct": round(100.0 * len(already_covered) / total_u, 1),
                "edges_cut": chosen["edges_cut"],
                "evidence_ids": chosen["evidence_ids"][:20],
                "rationale": (
                    f"Disrupts {len(chosen['covered'])} {universe_label} ({len(newly)} newly covered) "
                    f"and cuts {chosen['edges_cut']} campaign link(s) via {chosen['type']}."
                ),
            }
        )

    affected_domains = len(already_covered & domains) if domains else len(already_covered)
    total_domains = len(domains) if domains else len(target_universe)
    headline = (
        f"Simulation on this synthetic world: act on these {len(selected)} item(s) "
        f"to affect {affected_domains} of {total_domains} {universe_label if not domains else 'domains'}."
    )

    return {
        "campaign_id": campaign["campaign_id"],
        "simulation_disclaimer": "Simulation on this synthetic world only; does not predict real-world takedown outcomes.",
        "headline": headline,
        "affected_count": affected_domains,
        "total_count": total_domains,
        "unit": "domains" if domains else "indicators",
        "actions": selected,
        "excluded_shared_infra": excluded_shared_infra[:10],
    }

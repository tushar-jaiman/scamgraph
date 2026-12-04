"""Deterministic, rule-based investigator agent narration (offline, no LLM)."""
from __future__ import annotations

from typing import Any


def narrate_pivot(pivot_result: dict[str, Any]) -> dict[str, Any]:
    """Produce a step-by-step rule-based investigation log from a pivot result."""
    if not pivot_result.get("found"):
        return {
            "mode": "Deterministic rule-based narration (offline, no LLM)",
            "steps": [
                {
                    "step": 1,
                    "action": "Lookup",
                    "status": "not_found",
                    "detail": f"Indicator '{pivot_result.get('query')}' was not found in synthetic observations.",
                    "evidence_ids": [],
                }
            ],
        }

    seed = pivot_result["seed"]
    seed_type = pivot_result["seed_type"]
    links = pivot_result.get("links", [])
    weak = pivot_result.get("weak_leads", [])
    snippets = pivot_result.get("snippets", [])

    steps: list[dict[str, Any]] = [
        {
            "step": 1,
            "action": "Normalize & Seed",
            "status": "accepted",
            "detail": (
                f"Normalized query '{pivot_result['query']}' to {seed_type} '{seed}'. "
                "Starting best-first traversal (max depth 6, expand >= 0.55)."
            ),
            "evidence_ids": [],
        }
    ]

    strong_links = [x for x in links if x["band"] == "Strong"]
    probable_links = [x for x in links if x["band"] == "Probable"]

    if strong_links:
        ev = sorted({eid for x in strong_links for eid in x["evidence_ids"]})
        steps.append(
            {
                "step": len(steps) + 1,
                "action": "Accept Strong Links (>= 0.80)",
                "status": "accepted",
                "detail": (
                    f"Accepted {len(strong_links)} Strong indicator(s) via high-specificity "
                    f"payment/contact/identity clues (top: {strong_links[0]['indicator']} @ {strong_links[0]['confidence']:.2f})."
                ),
                "evidence_ids": ev[:15],
            }
        )

    if probable_links:
        ev = sorted({eid for x in probable_links for eid in x["evidence_ids"]})
        steps.append(
            {
                "step": len(steps) + 1,
                "action": "Accept Probable Multi-Hop Links (0.55 - 0.79)",
                "status": "accepted",
                "detail": (
                    f"Extended traversal through {len(probable_links)} Probable indicator(s) "
                    f"(max hops reached: {max(len(x['hop_path']) - 1 for x in probable_links)})."
                ),
                "evidence_ids": ev[:15],
            }
        )

    if weak:
        ev = sorted({eid for x in weak for eid in x["evidence_ids"]})
        steps.append(
            {
                "step": len(steps) + 1,
                "action": "Isolate Weak Leads (0.35 - 0.54)",
                "status": "rejected_for_expansion",
                "detail": (
                    f"Held back {len(weak)} Weak lead(s) (e.g. {weak[0]['indicator']} @ {weak[0]['confidence']:.2f}) "
                    "due to code-only cap, rarity dilution, or >90-day time decay. Listed separately, not expanded."
                ),
                "evidence_ids": ev[:10],
            }
        )
    else:
        steps.append(
            {
                "step": len(steps) + 1,
                "action": "Filter Hubs & Weak Clues (< 0.55)",
                "status": "filtered",
                "detail": "Discounted shared hosting IPs, popular registrars/nameservers, and >100-site CDN/analytics decoys below 0.35.",
                "evidence_ids": [],
            }
        )

    if snippets:
        steps.append(
            {
                "step": len(steps) + 1,
                "action": "Record Inert Page Snippets",
                "status": "data_only",
                "detail": (
                    f"Recorded {len(snippets)} page snippet(s) strictly as inert text metadata; "
                    "no embedded text was executed or allowed to alter heuristic scores."
                ),
                "evidence_ids": [s["id"] for s in snippets],
            }
        )

    return {
        "mode": "Deterministic rule-based narration (offline, no LLM)",
        "elapsed_ms": pivot_result.get("elapsed_ms"),
        "steps": steps,
    }

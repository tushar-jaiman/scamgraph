"""Centralized heuristic scoring configuration and pairwise link scoring.

All weights, thresholds, and bands in this file are deterministic heuristics
for infrastructure/fingerprint triage, NOT calibrated statistical probabilities.
"""
from __future__ import annotations

from datetime import date
from math import prod
from typing import Any

# Centralized heuristic scoring configuration with explicit justifications.
SCORING_CONFIG: dict[str, Any] = {
    "base_weights": {
        # Payment: direct monetary destination; highest operational specificity.
        "upi": 0.90,
        # Contact: phone numbers are strongly tied to an operator unless recycled.
        "phone": 0.85,
        # Identity: analytics/tracking IDs are intentionally embedded by campaign ops.
        "tracking_id": 0.80,
        # Identity: custom TLS certs reused across rotated scam domains.
        "tls_cert": 0.80,
        # Contact: Telegram/WhatsApp channels coordinate lures and payment drops.
        "channel": 0.75,
        # Code: phishing kits are frequently shared/sold across unrelated gangs.
        "kit_hash": 0.45,
        # Infrastructure: hosting IPs are commonly multi-tenant (shared hosting).
        "ip": 0.30,
        # Infrastructure: DNS nameservers are routinely shared across thousands of domains.
        "nameserver": 0.15,
        # Payment suffix: payment gateway handles (@fakepay) are shared by legit merchants.
        "upi_handle": 0.10,
        # Infrastructure: registrars serve millions of unrelated domains.
        "registrar": 0.05,
        # Inert content: page snippets are data only (Guardrail 6), never scored.
        "page_snippet": 0.00,
    },
    "families": {
        "upi": "payment",
        "upi_handle": "payment",
        "phone": "contact",
        "channel": "contact",
        "tls_cert": "identity",
        "tracking_id": "identity",
        "kit_hash": "code",
        "ip": "infrastructure",
        "nameserver": "infrastructure",
        "registrar": "infrastructure",
    },
    # Rarity regime: infrastructure decays steeply past 4 sites; fingerprints keep
    # full weight up to 60 sites (campaigns rotate dozens of domains) then decay.
    "rarity_thresholds": {
        "infrastructure_types": {"ip", "nameserver", "registrar", "upi_handle"},
        "infrastructure_knee": 4,
        "fingerprint_types": {"upi", "phone", "tracking_id", "tls_cert", "channel", "kit_hash"},
        "fingerprint_knee": 60,
    },
    # Hard caps prevent weak/shared evidence classes from reaching Probable (>= 0.55).
    "caps": {
        "infrastructure_only": 0.35,
        "code_only": 0.45,
    },
    # Temporal decay: usage windows separated by > 90 days halve item weight
    # to neutralize recycled phone numbers and long-dormant infrastructure reuse.
    "time_decay": {
        "gap_days_threshold": 90,
        "multiplier": 0.50,
    },
    # Traversal & clustering bounds.
    "traversal": {
        "max_depth": 6,
        "hub_degree_limit": 60,
        "link_threshold": 0.55,
        "weak_threshold": 0.35,
    },
    # Heuristic bands (NOT probabilities).
    "bands": {
        "strong_min": 0.80,
        "probable_min": 0.55,
        "weak_min": 0.35,
    },
}


def get_band(score: float) -> str:
    bands = SCORING_CONFIG["bands"]
    if score >= bands["strong_min"]:
        return "Strong"
    if score >= bands["probable_min"]:
        return "Probable"
    if score >= bands["weak_min"]:
        return "Weak lead"
    return "Unlinked"


def window_gap_days(w1: tuple[date, date] | None, w2: tuple[date, date] | None) -> int:
    """Return number of days separating two closed date intervals (0 if overlapping)."""
    if w1 is None or w2 is None:
        return 0
    s1, e1 = w1
    s2, e2 = w2
    if e1 < s2:
        return (s2 - e1).days
    if e2 < s1:
        return (s1 - e2).days
    return 0


def compute_rarity_multiplier(attr_type: str, degree: int) -> float:
    deg = max(1, degree)
    rt = SCORING_CONFIG["rarity_thresholds"]
    if attr_type in rt["infrastructure_types"]:
        return min(1.0, rt["infrastructure_knee"] / float(deg))
    if attr_type in rt["fingerprint_types"]:
        if deg <= rt["fingerprint_knee"]:
            return 1.0
        return rt["fingerprint_knee"] / float(deg)
    return 0.0


def score_clue(
    attr_type: str,
    degree: int,
    w1: tuple[date, date] | None = None,
    w2: tuple[date, date] | None = None,
    *,
    enabled_families: set[str] | None = None,
) -> dict[str, Any]:
    """Score a single shared or direct clue with rarity and time decay."""
    base = SCORING_CONFIG["base_weights"].get(attr_type, 0.0)
    family = SCORING_CONFIG["families"].get(attr_type)
    if family is None or base <= 0.0:
        return {
            "attr_type": attr_type,
            "family": family,
            "base_weight": base,
            "degree": degree,
            "rarity_multiplier": 0.0,
            "gap_days": 0,
            "time_multiplier": 1.0,
            "final_weight": 0.0,
            "reasons": ["Unscored type"],
        }

    if enabled_families is not None and family not in enabled_families:
        return {
            "attr_type": attr_type,
            "family": family,
            "base_weight": base,
            "degree": degree,
            "rarity_multiplier": 0.0,
            "gap_days": 0,
            "time_multiplier": 1.0,
            "final_weight": 0.0,
            "reasons": [f"Family '{family}' ablated"],
        }

    rarity_mult = compute_rarity_multiplier(attr_type, degree)
    gap = window_gap_days(w1, w2)
    td_cfg = SCORING_CONFIG["time_decay"]
    time_mult = td_cfg["multiplier"] if gap > td_cfg["gap_days_threshold"] else 1.0
    final_w = base * rarity_mult * time_mult

    reasons: list[str] = []
    if rarity_mult < 1.0:
        reasons.append(f"rarity discounted (degree={degree}, x{rarity_mult:.3f})")
    if time_mult < 1.0:
        reasons.append(f"time-gap discounted ({gap}d > {td_cfg['gap_days_threshold']}d, x{time_mult:.2f})")
    if not reasons:
        reasons.append("full weight (rare & temporally aligned)")

    return {
        "attr_type": attr_type,
        "family": family,
        "base_weight": round(base, 4),
        "degree": degree,
        "rarity_multiplier": round(rarity_mult, 4),
        "gap_days": gap,
        "time_multiplier": time_mult,
        "final_weight": round(final_w, 6),
        "reasons": reasons,
    }


def combine_clues(
    clue_scores: list[dict[str, Any]],
    *,
    apply_rarity_and_caps: bool = True,
) -> dict[str, Any]:
    """Combine scored clues: max within family, noisy-OR across families, then caps."""
    if not clue_scores:
        return {
            "score": 0.0,
            "band": "Unlinked",
            "family_scores": {},
            "cap_applied": None,
            "noisy_or_raw": 0.0,
            "clues": [],
        }

    family_best: dict[str, float] = {}
    for c in clue_scores:
        fam = c["family"]
        w = c["final_weight"] if apply_rarity_and_caps else c["base_weight"]
        if fam and w > 0.0:
            if fam not in family_best or w > family_best[fam]:
                family_best[fam] = w

    if not family_best:
        return {
            "score": 0.0,
            "band": "Unlinked",
            "family_scores": {},
            "cap_applied": None,
            "noisy_or_raw": 0.0,
            "clues": clue_scores,
        }

    raw_score = 1.0 - prod(1.0 - w for w in family_best.values())
    final_score = raw_score
    cap_applied: str | None = None

    if apply_rarity_and_caps:
        fams = set(family_best.keys())
        caps = SCORING_CONFIG["caps"]
        if fams == {"infrastructure"} and final_score > caps["infrastructure_only"]:
            final_score = caps["infrastructure_only"]
            cap_applied = f"infrastructure_only <= {caps['infrastructure_only']}"
        elif fams == {"code"} and final_score > caps["code_only"]:
            final_score = caps["code_only"]
            cap_applied = f"code_only <= {caps['code_only']}"

    final_score = round(final_score, 4)
    return {
        "score": final_score,
        "band": get_band(final_score),
        "family_scores": {k: round(v, 4) for k, v in family_best.items()},
        "cap_applied": cap_applied,
        "noisy_or_raw": round(raw_score, 4),
        "clues": clue_scores,
    }

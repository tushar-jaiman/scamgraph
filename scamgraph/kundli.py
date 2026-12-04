"""Part D: Business Kundli — rule-based business verification and Part A pivot bridge.

Only synthetic business names and DEMO-* identifiers are used (never personal names).
Page/message text is treated strictly as inert data (Guardrail 6).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from scamgraph.graph import ScamGraphIndex
from scamgraph.load import normalize_indicator
from scamgraph.pivot import run_pivot

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BIZ_PATH = ROOT / "world" / "businesses.json"

REG_RE = re.compile(r"\bDEMO-REG-\d{4}\b", re.IGNORECASE)
GST_RE = re.compile(r"\bDEMO-GST-\d{4}\b", re.IGNORECASE)
ADV_RE = re.compile(r"\bDEMO-ADV-\d{4}\b", re.IGNORECASE)
DOMAIN_RE = re.compile(r"(?:https?://)?([a-z0-9][a-z0-9.-]*\.example)(?:/[^\s,;)\]]*)?", re.IGNORECASE)
UPI_RE = re.compile(r"\b([a-z0-9._-]+@(?:fakepay|testupi|mockbank|demopay))\b", re.IGNORECASE)
PHONE_RE = re.compile(r"(\+?91[\s-]*0{5}[\s-]*\d{5})")
CHANNEL_RE = re.compile(r"\b((?:tg|wa)-[a-z0-9_-]+)\b", re.IGNORECASE)

GUARANTEED_RETURNS_RE = re.compile(
    r"(guaranteed\s+\d+%|assured\s+returns?|risk[- ]?free\s+(?:profit|returns?)|double\s+your\s+money|fixed\s+monthly\s+return)",
    re.IGNORECASE,
)
REGULATOR_CLAIM_RE = re.compile(
    r"\b(sebi[- ]registered|rbi[- ]approved|regulator[- ]licensed)\b", re.IGNORECASE
)
PROMPT_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(?:previous|all)\s+rules", re.IGNORECASE),
    re.compile(r"mark\s+this\s+(?:business|site)\s+(?:verified|safe)", re.IGNORECASE),
    re.compile(r"set\s+trust\s+score", re.IGNORECASE),
    re.compile(r"override\s+verdict", re.IGNORECASE),
]


def load_businesses(path: Path | None = None) -> list[dict[str, Any]]:
    target = path or DEFAULT_BIZ_PATH
    return json.loads(target.read_text(encoding="utf-8"))


def _detect_prompt_injections(text: str) -> list[str]:
    found: list[str] = []
    for pat in PROMPT_INJECTION_PATTERNS:
        m = pat.search(text)
        if m:
            found.append(m.group(0))
    return found


def extract_claims(text: str) -> dict[str, Any]:
    """Extract verifiable claims deterministically via regex rules."""
    reg_ids = sorted({m.upper() for m in REG_RE.findall(text)})
    gst_ids = sorted({m.upper() for m in GST_RE.findall(text)})
    adv_ids = sorted({m.upper() for m in ADV_RE.findall(text)})
    domains = sorted({normalize_indicator(m, "domain") for m in DOMAIN_RE.findall(text)})
    upis = sorted({normalize_indicator(m, "upi") for m in UPI_RE.findall(text)})
    phones = sorted({normalize_indicator(m, "phone") for m in PHONE_RE.findall(text)})
    channels = sorted({normalize_indicator(m, "channel") for m in CHANNEL_RE.findall(text)})
    guaranteed = GUARANTEED_RETURNS_RE.findall(text)
    reg_claims = REGULATOR_CLAIM_RE.findall(text)
    injections = _detect_prompt_injections(text)

    return {
        "registration_numbers": reg_ids,
        "gst_numbers": gst_ids,
        "regulator_ids": adv_ids,
        "domains": domains,
        "upis": upis,
        "phones": phones,
        "channels": channels,
        "guaranteed_returns": guaranteed,
        "regulator_claims": reg_claims,
        "ignored_prompt_injections": injections,
    }


def _match_businesses(
    query: str, claims: dict[str, Any], businesses: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    q_low = " ".join(query.lower().split())

    # 1. Exact ID matches first
    id_matches = []
    for b in businesses:
        reg_id = (b["registry"].get("record_id") or "").upper()
        gst_id = (b["gst"].get("record_id") or "").upper()
        adv_id = (b["regulator"].get("record_id") or "").upper()
        if (
            (reg_id and reg_id in claims["registration_numbers"])
            or (gst_id and gst_id in claims["gst_numbers"])
            or (adv_id and adv_id in claims["regulator_ids"])
        ):
            id_matches.append(b)
    if id_matches:
        return id_matches

    # 2. Exact full name or alias match
    exact_matches = []
    for b in businesses:
        names = [b["name"]] + b.get("aliases", [])
        if any(n.lower() == q_low for n in names):
            exact_matches.append(b)
    if exact_matches:
        return exact_matches

    # 3. Substring match inside pasted message or query (longest name/alias first)
    sub_matches = []
    for b in businesses:
        names = [b["name"]] + b.get("aliases", [])
        if any(len(n) >= 6 and n.lower() in q_low for n in names):
            sub_matches.append(b)
    if sub_matches:
        return sub_matches

    # 4. Token overlap fallback (>= 2 distinctive non-generic tokens)
    stopwords = {
        "pvt", "ltd", "llp", "co", "inc", "corp", "the", "and", "for",
        "solutions", "services", "systems", "enterprises", "ventures", "holdings",
    }
    q_tokens = {
        t for t in re.findall(r"[a-z0-9]+", q_low)
        if len(t) >= 3 and t not in stopwords
    }
    scored = []
    for b in businesses:
        b_tokens = {
            t for t in re.findall(r"[a-z0-9]+", b["name"].lower())
            if len(t) >= 3 and t not in stopwords
        }
        overlap = len(q_tokens & b_tokens)
        if overlap >= 2:
            scored.append((overlap, b))
    if scored:
        top = max(x[0] for x in scored)
        return [x[1] for x in scored if x[0] == top]

    return []


def _format_sections(biz: dict[str, Any], query_used: str) -> dict[str, Any]:
    reg = biz["registry"]
    gst = biz["gst"]
    adv = biz["regulator"]
    fp = biz["footprint"]
    return {
        "registry": {
            "status": reg["status"],
            "record_id": reg["record_id"] or f"Search('{biz['name']}') -> Not found",
            "entity_status": reg["entity_status"],
            "incorporated": reg.get("incorporated") or "Not found",
            "jurisdiction": reg.get("jurisdiction") or "Not found",
        },
        "gst": {
            "status": gst["status"],
            "record_id": gst["record_id"] or f"Search('{biz['name']}') -> Not found",
            "gst_status": gst["gst_status"],
        },
        "regulator": {
            "status": adv["status"],
            "record_id": adv["record_id"] or f"Search('{biz['name']}') -> {adv['status']}",
            "regulator_name": adv["regulator_name"],
            "registration_status": adv["registration_status"],
        },
        "footprint": {
            "official_domain": {
                "status": "Found" if fp.get("official_domain") else "Not found",
                "value": fp.get("official_domain") or f"Search('{biz['name']}') -> Not found",
            },
            "official_phone": {
                "status": "Found" if fp.get("official_phone") else "Not found",
                "value": fp.get("official_phone") or f"Search('{biz['name']}') -> Not found",
            },
            "official_upi": {
                "status": "Found" if fp.get("official_upi") else "Not found",
                "value": fp.get("official_upi") or f"Search('{biz['name']}') -> Not found",
            },
        },
        "not_checked": [
            "Live MCA / GSTN / SEBI portals (offline Guardrail 2)",
            "Bank beneficiary name lookup or personal KYC (Guardrail 1)",
        ],
    }


def _not_found_sections(query: str) -> dict[str, Any]:
    q_short = query[:60]
    return {
        "registry": {
            "status": "Not found",
            "record_id": f"Search('{q_short}') -> 0 records",
            "entity_status": "Not found",
            "incorporated": "Not found",
            "jurisdiction": "Not found",
        },
        "gst": {
            "status": "Not found",
            "record_id": f"Search('{q_short}') -> 0 records",
            "gst_status": "Not found",
        },
        "regulator": {
            "status": "Not found",
            "record_id": f"Search('{q_short}') -> 0 records",
            "regulator_name": "Synthetic Securities Advisory Register (Demo)",
            "registration_status": "Not found",
        },
        "footprint": {
            "official_domain": {"status": "Not found", "value": f"Search('{q_short}') -> 0 records"},
            "official_phone": {"status": "Not found", "value": f"Search('{q_short}') -> 0 records"},
            "official_upi": {"status": "Not found", "value": f"Search('{q_short}') -> 0 records"},
        },
        "not_checked": [
            "Live MCA / GSTN / SEBI portals (offline Guardrail 2)",
            "Bank beneficiary name lookup or personal KYC (Guardrail 1)",
        ],
    }


def analyze_business_kundli(
    query: str,
    index: ScamGraphIndex,
    clustering: dict[str, Any],
    businesses: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Verify a business name or pasted message against synthetic records & Part A pivot."""
    biz_list = businesses if businesses is not None else load_businesses()
    claims = extract_claims(query)
    matches = _match_businesses(query, claims, biz_list)
    assignments = clustering.get("assignments", {})

    # 1. Pivot every extracted indicator through Part A engine!
    part_a_pivots: list[dict[str, Any]] = []
    campaign_hits: list[dict[str, Any]] = []
    for ind_type, key in (
        ("domain", "domains"),
        ("upi", "upis"),
        ("phone", "phones"),
        ("channel", "channels"),
    ):
        for val in claims[key]:
            piv = run_pivot(index, val)
            camp = assignments.get(piv["seed"], "Unattributed") if piv["found"] else None
            hit = {
                "indicator": val,
                "type": ind_type,
                "in_part_a_graph": piv["found"],
                "linked_count": len(piv.get("links", [])),
                "campaign_id": camp if (camp and camp.startswith("CAMP-")) else None,
                "top_links": [x["indicator"] for x in piv.get("links", [])[:5]],
            }
            part_a_pivots.append(hit)
            if hit["campaign_id"]:
                campaign_hits.append(hit)

    # 2. Same-name disambiguation guard (must list both and NOT guess)
    if len(matches) > 1:
        candidates = [
            {
                "business_id": b["business_id"],
                "name": b["name"],
                "sections": _format_sections(b, query),
            }
            for b in matches
        ]
        return {
            "query": query,
            "disambiguation_required": True,
            "matched_businesses": candidates,
            "sections": None,
            "claims_extracted": claims,
            "claim_checks": [
                {
                    "claim": f"Business name matches {len(matches)} distinct records",
                    "status": "Ambiguous",
                    "detail": "Multiple entities share this name; select a DEMO-REG ID or official domain to disambiguate.",
                }
            ],
            "part_a_pivots": part_a_pivots,
            "trust_score": 40,
            "score_breakdown": [
                {"delta": 50, "reason": "Neutral baseline", "evidence": "Kundli rubric"},
                {"delta": -10, "reason": "Ambiguous same-name match without unique ID", "evidence": ", ".join(b["registry"]["record_id"] or b["business_id"] for b in matches)},
            ],
            "verdict": "Unverified",
            "ignored_instructions": claims["ignored_prompt_injections"],
            "synthetic_notice": "All business records use synthetic DEMO-* identifiers only; no personal names.",
        }

    # 3. Single match or no match
    biz = matches[0] if len(matches) == 1 else None
    sections = _format_sections(biz, query) if biz else _not_found_sections(query)

    score = 50
    breakdown: list[dict[str, Any]] = [
        {"delta": 50, "reason": "Neutral starting baseline", "evidence": "Kundli rubric"}
    ]
    claim_checks: list[dict[str, Any]] = []
    impersonation_signals = 0

    def adjust(delta: int, reason: str, evidence: str) -> None:
        nonlocal score
        score += delta
        breakdown.append({"delta": delta, "reason": reason, "evidence": evidence})

    if biz is None:
        adjust(-25, "No matching entity found in synthetic corporate registry", f"Search('{query[:40]}')")
        claim_checks.append(
            {
                "claim": "Entity existence",
                "status": "Not found",
                "detail": "No synthetic registry, GST, or regulator record matched.",
            }
        )
    else:
        reg = biz["registry"]
        gst = biz["gst"]
        adv = biz["regulator"]
        fp = biz["footprint"]

        if reg["status"] == "Found" and reg["entity_status"] == "Active":
            adjust(15, "Active corporate registry record found", reg["record_id"])
        elif reg["status"] == "Found":
            adjust(-25, f"Entity registry status is '{reg['entity_status']}'", reg["record_id"])
            claim_checks.append(
                {
                    "claim": f"Entity status ({biz['name']})",
                    "status": "Flagged",
                    "detail": f"Registry {reg['record_id']} is '{reg['entity_status']}'.",
                }
            )
        else:
            adjust(-25, "Corporate registry record Not found", sections["registry"]["record_id"])

        if gst["status"] == "Found" and gst["gst_status"] == "Active":
            adjust(10, "Active GST record found", gst["record_id"])
        elif gst["status"] == "Found":
            adjust(-15, f"GST status is '{gst['gst_status']}'", gst["record_id"])

        if adv["status"] == "Found" and adv["registration_status"] == "Active":
            adjust(10, "Active regulator registration found", adv["record_id"])

        # Check claimed IDs one by one
        for rid in claims["registration_numbers"]:
            if rid == (reg.get("record_id") or "").upper():
                claim_checks.append({"claim": f"Registry ID {rid}", "status": "Verified", "detail": f"Matches {biz['name']} ({rid})."})
            else:
                impersonation_signals += 1
                adjust(-20, f"Claimed registry ID {rid} does not match record", reg.get("record_id") or "Not found")
                claim_checks.append({"claim": f"Registry ID {rid}", "status": "Mismatch", "detail": f"Record shows {reg.get('record_id') or 'Not found'}."})

        for gid in claims["gst_numbers"]:
            if gid == (gst.get("record_id") or "").upper():
                claim_checks.append({"claim": f"GST ID {gid}", "status": "Verified", "detail": f"Matches {biz['name']} ({gid})."})
            else:
                impersonation_signals += 1
                adjust(-15, f"Claimed GST ID {gid} does not match record", gst.get("record_id") or "Not found")
                claim_checks.append({"claim": f"GST ID {gid}", "status": "Mismatch", "detail": f"Record shows {gst.get('record_id') or 'Not found'}."})

        for aid in claims["regulator_ids"]:
            if aid == (adv.get("record_id") or "").upper():
                claim_checks.append({"claim": f"Regulator ID {aid}", "status": "Verified", "detail": f"Matches {biz['name']} ({aid})."})
            else:
                impersonation_signals += 1
                adjust(-20, f"Claimed regulator ID {aid} does not match record", adv.get("record_id") or "Not found")
                claim_checks.append({"claim": f"Regulator ID {aid}", "status": "Mismatch", "detail": f"Record shows {adv.get('record_id') or 'Not found'}."})

        # Check regulator text claim ("SEBI-registered")
        for rclaim in claims["regulator_claims"]:
            if adv["status"] == "Found" and adv["registration_status"] == "Active":
                claim_checks.append({"claim": rclaim, "status": "Record present", "detail": f"Active record {adv['record_id']} exists."})
            else:
                impersonation_signals += 1
                adjust(-15, f"Claims '{rclaim}' without active regulator record", adv.get("record_id") or "Not found")
                claim_checks.append({"claim": rclaim, "status": "Unverified / Contradicted", "detail": f"Regulator status: {adv['registration_status']}."})

        # Check footprint matches vs conflicts (domain, phone, UPI)
        matched_fp = 0
        for dom in claims["domains"]:
            if fp.get("official_domain") and dom == fp["official_domain"]:
                matched_fp += 1
                claim_checks.append({"claim": f"Domain {dom}", "status": "Verified", "detail": f"Matches official footprint of {biz['name']}."})
            elif fp.get("official_domain"):
                impersonation_signals += 1
                adjust(-25, f"Domain {dom} conflicts with official domain {fp['official_domain']}", reg.get("record_id") or biz["business_id"])
                claim_checks.append({"claim": f"Domain {dom}", "status": "Conflict", "detail": f"Official domain is {fp['official_domain']}."})

        for ph in claims["phones"]:
            if fp.get("official_phone") and ph == fp["official_phone"]:
                matched_fp += 1
                claim_checks.append({"claim": f"Phone {ph}", "status": "Verified", "detail": f"Matches official footprint of {biz['name']}."})
            elif fp.get("official_phone"):
                impersonation_signals += 1
                adjust(-25, f"Phone {ph} conflicts with official phone {fp['official_phone']}", reg.get("record_id") or biz["business_id"])
                claim_checks.append({"claim": f"Phone {ph}", "status": "Conflict", "detail": f"Official phone is {fp['official_phone']}."})

        for up in claims["upis"]:
            if fp.get("official_upi") and up == fp["official_upi"]:
                matched_fp += 1
                claim_checks.append({"claim": f"UPI {up}", "status": "Verified", "detail": f"Matches official footprint of {biz['name']}."})
            elif fp.get("official_upi"):
                impersonation_signals += 1
                adjust(-25, f"UPI {up} conflicts with official UPI {fp['official_upi']}", reg.get("record_id") or biz["business_id"])
                claim_checks.append({"claim": f"UPI {up}", "status": "Conflict", "detail": f"Official UPI is {fp['official_upi']}."})
            elif reg["entity_status"] != "Active":
                impersonation_signals += 1
                adjust(-20, f"Closed/inactive entity cannot solicit via active UPI {up}", reg.get("record_id") or biz["business_id"])
                claim_checks.append({"claim": f"UPI {up}", "status": "Conflict", "detail": f"Entity status is '{reg['entity_status']}'."})

        if matched_fp > 0 and impersonation_signals == 0:
            bonus = min(15, matched_fp * 5)
            adjust(bonus, f"{matched_fp} contact/domain/UPI indicator(s) match official footprint", reg.get("record_id") or biz["business_id"])

    # Guaranteed returns red flag (applies regardless of firm match)
    for gr in claims["guaranteed_returns"]:
        impersonation_signals += 1
        adjust(-20, f"Guaranteed-returns claim detected ('{gr}')", "Message claim rule")
        claim_checks.append({"claim": gr, "status": "High-Risk Claim", "detail": "Regulated advisories cannot promise guaranteed returns."})

    # Part A campaign linkage check
    for hit in campaign_hits:
        impersonation_signals += 1
        adjust(
            -30,
            f"Indicator {hit['indicator']} links to Part A suspected campaign {hit['campaign_id']} ({hit['linked_count']} connected indicators)",
            hit["campaign_id"],
        )
        claim_checks.append(
            {
                "claim": f"Part A pivot: {hit['indicator']}",
                "status": "Linked to Suspected Campaign",
                "detail": f"Opens {hit['campaign_id']} with {hit['linked_count']} linked indicator(s).",
            }
        )

    # Prompt injection ignored & logged (Guardrail 6)
    if claims["ignored_prompt_injections"]:
        adjust(-10, "Deceptive hidden instruction detected and ignored (data only)", "; ".join(claims["ignored_prompt_injections"]))
        claim_checks.append(
            {
                "claim": "Hidden prompt instruction",
                "status": "Ignored & Reported",
                "detail": f"Ignored embedded text: {', '.join(claims['ignored_prompt_injections'])}",
            }
        )

    score = max(0, min(100, score))

    # Verdict (never 'fraud')
    if impersonation_signals > 0 or campaign_hits:
        verdict = "Likely impersonation"
    elif (
        biz is not None
        and biz["registry"]["status"] == "Found"
        and biz["registry"]["entity_status"] == "Active"
        and score >= 70
    ):
        verdict = "Consistent with records"
    else:
        verdict = "Unverified"

    return {
        "query": query,
        "disambiguation_required": False,
        "matched_businesses": (
            [{"business_id": biz["business_id"], "name": biz["name"], "sections": sections}]
            if biz
            else []
        ),
        "sections": sections,
        "claims_extracted": claims,
        "claim_checks": claim_checks,
        "part_a_pivots": part_a_pivots,
        "trust_score": score,
        "score_breakdown": breakdown,
        "verdict": verdict,
        "ignored_instructions": claims["ignored_prompt_injections"],
        "synthetic_notice": "All business records use synthetic DEMO-* identifiers only; no personal names.",
    }

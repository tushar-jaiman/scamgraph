"""Police-ready PDF and JSON case file generator."""
from __future__ import annotations

import hashlib
import io
import json
from datetime import datetime, timezone
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from scamgraph.disrupt import plan_disruption
from scamgraph.graph import ScamGraphIndex
from scamgraph.pivot import run_pivot

SCHEMA_VERSION = "1.0.0"


def _compute_evidence_sha256(
    evidence_ids: list[str], index: ScamGraphIndex
) -> str:
    ev_set = set(evidence_ids)
    matched_obs = [ob for ob in index.observations if ob["id"] in ev_set]
    matched_obs.sort(key=lambda x: x["id"])
    payload = json.dumps(matched_obs, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _build_takedown_drafts(
    campaign: dict[str, Any], disruption: dict[str, Any]
) -> list[dict[str, str]]:
    """Create unsent draft takedown notices to fictional .example contacts (Guardrail 8)."""
    members = campaign.get("members", {})
    domains = members.get("domain", [])[:8]
    upis = members.get("upi", [])[:5]
    phones = members.get("phone", [])[:5]
    channels = members.get("channel", [])[:5]
    ev_sample = ", ".join(campaign.get("evidence_ids", [])[:10])

    drafts: list[dict[str, str]] = []
    if upis:
        drafts.append(
            {
                "status": "DRAFT: human review required",
                "to": "nodal-abuse@fakepay.example",
                "agency": "Payment Provider (PSP / NPCI)",
                "subject": f"[DRAFT] Suspected Campaign {campaign['campaign_id']} — UPI Handle Review",
                "body": (
                    "DRAFT: human review required (NOT SENT).\n"
                    f"Reference: {campaign['campaign_id']} ({campaign['lure_type']})\n"
                    f"Indicators for review: {', '.join(upis)}\n"
                    f"Supporting observation IDs: {ev_sample}\n"
                    "Request: Temporarily freeze or review flagged synthetic payment handles pending cyber cell verification."
                ),
            }
        )
    if phones:
        drafts.append(
            {
                "status": "DRAFT: human review required",
                "to": "lea-nodal@demotelco.example",
                "agency": "Telecom Operator",
                "subject": f"[DRAFT] Suspected Campaign {campaign['campaign_id']} — Contact Number Review",
                "body": (
                    "DRAFT: human review required (NOT SENT).\n"
                    f"Reference: {campaign['campaign_id']} ({campaign['lure_type']})\n"
                    f"Numbers for review: {', '.join(phones)}\n"
                    f"Supporting observation IDs: {ev_sample}\n"
                    "Request: Verify KYC status and check for suspected automated bulk outreach."
                ),
            }
        )
    if domains:
        drafts.append(
            {
                "status": "DRAFT: human review required",
                "to": "abuse@demohost.example",
                "agency": "Hosting Provider / Registrar",
                "subject": f"[DRAFT] Suspected Campaign {campaign['campaign_id']} — Domain Suspension Review",
                "body": (
                    "DRAFT: human review required (NOT SENT).\n"
                    f"Reference: {campaign['campaign_id']} ({campaign['lure_type']})\n"
                    f"Domains for review (up to 8 shown): {', '.join(domains)}\n"
                    f"Supporting observation IDs: {ev_sample}\n"
                    "Request: Review listed .example domains for suspected impersonation. Do NOT suspend shared hosting IPs."
                ),
            }
        )
    if channels:
        drafts.append(
            {
                "status": "DRAFT: human review required",
                "to": "trust-safety@demomessenger.example",
                "agency": "Messaging Platform",
                "subject": f"[DRAFT] Suspected Campaign {campaign['campaign_id']} — Channel Review",
                "body": (
                    "DRAFT: human review required (NOT SENT).\n"
                    f"Reference: {campaign['campaign_id']} ({campaign['lure_type']})\n"
                    f"Channels for review: {', '.join(channels)}\n"
                    f"Supporting observation IDs: {ev_sample}\n"
                    "Request: Review listed messaging channels for suspected impersonation and payment solicitation."
                ),
            }
        )
    return drafts


def build_casefile_json(
    index: ScamGraphIndex,
    clustering: dict[str, Any],
    seed_or_campaign: str,
) -> dict[str, Any]:
    """Build complete structured case file JSON for a campaign ID or indicator seed."""
    campaigns = clustering.get("campaigns", [])
    campaign = next((c for c in campaigns if c["campaign_id"] == seed_or_campaign), None)
    pivot_res: dict[str, Any] | None = None

    if campaign is None:
        # Resolve indicator -> its campaign, or synthesize a focused case from pivot
        resolved, _ = index.resolve_seed(seed_or_campaign)
        if resolved:
            camp_id = clustering.get("assignments", {}).get(resolved, "")
            campaign = next((c for c in campaigns if c["campaign_id"] == camp_id), None)
            pivot_res = run_pivot(index, resolved)

    if campaign is None:
        if pivot_res is None or not pivot_res.get("found"):
            raise ValueError(f"Unknown campaign or indicator: {seed_or_campaign}")
        # Singleton or small unattributed cluster
        seed_val = pivot_res["seed"]
        members = [seed_val] + [x["indicator"] for x in pivot_res["links"]]
        ev_ids = sorted({eid for x in pivot_res["links"] for eid in x["evidence_ids"]})
        campaign = {
            "campaign_id": "UNATTRIBUTED-SEED",
            "name": f"Unattributed Seed Investigation ({seed_val})",
            "lure_type": "Unverified / Single Lead",
            "indicator_counts": {
                "domain": sum(1 for m in members if index.node_types.get(m) == "domain"),
                "upi": sum(1 for m in members if index.node_types.get(m) == "upi"),
                "phone": sum(1 for m in members if index.node_types.get(m) == "phone"),
                "channel": sum(1 for m in members if index.node_types.get(m) == "channel"),
                "total": len(members),
            },
            "reused_fingerprints": [],
            "first_seen": index.node_windows.get(seed_val, ("", ""))[0].isoformat() if seed_val in index.node_windows else "",
            "last_seen": index.node_windows.get(seed_val, ("", ""))[1].isoformat() if seed_val in index.node_windows else "",
            "rotation_waves": [],
            "cohesion_score": 0.0,
            "weakest_link": None,
            "evidence_ids": ev_ids,
            "members": {index.node_types.get(seed_val, "unknown"): [seed_val]},
            "all_members": members,
        }

    disruption = plan_disruption(index, campaign, max_targets=3)
    ev_ids = campaign.get("evidence_ids", [])
    ev_sha256 = _compute_evidence_sha256(ev_ids, index)

    # Pick representative seed for per-indicator confidence table
    members = campaign["all_members"]
    rep_seed = (
        campaign["members"].get("domain", [None])[0]
        or campaign["members"].get("channel", [None])[0]
        or members[0]
    )
    if pivot_res is None:
        pivot_res = run_pivot(index, rep_seed)

    link_map = {x["indicator"]: x for x in pivot_res.get("links", [])}
    weak_leads = pivot_res.get("weak_leads", [])

    indicator_rows: list[dict[str, Any]] = []
    for m in members:
        m_type = index.node_types.get(m, "unknown")
        if m == pivot_res.get("seed"):
            indicator_rows.append(
                {
                    "indicator": m,
                    "type": m_type,
                    "confidence": 1.0,
                    "band": "Seed / Anchor",
                    "reason": "Investigation anchor indicator.",
                    "evidence_ids": ev_ids[:5],
                }
            )
        elif m in link_map:
            lk = link_map[m]
            indicator_rows.append(
                {
                    "indicator": m,
                    "type": m_type,
                    "confidence": lk["confidence"],
                    "band": lk["band"],
                    "reason": lk["reason"],
                    "evidence_ids": lk["evidence_ids"][:8],
                }
            )
        else:
            # Connected in campaign graph beyond pivot depth or via another branch
            nbr_ev = []
            best_w = 0.55
            if m in index.graph:
                for nbr in index.graph.neighbors(m):
                    if nbr in members and index.graph[m][nbr]["weight"] >= 0.55:
                        best_w = max(best_w, float(index.graph[m][nbr]["weight"]))
                        nbr_ev.extend(index.graph[m][nbr].get("evidence_ids", []))
            indicator_rows.append(
                {
                    "indicator": m,
                    "type": m_type,
                    "confidence": round(best_w, 4),
                    "band": "Strong" if best_w >= 0.80 else "Probable",
                    "reason": f"Connected within {campaign['campaign_id']} cluster via >= 0.55 links.",
                    "evidence_ids": sorted(set(nbr_ev))[:8] or ev_ids[:3],
                }
            )

    counts = campaign["indicator_counts"]
    fps = ", ".join(f["fingerprint"] for f in campaign.get("reused_fingerprints", [])[:3]) or "payment/contact routes"
    waves = campaign.get("rotation_waves", [])
    what_4_sentences = [
        f"Suspected campaign {campaign['campaign_id']} ({campaign['lure_type']}) links {counts['total']} synthetic indicators ({counts['domain']} domains, {counts['upi']} UPI IDs, {counts['phone']} phones, {counts['channel']} channels).",
        f"Likely linked operations rotated across {max(1, len(waves))} wave(s) between {campaign['first_seen']} and {campaign['last_seen']}, reusing {fps}.",
        f"Infrastructure-only clues such as shared hosting IPs and popular registrars were discounted so legitimate sites remain excluded.",
        f"{disruption['headline']}",
    ]

    three_actions = []
    for act in disruption["actions"]:
        who_what = {
            "upi": f"Request temporary freeze/review of UPI handle {act['target']} (suspected Rs. collection route).",
            "phone": f"Request KYC/bulk-calling check on number {act['target']}.",
            "channel": f"Request abuse review of messaging channel {act['target']}.",
            "tracking_id": f"Flag analytics tag {act['target']} for abuse correlation.",
            "tls_cert": f"Flag dedicated certificate {act['target']} across host logs.",
            "ip": f"Review dedicated server {act['target']} (verified non-shared).",
        }.get(act["type"], f"Review indicator {act['target']}.")
        three_actions.append(
            {
                "rank": act["rank"],
                "who": act["agency"],
                "what": who_what,
                "indicators": [act["target"]],
                "urgency": act["urgency"],
                "impact": act["rationale"],
                "evidence_ids": act["evidence_ids"][:10],
            }
        )

    agency_matrix = [
        {
            "agency": "Payment Provider (UPI / PSP)",
            "targets": campaign["members"].get("upi", []),
            "action": "Freeze or place risk-hold on listed synthetic UPI IDs (note: do not block the entire @fakepay suffix).",
        },
        {
            "agency": "Telecom Operator",
            "targets": campaign["members"].get("phone", []),
            "action": "Verify subscriber status and suspend active outbound lines; check for number recycling.",
        },
        {
            "agency": "Registrar & Hosting Provider",
            "targets": campaign["members"].get("domain", [])[:15],
            "action": "Suspend listed .example impersonation domains; do NOT sinkhole shared multi-tenant hosting IPs.",
        },
        {
            "agency": "Messaging Platform",
            "targets": campaign["members"].get("channel", []),
            "action": "Review and restrict listed Telegram/WhatsApp channels promoting lure links and UPI drops.",
        },
        {
            "agency": "Police Cyber Cell",
            "targets": [campaign["campaign_id"]],
            "action": "Coordinate cross-agency preservation notices using evidence SHA-256 and listed observation IDs.",
        },
    ]

    limits = {
        "unverified_note": (
            "All links carry heuristic scores, not legal proof or statistical probabilities. "
            "No personal names, physical locations, or real subscriber identities are mapped."
        ),
        "weak_leads": [
            {
                "indicator": w["indicator"],
                "confidence": w["confidence"],
                "reason": w["reason"],
                "evidence_ids": w["evidence_ids"],
            }
            for w in weak_leads[:10]
        ],
        "not_checked": [
            "Live DNS, WHOIS, or internet lookups (strictly disabled by Guardrail 2)",
            "Real bank account holder / KYC / telecom CDR records",
            "Victim complaint amounts in Rs. or financial ledger reconciliation",
            "Shared hosting IPs, popular CDN certs, and shared kits intentionally excluded from takedown",
        ],
        "excluded_shared_infra": disruption["excluded_shared_infra"],
    }

    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "synthetic_notice": (
            "ALL DATA IS SYNTHETIC (.example domains, RFC 5737 TEST-NET IPs, +91-00000-NNNNN phones). "
            "Heuristic triage only; human review required."
        ),
        "evidence_sha256": ev_sha256,
        "campaign_id": campaign["campaign_id"],
        "campaign_name": campaign["name"],
        "lure_type": campaign["lure_type"],
        "page_1_summary": {
            "what_is_happening": what_4_sentences,
            "confidence": {
                "cohesion_score": campaign["cohesion_score"],
                "band": "Strong" if campaign["cohesion_score"] >= 0.80 else "Probable",
                "label": "Heuristic cluster cohesion score (not a probability)",
                "rests_on": campaign.get("reused_fingerprints", [])[:5],
                "weakest_link": campaign.get("weakest_link"),
            },
            "three_actions": three_actions,
        },
        "indicator_counts": counts,
        "indicators": indicator_rows,
        "timeline_waves": waves,
        "disruption_simulation": disruption,
        "agency_action_matrix": agency_matrix,
        "limits": limits,
        "takedown_drafts": _build_takedown_drafts(campaign, disruption),
        "evidence_ids": ev_ids,
    }


def build_casefile_pdf(case_json: dict[str, Any]) -> bytes:
    """Render a police-ready multi-page PDF case file using ReportLab."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=15 * mm,
        rightMargin=15 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
        title=f"ScamGraph Case File - {case_json['campaign_id']}",
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "SGTitle", parent=styles["Heading1"], fontSize=15, leading=18, textColor=colors.HexColor("#102A43")
    )
    h2_style = ParagraphStyle(
        "SGH2", parent=styles["Heading2"], fontSize=11, leading=14, textColor=colors.HexColor("#1D4E89"), spaceBefore=6, spaceAfter=3
    )
    body_style = ParagraphStyle("SGBody", parent=styles["BodyText"], fontSize=9, leading=12)
    cell_style = ParagraphStyle("SGCell", parent=styles["BodyText"], fontSize=8, leading=10, wordWrap="CJK")
    small_style = ParagraphStyle("SGSmall", parent=styles["BodyText"], fontSize=7.5, leading=9.5, textColor=colors.HexColor("#486581"))

    story: list[Any] = []
    p1 = case_json["page_1_summary"]

    # ==================== PAGE 1: 2-MINUTE EXECUTIVE SUMMARY ====================
    story.append(Paragraph(f"SCAMGRAPH CASE BRIEF: {case_json['campaign_name']}", title_style))
    story.append(
        Paragraph(
            f"<b>Case ID:</b> {case_json['campaign_id']} &nbsp;|&nbsp; "
            f"<b>Lure:</b> {case_json['lure_type']} &nbsp;|&nbsp; "
            f"<b>Evidence SHA-256:</b> {case_json['evidence_sha256'][:16]}...",
            small_style,
        )
    )
    story.append(Spacer(1, 5))

    story.append(Paragraph("1. What Is Happening (Plain-Language Summary)", h2_style))
    for idx_s, sent in enumerate(p1["what_is_happening"], start=1):
        story.append(Paragraph(f"{idx_s}. {sent}", body_style))
    story.append(Spacer(1, 5))

    conf = p1["confidence"]
    story.append(Paragraph("2. Confidence and Evidence Basis", h2_style))
    fps_txt = ", ".join(f"{x['fingerprint']} ({x['count']} links)" for x in conf.get("rests_on", [])) or "Direct payment/contact observations"
    story.append(
        Paragraph(
            f"<b>Cluster Cohesion:</b> {conf['cohesion_score']:.2f} ({conf['band']} — {conf['label']}).<br/>"
            f"<b>Primary Basis:</b> {fps_txt}.<br/>"
            f"<b>Total Linked Indicators:</b> {case_json['indicator_counts']['total']} "
            f"(Domains: {case_json['indicator_counts']['domain']}, UPIs: {case_json['indicator_counts']['upi']}, "
            f"Phones: {case_json['indicator_counts']['phone']}, Channels: {case_json['indicator_counts']['channel']}).",
            body_style,
        )
    )
    story.append(Spacer(1, 5))

    story.append(Paragraph("3. Top 3 Recommended Actions (Disruption Simulation)", h2_style))
    act_rows = [
        [
            Paragraph("<b>#</b>", cell_style),
            Paragraph("<b>Who</b>", cell_style),
            Paragraph("<b>What &amp; Target Indicator(s)</b>", cell_style),
            Paragraph("<b>Urgency</b>", cell_style),
            Paragraph("<b>Evidence IDs</b>", cell_style),
        ]
    ]
    for act in p1["three_actions"]:
        act_rows.append(
            [
                Paragraph(str(act["rank"]), cell_style),
                Paragraph(act["who"], cell_style),
                Paragraph(f"{act['what']} ({act['impact']})", cell_style),
                Paragraph(act["urgency"], cell_style),
                Paragraph(", ".join(act["evidence_ids"][:6]), cell_style),
            ]
        )
    if len(act_rows) == 1:
        act_rows.append(
            [
                Paragraph("-", cell_style),
                Paragraph("No external action", cell_style),
                Paragraph("Insufficient or shared-only evidence; monitor only.", cell_style),
                Paragraph("Low", cell_style),
                Paragraph("None", cell_style),
            ]
        )
    act_table = Table(act_rows, colWidths=[10 * mm, 36 * mm, 76 * mm, 24 * mm, 34 * mm])
    act_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E6EFF7")),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#BCCCDC")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("PADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(act_table)
    story.append(Spacer(1, 8))
    story.append(Paragraph(f"<b>NOTICE:</b> {case_json['synthetic_notice']}", small_style))
    story.append(PageBreak())

    # ==================== PAGE 2+: FULL CASE DETAILS ====================
    story.append(Paragraph("4. Linked Indicators, Heuristic Scores &amp; Evidence", h2_style))
    ind_rows = [
        [
            Paragraph("<b>Indicator</b>", cell_style),
            Paragraph("<b>Type</b>", cell_style),
            Paragraph("<b>Score / Band</b>", cell_style),
            Paragraph("<b>Reason</b>", cell_style),
            Paragraph("<b>Evidence IDs</b>", cell_style),
        ]
    ]
    for row in case_json["indicators"][:45]:
        ind_rows.append(
            [
                Paragraph(row["indicator"], cell_style),
                Paragraph(row["type"], cell_style),
                Paragraph(f"{row['confidence']:.2f} ({row['band']})", cell_style),
                Paragraph(row["reason"], cell_style),
                Paragraph(", ".join(row["evidence_ids"][:5]), cell_style),
            ]
        )
    ind_table = Table(ind_rows, colWidths=[46 * mm, 16 * mm, 26 * mm, 56 * mm, 36 * mm], repeatRows=1)
    ind_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E6EFF7")),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#BCCCDC")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("PADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    story.append(ind_table)
    if len(case_json["indicators"]) > 45:
        story.append(Paragraph(f"Showing first 45 of {len(case_json['indicators'])} indicators; full list is in the JSON export.", small_style))
    story.append(Spacer(1, 6))

    story.append(Paragraph("5. Timeline of Rotation Waves", h2_style))
    wave_rows = [
        [
            Paragraph("<b>Wave</b>", cell_style),
            Paragraph("<b>First Seen</b>", cell_style),
            Paragraph("<b>Last Seen</b>", cell_style),
            Paragraph("<b>Count</b>", cell_style),
            Paragraph("<b>Sample Indicators</b>", cell_style),
        ]
    ]
    for w in case_json.get("timeline_waves", []):
        wave_rows.append(
            [
                Paragraph(f"Wave {w['wave']}", cell_style),
                Paragraph(w["first_seen"], cell_style),
                Paragraph(w["last_seen"], cell_style),
                Paragraph(str(w["count"]), cell_style),
                Paragraph(", ".join(w["sample_indicators"]), cell_style),
            ]
        )
    if len(wave_rows) > 1:
        wt = Table(wave_rows, colWidths=[18 * mm, 24 * mm, 24 * mm, 16 * mm, 98 * mm], repeatRows=1)
        wt.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E6EFF7")),
                    ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#BCCCDC")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("PADDING", (0, 0), (-1, -1), 3),
                ]
            )
        )
        story.append(wt)
    story.append(Spacer(1, 6))

    story.append(Paragraph("6. Who Acts on What (Agency Action Matrix)", h2_style))
    ag_rows = [
        [
            Paragraph("<b>Agency</b>", cell_style),
            Paragraph("<b>Target Indicators</b>", cell_style),
            Paragraph("<b>Recommended Action</b>", cell_style),
        ]
    ]
    for ag in case_json["agency_action_matrix"]:
        t_str = ", ".join(ag["targets"][:8]) if ag["targets"] else "None observed"
        ag_rows.append(
            [
                Paragraph(ag["agency"], cell_style),
                Paragraph(t_str, cell_style),
                Paragraph(ag["action"], cell_style),
            ]
        )
    ag_table = Table(ag_rows, colWidths=[42 * mm, 64 * mm, 74 * mm], repeatRows=1)
    ag_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E6EFF7")),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#BCCCDC")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("PADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    story.append(ag_table)
    story.append(Spacer(1, 6))

    story.append(Paragraph("7. Limits, Unverified Leads &amp; What Was NOT Checked", h2_style))
    limits = case_json["limits"]
    story.append(Paragraph(limits["unverified_note"], body_style))
    story.append(Paragraph("<b>Not Checked:</b> " + "; ".join(limits["not_checked"]), body_style))
    if limits["weak_leads"]:
        wl_txt = "; ".join(f"{w['indicator']} ({w['confidence']:.2f})" for w in limits["weak_leads"])
        story.append(Paragraph(f"<b>Weak Leads (Unverified, Not Expanded):</b> {wl_txt}", body_style))
    if limits["excluded_shared_infra"]:
        ex_txt = "; ".join(f"{e['target']} ({e['reason']})" for e in limits["excluded_shared_infra"][:5])
        story.append(Paragraph(f"<b>Excluded Shared Infrastructure:</b> {ex_txt}", body_style))
    story.append(Spacer(1, 6))

    story.append(Paragraph("8. Draft Takedown Emails (DRAFT: human review required)", h2_style))
    for d in case_json["takedown_drafts"]:
        story.append(
            Paragraph(
                f"<b>{d['status']}</b> | <b>To:</b> {d['to']} | <b>Subject:</b> {d['subject']}<br/>"
                + d["body"].replace("\n", "<br/>"),
                small_style,
            )
        )
        story.append(Spacer(1, 4))

    story.append(Spacer(1, 4))
    story.append(
        Paragraph(
            f"<b>Synthetic Data Note:</b> {case_json['synthetic_notice']} "
            f"Schema v{case_json['schema_version']} | Evidence SHA-256: {case_json['evidence_sha256']}",
            small_style,
        )
    )

    doc.build(story)
    return buf.getvalue()

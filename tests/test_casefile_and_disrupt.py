"""Phase 4 tests: greedy disruption planner and PDF/JSON case file guardrails."""
from __future__ import annotations

import json
import re

from scamgraph.casefile import build_casefile_json, build_casefile_pdf
from scamgraph.cluster import cluster_campaigns
from scamgraph.disrupt import plan_disruption
from scamgraph.graph import ScamGraphIndex
from scamgraph.load import load_observations

BANNED_WORDS = ("fraud", "criminal", "guilty")


def test_disruption_planner_excludes_shared_infra() -> None:
    obs = load_observations()
    idx = ScamGraphIndex(obs)
    cl = cluster_campaigns(idx)
    c1 = cl["campaigns"][0]
    plan = plan_disruption(idx, c1, max_targets=3)
    assert len(plan["actions"]) >= 1
    assert "Simulation on this synthetic world" in plan["headline"]
    targets = {a["target"] for a in plan["actions"]}
    # Never recommend shared hosting IP, popular registrar, CDN cert, or popular analytics
    assert "198.51.100.10" not in targets
    assert "DemoReg-Global" not in targets
    assert "TRK-POPULAR-ANALYTICS" not in targets


def test_casefile_json_and_pdf_guardrails() -> None:
    obs = load_observations()
    idx = ScamGraphIndex(obs)
    cl = cluster_campaigns(idx)
    camp_id = cl["campaigns"][0]["campaign_id"]

    cf_json = build_casefile_json(idx, cl, camp_id)
    assert cf_json["schema_version"] == "1.0.0"
    assert len(cf_json["evidence_sha256"]) == 64
    assert len(cf_json["page_1_summary"]["what_is_happening"]) == 4
    assert len(cf_json["page_1_summary"]["three_actions"]) >= 1
    for draft in cf_json["takedown_drafts"]:
        assert draft["to"].endswith(".example")
        assert "DRAFT: human review required" in draft["status"]

    # Guardrail 5: zero banned words in JSON
    json_text = json.dumps(cf_json).lower()
    for word in BANNED_WORDS:
        assert word not in json_text, f"Banned word {word!r} found in casefile JSON"

    # Build PDF and verify valid PDF header, size, no rupee symbol, no banned words
    pdf_bytes = build_casefile_pdf(cf_json)
    assert pdf_bytes.startswith(b"%PDF-")
    assert len(pdf_bytes) > 2500
    assert "\u20b9".encode("utf-8") not in pdf_bytes
    # Check raw uncompressed/text markers and JSON match
    raw_latin = pdf_bytes.decode("latin-1", errors="ignore").lower()
    for word in BANNED_WORDS:
        assert not re.search(rf"\b{word}\b", raw_latin), f"Banned word {word!r} in PDF"

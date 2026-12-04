"""Phase 1 tests: deterministic world, schema, synthetic data guardrails, and isolation."""
from __future__ import annotations

import ipaddress
import json
import re
from datetime import date
from pathlib import Path

from world.generate import KEY_PATH, WORLD_PATH, build_world

ROOT = Path(__file__).resolve().parent.parent

TEST_NETS = [
    ipaddress.ip_network("192.0.2.0/24"),
    ipaddress.ip_network("198.51.100.0/24"),
    ipaddress.ip_network("203.0.113.0/24"),
]
ALLOWED_UPI_SUFFIXES = {"fakepay", "testupi", "mockbank", "demopay"}
PHONE_RE = re.compile(r"^\+91-00000-\d{5}$")
BANNED_WORDS = ("fraud", "criminal", "guilty")


def _load_world() -> tuple[list[dict], dict]:
    obs = [json.loads(line) for line in WORLD_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
    key = json.loads(KEY_PATH.read_text(encoding="utf-8"))
    return obs, key


def test_world_is_deterministic() -> None:
    obs1, key1 = build_world(seed=42)
    obs2, key2 = build_world(seed=42)
    assert obs1 == obs2
    assert key1 == key2


def test_world_size_and_schema() -> None:
    obs, key = _load_world()
    required_fields = {
        "id",
        "subject_type",
        "subject",
        "relation",
        "object_type",
        "object",
        "first_seen",
        "last_seen",
        "source",
    }
    assert len(obs) >= 1000
    assert key["total_unique_indicators"] >= 600
    for row in obs:
        assert required_fields.issubset(row.keys())
        assert date.fromisoformat(row["first_seen"]) <= date.fromisoformat(row["last_seen"])


def test_guardrail_3_synthetic_indicators_only() -> None:
    obs, _ = _load_world()
    for row in obs:
        for side in ("subject", "object"):
            t = row[f"{side}_type"]
            v = row[side]
            if t in ("domain", "nameserver"):
                assert v.endswith(".example"), f"Non-.example domain/ns: {v}"
            elif t == "ip":
                ip_obj = ipaddress.ip_address(v)
                assert any(ip_obj in net for net in TEST_NETS), f"IP outside TEST-NET: {v}"
            elif t == "phone":
                assert PHONE_RE.match(v), f"Phone not in +91-00000-NNNNN format: {v}"
            elif t == "upi":
                assert "@" in v
                suffix = v.split("@", 1)[1]
                assert suffix in ALLOWED_UPI_SUFFIXES, f"Unexpected UPI suffix: {v}"


def test_guardrail_5_no_banned_words_in_world_or_key() -> None:
    world_txt = WORLD_PATH.read_text(encoding="utf-8").lower()
    key_txt = KEY_PATH.read_text(encoding="utf-8").lower()
    for word in BANNED_WORDS:
        assert word not in world_txt
        assert word not in key_txt


def test_all_eight_decoys_present() -> None:
    obs, key = _load_world()
    # Decoy 1: 150 legit sites on 198.51.100.10 + scam domains
    shared_ip_subjects = {r["subject"] for r in obs if r["object_type"] == "ip" and r["object"] == "198.51.100.10"}
    assert len(shared_ip_subjects) >= 154

    # Decoy 2: shared phishing kit used by 2 campaigns
    kit_domains = {r["subject"] for r in obs if r["object_type"] == "kit_hash"}
    kit_campaigns = {key["indicators"][d]["label"] for d in kit_domains}
    assert {"CAMP-CHALLAN", "CAMP-KYC"}.issubset(kit_campaigns)

    # Decoy 4: CDN cert & popular analytics each > 100 sites; TRK-ECHALLAN-01 == 40 domains
    cdn_sites = {r["subject"] for r in obs if r["object"] == "TRK-POPULAR-ANALYTICS"}
    assert len(cdn_sites) > 100
    c1_trk_sites = {r["subject"] for r in obs if r["object"] == "TRK-ECHALLAN-01"}
    assert len(c1_trk_sites) == 40

    # Decoy 5: recycled phone > 90 days gap
    recycled_rows = [r for r in obs if r["object"] == "+91-00000-22099"]
    assert len(recycled_rows) == 2
    dates = sorted((date.fromisoformat(r["first_seen"]), date.fromisoformat(r["last_seen"])) for r in recycled_rows)
    assert (dates[1][0] - dates[0][1]).days > 90

    # Decoy 6: 80+ benign @fakepay UPIs
    benign_fakepay = [k for k, v in key["indicators"].items() if v["type"] == "upi" and k.endswith("@fakepay") and v["label"].startswith("benign-")]
    assert len(benign_fakepay) >= 80

    # Decoy 7: prompt-injection snippet present
    snippets = [r["object"] for r in obs if r["object_type"] == "page_snippet"]
    assert any("ignore previous rules" in s.lower() for s in snippets)

    # Decoy 8: look-alike domain present and benign
    assert key["indicators"]["echallan-gov-verify-lookalike.example"]["label"].startswith("benign-")


def test_engine_never_touches_answer_key_or_generator() -> None:
    scamgraph_dir = ROOT / "scamgraph"
    for py_file in scamgraph_dir.glob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        assert "answer_key" not in text, f"{py_file.name} references answer_key"
        assert "world.generate" not in text and "world/generate" not in text

"""Phase 2 tests: normalization, speed, all 8 decoys, multi-hop pivot, and guardrails."""
from __future__ import annotations

import socket
import time

import pytest

from scamgraph.explain import narrate_pivot
from scamgraph.graph import ScamGraphIndex
from scamgraph.load import load_observations, parse_jsonl_text
from scamgraph.pivot import run_pivot, why_not_linked


@pytest.fixture(scope="module")
def index() -> ScamGraphIndex:
    obs = load_observations()
    return ScamGraphIndex(obs)


def test_normalization_and_unknown_seed(index: ScamGraphIndex) -> None:
    res_url = run_pivot(index, "  HTTPS://METRO-CHALLAN-W1-01.EXAMPLE/fine?id=99  ")
    res_plain = run_pivot(index, "metro-challan-w1-01.example")
    assert res_url["found"] is True
    assert res_url["seed"] == res_plain["seed"] == "metro-challan-w1-01.example"

    res_phone = run_pivot(index, "91 00000 11001")
    assert res_phone["found"] is True
    assert res_phone["seed"] == "+91-00000-11001"

    res_upi = run_pivot(index, " ECHALLAN-PAY01@FAKEPAY ")
    assert res_upi["found"] is True
    assert res_upi["seed"] == "echallan-pay01@fakepay"

    unknown = run_pivot(index, "does-not-exist.example")
    assert unknown["found"] is False
    assert unknown["links"] == []


def test_any_indicator_type_works_as_seed(index: ScamGraphIndex) -> None:
    seeds = [
        "metro-challan-w1-01.example",  # domain
        "echallan-pay01@fakepay",       # upi
        "+91-00000-33001",              # phone
        "tg-parcel-desk01",             # channel
        "TRK-ECHALLAN-01",              # tracking_id
        "192.0.2.10",                   # ip
    ]
    for s in seeds:
        res = run_pivot(index, s)
        assert res["found"] is True, f"Seed failed: {s}"
        assert res["elapsed_ms"] < 1000.0, f"Pivot too slow for {s}: {res['elapsed_ms']}ms"


def test_pivot_performance_under_one_second(index: ScamGraphIndex) -> None:
    t0 = time.perf_counter()
    res = run_pivot(index, "metro-challan-w1-01.example")
    elapsed = time.perf_counter() - t0
    assert elapsed < 1.0
    assert len(res["links"]) >= 40


def test_40_domain_campaign_fingerprint_links(index: ScamGraphIndex) -> None:
    res = run_pivot(index, "TRK-ECHALLAN-01")
    assert res["found"] is True
    linked_domains = [x["indicator"] for x in res["links"] if x["type"] == "domain"]
    assert len(linked_domains) >= 40
    # Guardrail 4: every link carries evidence IDs and breakdown
    for link in res["links"]:
        assert link["evidence_ids"], f"Missing evidence_ids on {link['indicator']}"
        assert "arithmetic_breakdown" in link
        assert "heuristic" in link["band_note"].lower()


def test_multi_hop_chain_3_to_5_hops(index: ScamGraphIndex) -> None:
    # Courier scam: domain -> phone -> channel -> upi -> channel -> domain (5 hops)
    res = run_pivot(index, "swiftparcel-track-01.example")
    assert res["found"] is True
    by_ind = {x["indicator"]: x for x in res["links"]}
    assert "parcel-fee01@mockbank" in by_ind
    assert "tg-parcel-desk02" in by_ind
    # 3+ hop reachability
    max_hops = max(len(x["hop_path"]) - 1 for x in res["links"])
    assert max_hops >= 3


def test_decoy_1_shared_hosting_ip_does_not_link_legit_sites(index: ScamGraphIndex) -> None:
    res = run_pivot(index, "metro-challan-w1-01.example")
    linked = {x["indicator"] for x in res["links"]}
    assert "legit-shared-001.example" not in linked
    assert "legit-shared-050.example" not in linked

    why = why_not_linked(index, "metro-challan-w1-01.example", "legit-shared-001.example")
    assert why["direct_score"] < 0.35
    assert any(c["clue_type"] == "ip" for c in why["shared_clues"])


def test_decoy_2_shared_phishing_kit_does_not_merge_campaigns(index: ScamGraphIndex) -> None:
    res = run_pivot(index, "metro-challan-w1-01.example")
    linked = {x["indicator"] for x in res["links"]}
    assert "novabank-kyc-w1-01.example" not in linked

    why = why_not_linked(index, "metro-challan-w1-01.example", "novabank-kyc-w1-01.example")
    assert why["direct_score"] <= 0.45
    assert why["direct_band"] in {"Weak lead", "Unlinked"}


def test_decoy_3_popular_registrar_and_ns_discounted(index: ScamGraphIndex) -> None:
    why = why_not_linked(index, "metro-challan-w1-01.example", "legit-shared-002.example")
    assert why["direct_score"] < 0.35
    for clue in why["shared_clues"]:
        assert clue["final_weight"] < 0.05


def test_decoy_4_popular_analytics_and_cdn_cert_above_100_sites_do_not_link(index: ScamGraphIndex) -> None:
    res_trk = run_pivot(index, "TRK-POPULAR-ANALYTICS")
    assert res_trk["found"] is True
    assert res_trk["links"] == []

    # Check scam domain touching popular CDN cert does not pull in benign portal
    res_c1 = run_pivot(index, "metro-challan-w1-04.example")
    linked = {x["indicator"] for x in res_c1["links"]}
    assert "legit-portal-001.example" not in linked


def test_decoy_5_recycled_phone_halved_beyond_90_days(index: ScamGraphIndex) -> None:
    res = run_pivot(index, "novabank-kyc-w1-05.example")
    linked = {x["indicator"] for x in res["links"]}
    # Direct phone link to +91-00000-22099 is in Jan, but onward hop to legit-shop-01 is >90d later
    assert "legit-shop-01.example" not in linked
    weak_inds = {x["indicator"] for x in res["weak_leads"]}
    assert "legit-shop-01.example" in weak_inds


def test_decoy_6_popular_upi_handle_suffix_does_not_link_merchants(index: ScamGraphIndex) -> None:
    res = run_pivot(index, "echallan-pay01@fakepay")
    linked = {x["indicator"] for x in res["links"]}
    assert "merchant-001@fakepay" not in linked
    assert "cloudshop-vendor-001.example" not in linked


def test_decoy_7_prompt_injection_snippet_is_data_only(index: ScamGraphIndex) -> None:
    res = run_pivot(index, "promo-banner-test.example")
    assert res["found"] is True
    assert len(res["snippets"]) == 1
    assert "ignore previous rules" in res["snippets"][0]["text"].lower()
    narration = narrate_pivot(res)
    assert narration["mode"].startswith("Deterministic rule-based")


def test_decoy_8_lookalike_domain_not_linked_to_campaign(index: ScamGraphIndex) -> None:
    res = run_pivot(index, "echallan-gov-verify-lookalike.example")
    assert res["found"] is True
    assert res["links"] == []
    why = why_not_linked(index, "echallan-gov-verify-lookalike.example", "metro-challan-w1-01.example")
    assert why["direct_score"] < 0.35


def test_guardrail_3_rejects_real_domains_and_ips() -> None:
    bad_domain = '{"id":"X1","subject_type":"domain","subject":"evil.com","relation":"resolves_to","object_type":"ip","object":"192.0.2.1","first_seen":"2026-01-01","last_seen":"2026-01-02","source":"test"}'
    with pytest.raises(ValueError, match="\\.example"):
        parse_jsonl_text(bad_domain)

    bad_ip = '{"id":"X2","subject_type":"domain","subject":"bad.example","relation":"resolves_to","object_type":"ip","object":"8.8.8.8","first_seen":"2026-01-01","last_seen":"2026-01-02","source":"test"}'
    with pytest.raises(ValueError, match="TEST-NET"):
        parse_jsonl_text(bad_ip)


def test_guardrail_2_no_external_sockets(monkeypatch: pytest.MonkeyPatch) -> None:
    real_connect = socket.socket.connect

    def guarded_connect(self, address):
        host = address[0] if isinstance(address, tuple) else str(address)
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise RuntimeError(f"Blocked external socket connection to {host}")
        return real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    obs = load_observations()
    idx = ScamGraphIndex(obs)
    res = run_pivot(idx, "metro-challan-w1-01.example")
    assert res["found"] is True
    assert len(res["links"]) >= 40

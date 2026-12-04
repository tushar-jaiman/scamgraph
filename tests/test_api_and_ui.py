"""Phase 5 tests: FastAPI endpoints, live upload validation, offline UI, and guardrails."""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from scamgraph.api import app

ROOT = Path(__file__).resolve().parent.parent
client = TestClient(app)


def test_api_health_and_static_ui() -> None:
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["observations"] >= 1000
    assert body["campaigns"] >= 4

    html = client.get("/")
    assert html.status_code == 200
    assert "/vendor/cytoscape.min.js" in html.text
    assert "http://" not in html.text and "https://" not in html.text

    js_vendor = client.get("/vendor/cytoscape.min.js")
    assert js_vendor.status_code == 200
    assert len(js_vendor.content) > 100_000


def test_web_assets_guardrails_no_cdns_or_banned_words() -> None:
    web_dir = ROOT / "web"
    for fname in ("index.html", "app.js", "styles.css"):
        txt = (web_dir / fname).read_text(encoding="utf-8").lower()
        assert "https://" not in txt and "http://" not in txt, f"External URL in {fname}"
        assert "innerhtml" not in txt, f"Unsafe DOM injection found in {fname}"
        for bad in ("fraud", "criminal", "guilty"):
            assert bad not in txt, f"Banned word {bad!r} in {fname}"


def test_readonly_ui_api_extensions() -> None:
    p = client.get("/api/pivot", params={"q": "metro-challan-w1-01.example"}).json()
    assert "summary" in p
    assert p["summary"]["connected_count"] >= 40
    assert "node_degrees" in p
    assert len(p["hub_infra_not_expanded"]) >= 1

    nb = client.get("/api/neighbors", params={"q": "metro-challan-w1-01.example"}).json()
    assert nb["found"] is True
    assert len(nb["neighbors"]) >= 10

    wg = client.get("/api/world-graph", params={"limit": 600}).json()
    assert wg["total_nodes"] >= 500
    assert wg["total_edges"] >= 100

    camps = client.get("/api/campaigns").json()["campaigns"]
    dis = client.get(f"/api/disrupt/{camps[0]['campaign_id']}").json()
    assert len(dis["affected_indicators"]) >= 1


def test_api_pivot_whynot_disrupt_casefile_and_scores() -> None:
    p = client.get("/api/pivot", params={"q": "metro-challan-w1-01.example"})
    assert p.status_code == 200
    pd = p.json()
    assert pd["found"] is True
    assert len(pd["links"]) >= 40
    assert pd["narration"]["steps"]

    unk = client.get("/api/pivot", params={"q": "nonexistent-node.example"})
    assert unk.status_code == 200
    assert unk.json()["found"] is False

    wn = client.get(
        "/api/why-not",
        params={"a": "metro-challan-w1-01.example", "b": "legit-shared-001.example"},
    )
    assert wn.status_code == 200
    assert wn.json()["direct_score"] < 0.35

    camps = client.get("/api/campaigns").json()["campaigns"]
    cid = camps[0]["campaign_id"]
    dis = client.get(f"/api/disrupt/{cid}")
    assert dis.status_code == 200
    assert len(dis.json()["actions"]) >= 1

    cf_json = client.get(f"/api/casefile/{cid}.json")
    assert cf_json.status_code == 200
    assert cf_json.json()["campaign_id"] == cid

    cf_pdf = client.get(f"/api/casefile/{cid}.pdf")
    assert cf_pdf.status_code == 200
    assert cf_pdf.content.startswith(b"%PDF-")

    sc = client.get("/api/scores")
    assert sc.status_code == 200
    assert sc.json()["main"]["campaign_f1"] >= 0.90


def test_api_upload_validates_guardrails_and_updates_live() -> None:
    bad_jsonl = (
        '{"id":"OBS-BAD-1","subject_type":"domain","subject":"real-domain.com",'
        '"relation":"resolves_to","object_type":"ip","object":"192.0.2.50",'
        '"first_seen":"2026-04-01","last_seen":"2026-04-02","source":"upload"}\n'
    )
    r_bad = client.post(
        "/api/upload",
        files={"file": ("bad.jsonl", bad_jsonl.encode("utf-8"), "text/plain")},
    )
    assert r_bad.status_code == 400
    assert "Guardrail" in r_bad.json()["detail"]

    good_jsonl = (
        '{"id":"OBS-UP-9001","subject_type":"domain","subject":"live-upload-test.example",'
        '"relation":"uses_tracking_id","object_type":"tracking_id","object":"TRK-ECHALLAN-01",'
        '"first_seen":"2026-04-01","last_seen":"2026-04-05","source":"upload"}\n'
    )
    try:
        r_ok = client.post(
            "/api/upload",
            files={"file": ("good.jsonl", good_jsonl.encode("utf-8"), "text/plain")},
        )
        assert r_ok.status_code == 200
        body = r_ok.json()
        assert body["added_observations"] == 1
        assert "live-upload-test.example" in body["new_indicators_sample"]

        p_new = client.get("/api/pivot", params={"q": "live-upload-test.example"}).json()
        assert p_new["found"] is True
        assert len(p_new["links"]) >= 39
    finally:
        client.post("/api/reset")

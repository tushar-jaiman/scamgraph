"""FastAPI backend for ScamGraph."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from pydantic import BaseModel

from scamgraph.casefile import build_casefile_json, build_casefile_pdf
from scamgraph.cluster import cluster_campaigns
from scamgraph.disrupt import plan_disruption
from scamgraph.explain import narrate_pivot
from scamgraph.graph import ScamGraphIndex
from scamgraph.kundli import analyze_business_kundli, load_businesses
from scamgraph.load import load_observations, parse_jsonl_text
from scamgraph.pivot import run_pivot, why_not_linked

ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "web"


class AppState:
    def __init__(self) -> None:
        self.observations: list[dict[str, Any]] = []
        self.businesses: list[dict[str, Any]] = []
        self.index: ScamGraphIndex | None = None
        self.clustering: dict[str, Any] = {}
        self.eval_cache: dict[str, Any] | None = None
        self.reset()

    def reset(self) -> None:
        self.observations = load_observations()
        self.businesses = load_businesses()
        self._rebuild()

    def _rebuild(self) -> None:
        self.index = ScamGraphIndex(self.observations)
        self.clustering = cluster_campaigns(self.index)
        self.eval_cache = None

    def add_observations(self, new_rows: list[dict[str, Any]]) -> dict[str, Any]:
        assert self.index is not None
        before_obs = len(self.observations)
        before_nodes = set(self.index.node_types.keys())
        before_camps = {
            c["campaign_id"]: c["indicator_counts"]["total"]
            for c in self.clustering.get("campaigns", [])
        }

        existing_ids = {ob["id"] for ob in self.observations}
        added = []
        skipped_dup = 0
        for row in new_rows:
            if row["id"] in existing_ids:
                skipped_dup += 1
                continue
            existing_ids.add(row["id"])
            self.observations.append(row)
            added.append(row)

        if added:
            self._rebuild()

        after_nodes = set(self.index.node_types.keys())
        after_camps = {
            c["campaign_id"]: c["indicator_counts"]["total"]
            for c in self.clustering.get("campaigns", [])
        }
        new_indicators = sorted(after_nodes - before_nodes)
        return {
            "added_observations": len(added),
            "skipped_duplicate_ids": skipped_dup,
            "total_observations": len(self.observations),
            "before_observations": before_obs,
            "new_indicators_count": len(new_indicators),
            "new_indicators_sample": new_indicators[:20],
            "campaigns_before": before_camps,
            "campaigns_after": after_camps,
        }


state = AppState()
app = FastAPI(title="ScamGraph", version="0.1.0")


@app.get("/api/health")
def api_health() -> dict[str, Any]:
    assert state.index is not None
    return {
        "status": "ok",
        "observations": len(state.observations),
        "indicators": len(state.index.node_types),
        "campaigns": len(state.clustering.get("campaigns", [])),
        "synthetic_only": True,
    }


@app.get("/api/pivot")
def api_pivot(q: str = Query(..., min_length=1)) -> dict[str, Any]:
    assert state.index is not None
    pivot_res = run_pivot(state.index, q)
    narration = narrate_pivot(pivot_res)
    assignments = state.clustering.get("assignments", {})

    if pivot_res["found"]:
        seed = pivot_res["seed"]
        pivot_res["seed_campaign"] = assignments.get(seed, "Unattributed")
        for lk in pivot_res["links"]:
            lk["campaign"] = assignments.get(lk["indicator"], "Unattributed")
        for wl in pivot_res["weak_leads"]:
            wl["campaign"] = assignments.get(wl["indicator"], "Unattributed")
    return {**pivot_res, "narration": narration}


@app.get("/api/campaigns")
def api_campaigns() -> dict[str, Any]:
    campaigns = []
    for c in state.clustering.get("campaigns", []):
        # Trim all_members list slightly or keep full? Keep full for UI graph focus
        campaigns.append(c)
    return {
        "campaigns": campaigns,
        "unattributed_count": state.clustering.get("unattributed_count", 0),
        "unattributed_sample": state.clustering.get("unattributed_sample", []),
    }


@app.get("/api/why-not")
def api_why_not(a: str = Query(..., min_length=1), b: str = Query(..., min_length=1)) -> dict[str, Any]:
    assert state.index is not None
    return why_not_linked(state.index, a, b)


@app.get("/api/disrupt/{campaign_id}")
def api_disrupt(campaign_id: str) -> dict[str, Any]:
    assert state.index is not None
    camp = next(
        (c for c in state.clustering.get("campaigns", []) if c["campaign_id"] == campaign_id),
        None,
    )
    if camp is None:
        raise HTTPException(status_code=404, detail=f"Campaign {campaign_id!r} not found")
    return plan_disruption(state.index, camp, max_targets=3)


@app.get("/api/casefile/{target}.json")
def api_casefile_json(target: str) -> Response:
    assert state.index is not None
    try:
        cf = build_casefile_json(state.index, state.clustering, target)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return JSONResponse(
        content=cf,
        headers={
            "Content-Disposition": f'attachment; filename="scamgraph-{cf["campaign_id"]}.json"'
        },
    )


@app.get("/api/casefile/{target}.pdf")
def api_casefile_pdf(target: str) -> Response:
    assert state.index is not None
    try:
        cf = build_casefile_json(state.index, state.clustering, target)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    pdf_bytes = build_casefile_pdf(cf)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="scamgraph-{cf["campaign_id"]}.pdf"'
        },
    )


@app.post("/api/upload")
async def api_upload(file: UploadFile = File(...)) -> dict[str, Any]:
    raw_bytes = await file.read()
    try:
        text = raw_bytes.decode("utf-8")
        rows = parse_jsonl_text(text)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Guardrail validation failed: {exc}") from exc
    if not rows:
        raise HTTPException(status_code=400, detail="Uploaded JSONL file contained no observations.")
    diff = state.add_observations(rows)
    return {"status": "ok", **diff}


@app.post("/api/reset")
def api_reset() -> dict[str, Any]:
    state.reset()
    return {"status": "reset", "observations": len(state.observations)}


@app.get("/api/scores")
def api_scores(held_out: bool = False) -> dict[str, Any]:
    # Delegate evaluation exclusively to evaluate.py.
    from evaluate import run_evaluation

    if state.eval_cache is None or (held_out and not state.eval_cache.get("held_out")):
        state.eval_cache = run_evaluation(
            observations=state.observations, include_held_out=held_out
        )
    return state.eval_cache


class KundliRequest(BaseModel):
    q: str


@app.get("/api/kundli")
def api_kundli_get(q: str = Query(..., min_length=1)) -> dict[str, Any]:
    assert state.index is not None
    return analyze_business_kundli(q, state.index, state.clustering, state.businesses)


@app.post("/api/kundli")
def api_kundli_post(req: KundliRequest) -> dict[str, Any]:
    assert state.index is not None
    if not req.q.strip():
        raise HTTPException(status_code=400, detail="Query cannot be empty.")
    return analyze_business_kundli(req.q, state.index, state.clustering, state.businesses)


@app.get("/")
def serve_index() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


if WEB_DIR.exists():
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")

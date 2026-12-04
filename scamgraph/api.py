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
from scamgraph.score import SCORING_CONFIG, get_band, score_clue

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


def _collect_hub_infra(index: ScamGraphIndex, nodes: list[str], limit: int = 8) -> list[dict[str, Any]]:
    """Collect shared/hub attributes attached to given nodes that were NOT expanded."""
    hubs: dict[tuple[str, str], dict[str, Any]] = {}
    link_min = SCORING_CONFIG["traversal"]["link_threshold"]
    for n in nodes:
        for (a_type, a_val), rec in index.node_attrs.get(n, {}).items():
            deg = index.attribute_degree(a_type, a_val)
            sc = score_clue(a_type, deg)
            w = sc["final_weight"]
            if a_type == "kit_hash":
                w = min(w, SCORING_CONFIG["caps"]["code_only"])
            elif a_type in SCORING_CONFIG["rarity_thresholds"]["infrastructure_types"]:
                w = min(w, SCORING_CONFIG["caps"]["infrastructure_only"])
            # Hub or discounted infra/code not expanded (>= 2 sites and < 0.55)
            if deg >= 2 and w < link_min:
                key = (a_type, a_val)
                if key not in hubs:
                    hubs[key] = {
                        "id": a_val,
                        "type": a_type,
                        "attached_to": n,
                        "degree": deg,
                        "score": round(w, 4),
                        "band": get_band(w),
                        "reason": (
                            f"Shared {a_type} across {deg} site(s); score {w:.3f} "
                            f"({'; '.join(sc['reasons'])}) < {link_min:.2f}, so not expanded."
                        ),
                        "evidence_ids": rec["obs_ids"][:6],
                    }
    ranked = sorted(hubs.values(), key=lambda x: (-x["degree"], x["id"]))
    return ranked[:limit]


@app.get("/api/pivot")
def api_pivot(q: str = Query(..., min_length=1)) -> dict[str, Any]:
    assert state.index is not None
    pivot_res = run_pivot(state.index, q)
    narration = narrate_pivot(pivot_res)
    assignments = state.clustering.get("assignments", {})
    camp_map = {c["campaign_id"]: c for c in state.clustering.get("campaigns", [])}

    if pivot_res["found"]:
        seed = pivot_res["seed"]
        seed_camp = assignments.get(seed, "Unattributed")
        pivot_res["seed_campaign"] = seed_camp
        node_degrees: dict[str, int] = {
            seed: state.index.graph.degree(seed) if seed in state.index.graph else 0
        }
        counts = {"domain": 0, "upi": 0, "phone": 0, "channel": 0}
        if pivot_res["seed_type"] in counts:
            counts[pivot_res["seed_type"]] += 1

        all_wins = []
        if seed in state.index.node_windows:
            all_wins.append(state.index.node_windows[seed])

        for lk in pivot_res["links"]:
            ind = lk["indicator"]
            lk["campaign"] = assignments.get(ind, "Unattributed")
            node_degrees[ind] = state.index.graph.degree(ind) if ind in state.index.graph else 1
            if lk["type"] in counts:
                counts[lk["type"]] += 1
            if ind in state.index.node_windows:
                all_wins.append(state.index.node_windows[ind])

        for wl in pivot_res["weak_leads"]:
            ind = wl["indicator"]
            wl["campaign"] = assignments.get(ind, "Unattributed")
            node_degrees[ind] = state.index.graph.degree(ind) if ind in state.index.graph else 1

        camp_obj = camp_map.get(seed_camp)
        seed_win = state.index.node_windows.get(seed)
        first_seen = (
            camp_obj["first_seen"]
            if camp_obj
            else (min(w[0] for w in all_wins).isoformat() if all_wins else "")
        )
        last_seen = (
            camp_obj["last_seen"]
            if camp_obj
            else (max(w[1] for w in all_wins).isoformat() if all_wins else "")
        )
        top_conf = (
            camp_obj["cohesion_score"]
            if camp_obj
            else (pivot_res["links"][0]["confidence"] if pivot_res["links"] else 0.0)
        )
        pivot_res["node_degrees"] = node_degrees
        pivot_res["hub_infra_not_expanded"] = _collect_hub_infra(
            state.index, [seed] + [x["indicator"] for x in pivot_res["links"][:15]]
        )
        pivot_res["summary"] = {
            "connected_count": len(pivot_res["links"]),
            "weak_count": len(pivot_res["weak_leads"]),
            "campaign_id": seed_camp if seed_camp.startswith("CAMP-") else "Unattributed",
            "campaign_name": camp_obj["name"] if camp_obj else "Unattributed / Isolated Lead",
            "lure_type": camp_obj["lure_type"] if camp_obj else "Unverified",
            "confidence_score": top_conf,
            "confidence_band": get_band(top_conf) if top_conf > 0 else "Unlinked",
            "counts": counts,
            "active_dates": {"first_seen": first_seen, "last_seen": last_seen},
            "seed_dates": {
                "first_seen": seed_win[0].isoformat() if seed_win else "",
                "last_seen": seed_win[1].isoformat() if seed_win else "",
            },
        }
    return {**pivot_res, "narration": narration}


@app.get("/api/neighbors")
def api_neighbors(q: str = Query(..., min_length=1)) -> dict[str, Any]:
    """Read-only 1-hop neighbor expansion for double-clicking a graph node."""
    assert state.index is not None
    node, n_type = state.index.resolve_seed(q)
    if node is None:
        return {"found": False, "query": q, "neighbors": [], "hub_infra_not_expanded": []}
    assignments = state.clustering.get("assignments", {})
    neighbors: list[dict[str, Any]] = []
    if node in state.index.graph:
        for nbr in state.index.graph.neighbors(node):
            ed = state.index.graph[node][nbr]
            w = float(ed["weight"])
            if w < SCORING_CONFIG["traversal"]["weak_threshold"]:
                continue
            neighbors.append(
                {
                    "indicator": nbr,
                    "type": state.index.node_types.get(nbr, "unknown"),
                    "campaign": assignments.get(nbr, "Unattributed"),
                    "degree": state.index.graph.degree(nbr),
                    "confidence": round(w, 4),
                    "band": ed["band"],
                    "reason": f"{node} <-> {nbr} (w={w:.2f})",
                    "evidence_ids": ed.get("evidence_ids", [])[:10],
                    "family_scores": ed.get("family_scores", {}),
                    "breakdown": {
                        "family_scores": ed.get("family_scores", {}),
                        "cap_applied": ed.get("breakdown", {}).get("cap_applied"),
                        "clues": ed.get("breakdown", {}).get("clues", [])[:4],
                    },
                }
            )
    neighbors.sort(key=lambda x: (-x["confidence"], x["indicator"]))
    return {
        "found": True,
        "node": node,
        "type": n_type,
        "degree": state.index.graph.degree(node) if node in state.index.graph else 0,
        "neighbors": neighbors[:60],
        "hub_infra_not_expanded": _collect_hub_infra(state.index, [node], limit=4),
    }


@app.get("/api/world-graph")
def api_world_graph(limit: int = Query(600, ge=50, le=700)) -> dict[str, Any]:
    """Read-only overview of primary nodes (>=0.55 edges) for 600-node stress & overview mode."""
    assert state.index is not None
    assignments = state.clustering.get("assignments", {})
    g = state.index.graph
    nodes_list = sorted(
        g.nodes(),
        key=lambda n: (-g.degree(n), n),
    )[:limit]
    node_set = set(nodes_list)
    nodes = [
        {
            "id": n,
            "type": state.index.node_types.get(n, "unknown"),
            "campaign": assignments.get(n, "Unattributed"),
            "degree": g.degree(n),
        }
        for n in nodes_list
    ]
    edges = []
    for u, v, d in g.edges(data=True):
        if u in node_set and v in node_set and d["weight"] >= SCORING_CONFIG["traversal"]["link_threshold"]:
            edges.append(
                {
                    "source": u,
                    "target": v,
                    "confidence": round(float(d["weight"]), 4),
                    "band": d["band"],
                    "evidence_ids": d.get("evidence_ids", [])[:6],
                }
            )
    return {"nodes": nodes, "edges": edges, "total_nodes": len(nodes), "total_edges": len(edges)}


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
    res = plan_disruption(state.index, camp, max_targets=3)
    # Read-only UI field: exact node IDs affected by the ranked targets
    members = set(camp.get("all_members", []))
    affected_nodes: set[str] = set()
    for act in res.get("actions", []):
        t = act["target"]
        affected_nodes.add(t)
        if act["type"] in {"upi", "phone", "channel"} and t in state.index.graph:
            for nbr in state.index.graph.neighbors(t):
                if nbr in members and state.index.graph[t][nbr]["weight"] >= 0.55:
                    affected_nodes.add(nbr)
        else:
            for m in state.index.attr_nodes.get((act["type"], t), set()):
                if m in members:
                    affected_nodes.add(m)
    res["affected_indicators"] = sorted(affected_nodes)
    res["seed_hint"] = (camp.get("members", {}).get("domain", [None])[0]) or camp["all_members"][0]
    return res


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

"""Indicator graph builder from validated observations."""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any

import networkx as nx

from scamgraph.load import PRIMARY_TYPES, normalize_indicator
from scamgraph.score import SCORING_CONFIG, combine_clues, score_clue


def _merge_window(
    existing: tuple[date, date] | None, new_w: tuple[date, date]
) -> tuple[date, date]:
    if existing is None:
        return new_w
    return (min(existing[0], new_w[0]), max(existing[1], new_w[1]))


class ScamGraphIndex:
    """In-memory graph index over observations for fast pivoting and clustering."""

    def __init__(
        self,
        observations: list[dict[str, Any]],
        *,
        enabled_families: set[str] | None = None,
        apply_rarity_and_caps: bool = True,
    ) -> None:
        self.observations = observations
        self.enabled_families = enabled_families
        self.apply_rarity_and_caps = apply_rarity_and_caps

        self.node_types: dict[str, str] = {}
        self.node_windows: dict[str, tuple[date, date]] = {}
        self.node_snippets: dict[str, list[dict[str, str]]] = defaultdict(list)

        self.node_attrs: dict[str, dict[tuple[str, str], dict[str, Any]]] = defaultdict(dict)
        self.attr_nodes: dict[tuple[str, str], set[str]] = defaultdict(set)
        self.direct_links: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)

        self.graph = nx.Graph()
        self._build()

    def _register_node(self, ind_type: str, val: str, win: tuple[date, date]) -> None:
        self.node_types[val] = ind_type
        self.node_windows[val] = _merge_window(self.node_windows.get(val), win)

    def _add_attr(
        self,
        primary_val: str,
        attr_type: str,
        attr_val: str,
        win: tuple[date, date],
        obs_id: str,
    ) -> None:
        key = (attr_type, attr_val)
        rec = self.node_attrs[primary_val].get(key)
        if rec is None:
            self.node_attrs[primary_val][key] = {"window": win, "obs_ids": [obs_id]}
        else:
            rec["window"] = _merge_window(rec["window"], win)
            if obs_id not in rec["obs_ids"]:
                rec["obs_ids"].append(obs_id)
        self.attr_nodes[key].add(primary_val)

    def _build(self) -> None:
        for ob in self.observations:
            s_type, s_val = ob["subject_type"], ob["subject"]
            o_type, o_val = ob["object_type"], ob["object"]
            win = (date.fromisoformat(ob["first_seen"]), date.fromisoformat(ob["last_seen"]))
            obs_id = ob["id"]

            self._register_node(s_type, s_val, win)
            if o_type != "page_snippet":
                self._register_node(o_type, o_val, win)

            # Page snippets are strictly inert metadata (Guardrail 6 & 7)
            if o_type == "page_snippet":
                self.node_snippets[s_val].append(
                    {"id": obs_id, "text": o_val, "first_seen": ob["first_seen"], "last_seen": ob["last_seen"]}
                )
                continue

            if s_type in PRIMARY_TYPES and o_type in PRIMARY_TYPES:
                u, v = (s_val, o_val) if s_val <= o_val else (o_val, s_val)
                self.direct_links[(u, v)].append(
                    {
                        "obs_id": obs_id,
                        "subject_type": s_type,
                        "subject": s_val,
                        "relation": ob["relation"],
                        "object_type": o_type,
                        "object": o_val,
                        "window": win,
                        "source": ob["source"],
                    }
                )
                if s_type == "upi" and "@" in s_val:
                    self._add_attr(o_val, "upi_handle", f"@{s_val.split('@', 1)[1]}", win, obs_id)
                if o_type == "upi" and "@" in o_val:
                    self._add_attr(s_val, "upi_handle", f"@{o_val.split('@', 1)[1]}", win, obs_id)
            elif s_type in PRIMARY_TYPES and o_type not in PRIMARY_TYPES:
                self._add_attr(s_val, o_type, o_val, win, obs_id)
            elif o_type in PRIMARY_TYPES and s_type not in PRIMARY_TYPES:
                self._add_attr(o_val, s_type, s_val, win, obs_id)

        for node, n_type in list(self.node_types.items()):
            if n_type == "upi" and "@" in node:
                win = self.node_windows[node]
                h_key = ("upi_handle", f"@{node.split('@', 1)[1]}")
                self.attr_nodes[h_key].add(node)
                if h_key not in self.node_attrs[node]:
                    self.node_attrs[node][h_key] = {"window": win, "obs_ids": []}

        for node, n_type in self.node_types.items():
            if n_type in PRIMARY_TYPES:
                self.graph.add_node(node, type=n_type)

        candidate_pairs: set[tuple[str, str]] = set(self.direct_links.keys())
        for (attr_type, attr_val), nodes in self.attr_nodes.items():
            if len(nodes) < 2:
                continue
            if self.apply_rarity_and_caps:
                quick = score_clue(
                    attr_type,
                    len(nodes),
                    enabled_families=self.enabled_families,
                )["final_weight"]
                if quick < 0.05 and len(nodes) > 65:
                    continue
            sorted_nodes = sorted(nodes)
            for i in range(len(sorted_nodes)):
                u = sorted_nodes[i]
                for j in range(i + 1, len(sorted_nodes)):
                    candidate_pairs.add((u, sorted_nodes[j]))

        weak_min = SCORING_CONFIG["traversal"]["weak_threshold"]
        for u, v in candidate_pairs:
            scored = self.score_pair(u, v)
            if scored["score"] >= weak_min or (u, v) in self.direct_links:
                self.graph.add_edge(
                    u,
                    v,
                    weight=scored["score"],
                    band=scored["band"],
                    family_scores=scored["family_scores"],
                    evidence_ids=scored["evidence_ids"],
                    breakdown=scored,
                )

    def attribute_degree(self, attr_type: str, attr_val: str) -> int:
        return len(self.attr_nodes.get((attr_type, attr_val), set()))

    def primary_degree(self, node: str) -> int:
        deg = 0
        for (u, v) in self.direct_links:
            if u == node or v == node:
                deg += 1
        return max(1, deg)

    def score_pair(self, u: str, v: str) -> dict[str, Any]:
        """Score the full evidence between two primary indicators u and v."""
        key = (u, v) if u <= v else (v, u)
        clues: list[dict[str, Any]] = []
        evidence_ids: list[str] = []

        for rec in self.direct_links.get(key, []):
            t_u, t_v = self.node_types.get(u, ""), self.node_types.get(v, "")
            bw = SCORING_CONFIG["base_weights"]
            clue_type = t_u if bw.get(t_u, 0.0) >= bw.get(t_v, 0.0) else t_v
            shared_node = u if clue_type == t_u else v
            deg = self.primary_degree(shared_node)
            c = score_clue(
                clue_type,
                deg,
                rec["window"],
                rec["window"],
                enabled_families=self.enabled_families,
            )
            c["clue_value"] = f"{rec['subject']} --{rec['relation']}--> {rec['object']}"
            c["obs_ids"] = [rec["obs_id"]]
            clues.append(c)
            if rec["obs_id"] not in evidence_ids:
                evidence_ids.append(rec["obs_id"])

        attrs_u = self.node_attrs.get(u, {})
        attrs_v = self.node_attrs.get(v, {})
        shared_keys = set(attrs_u.keys()) & set(attrs_v.keys())
        for attr_type, attr_val in sorted(shared_keys):
            rec_u = attrs_u[(attr_type, attr_val)]
            rec_v = attrs_v[(attr_type, attr_val)]
            deg = self.attribute_degree(attr_type, attr_val)
            c = score_clue(
                attr_type,
                deg,
                rec_u["window"],
                rec_v["window"],
                enabled_families=self.enabled_families,
            )
            c["clue_value"] = attr_val
            obs_pair = list(dict.fromkeys(rec_u["obs_ids"] + rec_v["obs_ids"]))
            c["obs_ids"] = obs_pair
            clues.append(c)
            for oid in obs_pair:
                if oid not in evidence_ids:
                    evidence_ids.append(oid)

        combined = combine_clues(clues, apply_rarity_and_caps=self.apply_rarity_and_caps)
        combined["u"] = u
        combined["v"] = v
        combined["evidence_ids"] = evidence_ids
        return combined

    def resolve_seed(self, raw_seed: str) -> tuple[str | None, str | None]:
        """Resolve a user-supplied seed string to (canonical_value, node_type)."""
        norm = normalize_indicator(raw_seed)
        if norm in self.node_types:
            return norm, self.node_types[norm]
        for hint in ("domain", "upi", "phone", "channel", "tracking_id", "ip"):
            cand = normalize_indicator(raw_seed, hint_type=hint)
            if cand in self.node_types:
                return cand, self.node_types[cand]
        return None, None

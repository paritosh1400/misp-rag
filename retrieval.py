"""Retrieval service layer. Plain Python, no MCP: reuse it from a chatbot or API later.

Every function returns a dict with a 'found' flag so callers can say
"no supported relationship found" instead of guessing.
"""
import json
import sqlite3
from collections import Counter
from functools import lru_cache

import numpy as np

DB_PATH = "misp.db"
MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
MAX_LIMIT = 25
MAX_REFS = 10


def _conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _norm(s: str) -> str:
    return " ".join(s.lower().strip().split())


def _clamp(limit: int) -> int:
    return max(1, min(int(limit), MAX_LIMIT))


def _brief(row) -> dict:
    return {
        "uuid": row["uuid"],
        "name": row["name"],
        "type": row["galaxy_type"],
        "description": (row["description"] or "")[:300],
        "source_file": row["source_file"],
    }


def _resolve(conn, identifier: str):
    """Return (row, candidates). candidates is non-empty only for ambiguous names."""
    row = conn.execute("SELECT * FROM entities WHERE uuid=?", (identifier,)).fetchone()
    if row:
        return row, []
    rows = conn.execute(
        "SELECT DISTINCT e.* FROM entities e JOIN aliases a ON a.entity_uuid=e.uuid "
        "WHERE a.alias_norm=?", (_norm(identifier),)).fetchall()
    if len(rows) == 1:
        return rows[0], []
    return None, rows


def _ambiguous(cands) -> dict:
    return {"found": False, "ambiguous": True,
            "message": "several entities share this name; pick one by uuid",
            "candidates": [_brief(c) for c in cands[:10]]}


def _similar_group(conn, uuid: str) -> set:
    """The entity plus records MISP links to it with a 'similar' edge (one hop only).
    'similar' is a community judgement (usually tagged 'likely'), not proof of identity."""
    rows = conn.execute(
        "SELECT dest_uuid FROM edges WHERE src_uuid=? AND rel_type='similar' "
        "UNION SELECT src_uuid FROM edges WHERE dest_uuid=? AND rel_type='similar' LIMIT 10",
        (uuid, uuid)).fetchall()
    return {uuid} | {r[0] for r in rows}


def _start_set(conn, identifier: str, include_similar: bool):
    """Resolve an identifier to (primary_row, {uuid: row}) or (None, error_dict)."""
    row, cands = _resolve(conn, identifier)
    if row is None and not cands:
        return None, {"found": False, "message": "entity not found"}
    if row is None:
        groups = {c["uuid"]: _similar_group(conn, c["uuid"]) for c in cands}
        best = max(groups, key=lambda k: len(groups[k]))
        all_ids = {c["uuid"] for c in cands}
        if not include_similar or not all_ids <= groups[best]:
            return None, _ambiguous(cands)
        row = next(c for c in cands if c["uuid"] == best)
    uuids = _similar_group(conn, row["uuid"]) if include_similar else {row["uuid"]}
    rows = {u: conn.execute("SELECT * FROM entities WHERE uuid=?", (u,)).fetchone()
            for u in uuids}
    return (row, rows), None


def search_entities(query: str, entity_type: str | None = None, limit: int = 10) -> dict:
    """Alias/name lookup: exact alias match first, then substring match."""
    limit = _clamp(limit)
    q = _norm(query)
    conn = _conn()
    type_sql = " AND e.galaxy_type = ?" if entity_type else ""
    type_args = [entity_type] if entity_type else []

    rows = conn.execute(
        "SELECT DISTINCT e.* FROM entities e JOIN aliases a ON a.entity_uuid=e.uuid "
        f"WHERE a.alias_norm = ?{type_sql} LIMIT ?", [q, *type_args, limit]).fetchall()
    match = "exact_alias"
    if not rows:
        rows = conn.execute(
            "SELECT DISTINCT e.* FROM entities e JOIN aliases a ON a.entity_uuid=e.uuid "
            f"WHERE a.alias_norm LIKE ?{type_sql} LIMIT ?",
            [f"%{q}%", *type_args, limit]).fetchall()
        match = "substring_alias"
    conn.close()
    return {"found": bool(rows), "match": match if rows else None,
            "results": [_brief(r) for r in rows]}


def get_entity(identifier: str) -> dict:
    """Full record by UUID or exact name/alias, with aliases and provenance."""
    conn = _conn()
    row, cands = _resolve(conn, identifier)
    if row is None:
        conn.close()
        return _ambiguous(cands) if cands else {"found": False}
    aliases = [r[0] for r in conn.execute(
        "SELECT alias FROM aliases WHERE entity_uuid=?", (row["uuid"],))]
    # Assumes 'revoked-by' runs from the old record to its replacement; verify on real data.
    replaced_by = [r[0] for r in conn.execute(
        "SELECT n.name FROM edges e JOIN entities n ON n.uuid=e.dest_uuid "
        "WHERE e.src_uuid=? AND e.rel_type='revoked-by'", (row["uuid"],))]
    conn.close()
    refs = json.loads(row["refs"] or "[]")
    entity = {"uuid": row["uuid"], "name": row["name"], "type": row["galaxy_type"],
              "description": row["description"], "aliases": aliases,
              "revoked": bool(row["revoked"]) or bool(replaced_by)}
    if replaced_by:
        entity["replaced_by"] = replaced_by
    return {
        "found": True,
        "entity": entity,
        "provenance": {"dataset": "MISP/misp-galaxy", "commit": row["commit_sha"],
                       "file": row["source_file"], "references": refs[:MAX_REFS],
                       "reference_count": len(refs)},
    }


def _edges(conn, uuid: str, rel_type: str | None = None):
    extra = " AND e.rel_type = ?" if rel_type else ""
    args = [uuid] + ([rel_type] if rel_type else [])
    cols = "e.rel_type, e.tags, e.source_file, n.uuid, n.name, n.galaxy_type"
    out = conn.execute(
        f"SELECT 'out' AS dir, {cols} FROM edges e JOIN entities n ON n.uuid=e.dest_uuid "
        f"WHERE e.src_uuid=?{extra}", args).fetchall()
    inc = conn.execute(
        f"SELECT 'in' AS dir, {cols} FROM edges e JOIN entities n ON n.uuid=e.src_uuid "
        f"WHERE e.dest_uuid=?{extra}", args).fetchall()
    return out + inc


def get_relationships(identifier: str, depth: int = 1, limit: int = 20,
                      relationship_type: str | None = None,
                      include_similar: bool = True) -> dict:
    """Explicit related-edges only. depth 1 or 2.

    include_similar: also read edges of records MISP links as 'similar' (e.g. the MISP
    APT28 record and the ATT&CK group G0007). Those records are listed in linked_records.
    """
    limit = _clamp(limit)
    depth = 2 if int(depth) >= 2 else 1
    conn = _conn()
    found, err = _start_set(conn, identifier, include_similar)
    if err:
        conn.close()
        return err
    primary, rows = found
    start_ids = set(rows)

    first, seen_keys, summary = [], set(), Counter()
    for u in start_ids:
        for r in _edges(conn, u, relationship_type):
            if r["uuid"] in start_ids:
                continue                      # internal link between the linked records
            key = (r["dir"], r["rel_type"], r["uuid"])
            if key in seen_keys:
                continue
            seen_keys.add(key)
            first.append((rows[u]["name"], r))
            summary[f'{r["dir"]}:{r["rel_type"]}:{r["galaxy_type"]}'] += 1

    def fmt(r, record=None, via=None):
        d = {"direction": r["dir"], "relationship": r["rel_type"],
             "entity": {"uuid": r["uuid"], "name": r["name"], "type": r["galaxy_type"]},
             "tags": json.loads(r["tags"] or "[]"), "source_file": r["source_file"]}
        if record:
            d["from_record"] = record
        if via:
            d["via"] = via
        return d

    results = [fmt(r, record=rec) for rec, r in first[:limit]]
    if depth == 2:
        seen = start_ids | {r["uuid"] for _, r in first}
        for _, r in first[:10]:               # cap fan-out
            for r2 in _edges(conn, r["uuid"], relationship_type):
                if r2["uuid"] in seen or len(results) >= limit * 2:
                    continue
                seen.add(r2["uuid"])
                results.append(fmt(r2, via=r["name"]))
    conn.close()

    if not results:
        return {"found": False, "entity": primary["name"],
                "message": "no supported relationship found in the dataset"}
    out = {"found": True, "entity": primary["name"], "depth": depth,
           "total_direct": len(first), "shown": len(results),
           "summary": dict(summary.most_common()), "relationships": results}
    linked = [{"uuid": u, "name": rows[u]["name"], "type": rows[u]["galaxy_type"]}
              for u in start_ids if u != primary["uuid"]]
    if linked:
        out["linked_records"] = linked
        out["note"] = ("linked_records are connected by MISP 'similar' edges, which are "
                       "community judgements, not confirmed identity")
    return out


def get_actor_mitigations(identifier: str, limit: int = 10) -> dict:
    """Group -> techniques it uses -> mitigations for those techniques (explicit edges)."""
    limit = _clamp(limit)
    conn = _conn()
    found, err = _start_set(conn, identifier, include_similar=True)
    if err:
        conn.close()
        return err
    primary, rows = found
    ids = list(rows)
    ph = ",".join("?" * len(ids))
    n_tech = conn.execute(
        f"SELECT COUNT(DISTINCT t.uuid) FROM edges u JOIN entities t ON t.uuid=u.dest_uuid "
        f"AND t.galaxy_type='mitre-attack-pattern' WHERE u.rel_type='uses' "
        f"AND u.src_uuid IN ({ph})", ids).fetchone()[0]
    mits = conn.execute(
        f"SELECT m.uuid, m.name, COUNT(DISTINCT t.uuid) AS n, group_concat(DISTINCT t.name) AS techs "
        f"FROM edges u JOIN entities t ON t.uuid=u.dest_uuid AND t.galaxy_type='mitre-attack-pattern' "
        f"JOIN edges mi ON mi.dest_uuid=t.uuid AND mi.rel_type='mitigates' "
        f"JOIN entities m ON m.uuid=mi.src_uuid "
        f"WHERE u.rel_type='uses' AND u.src_uuid IN ({ph}) "
        f"GROUP BY m.uuid ORDER BY n DESC LIMIT ?", [*ids, limit]).fetchall()
    conn.close()
    if not n_tech:
        return {"found": False, "entity": primary["name"],
                "message": "no supported technique links found in the dataset"}
    return {"found": True, "entity": primary["name"], "techniques_used": n_tech,
            "mitigations": [{"uuid": m["uuid"], "name": m["name"], "techniques_covered": m["n"],
                             "example_techniques": (m["techs"] or "").split(",")[:5]}
                            for m in mits],
            "note": "direct group->technique edges only; mitigations ranked by technique coverage"}


@lru_cache(maxsize=1)
def _vectors():
    conn = _conn()
    rows = conn.execute("SELECT entity_uuid, vector FROM embeddings").fetchall()
    conn.close()
    uuids = [r[0] for r in rows]
    mat = np.vstack([np.frombuffer(r[1], dtype=np.float32) for r in rows]) if rows else None
    return uuids, mat


@lru_cache(maxsize=1)
def _model():
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(MODEL_NAME)


def semantic_search(query: str, entity_type: str | None = None, limit: int = 10,
                    min_score: float = 0.25) -> dict:
    """Cosine search over entity embeddings (vectors are normalised, so dot product)."""
    limit = _clamp(limit)
    uuids, mat = _vectors()
    
    if mat is None:
        return {"found": False, "message": "no embeddings; run embed.py"}
    qv = _model().encode([query], normalize_embeddings=True)[0].astype(np.float32)
    scores = mat @ qv
    order = np.argsort(-scores)
    conn = _conn()
    results = []

    for i in order:
        if scores[i] < min_score or len(results) >= limit:
            break
        row = conn.execute("SELECT * FROM entities WHERE uuid=?", (uuids[i],)).fetchone()
        if entity_type and row["galaxy_type"] != entity_type:
            continue
        results.append({**_brief(row), "score": round(float(scores[i]), 3)})
    conn.close()
    return {"found": bool(results), "results": results}

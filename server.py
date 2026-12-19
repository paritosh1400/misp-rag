"""MCP server: thin wrappers over retrieval.py. Read-only, bounded results.

Run (stdio):  python server.py
"""
import os

from mcp.server.fastmcp import FastMCP

import retrieval

retrieval.DB_PATH = os.environ.get("MISP_DB", retrieval.DB_PATH)

mcp = FastMCP("misp-rag")


@mcp.tool()
def search_entities(query: str, entity_type: str | None = None, limit: int = 10) -> dict:
    """Find threat actors, malware, tools, techniques, sectors or countries by NAME or ALIAS
    (e.g. 'APT28' or 'Fancy Bear'). Use this when the user names a specific entity.
    entity_type is optional and is a MISP galaxy type such as 'threat-actor' or 'malware'.
    For descriptive or conceptual queries use semantic_search instead."""
    return retrieval.search_entities(query, entity_type, limit)


@mcp.tool()
def get_entity(identifier: str) -> dict:
    """Get the full record for ONE entity by UUID or exact name/alias: description, aliases,
    source file, dataset commit and reference URLs. Cite these when answering."""
    return retrieval.get_entity(identifier)


@mcp.tool()
def get_relationships(identifier: str, depth: int = 1, limit: int = 20,
                      relationship_type: str | None = None) -> dict:
    """List entities explicitly linked to an entity in the MISP data (by UUID or name).
    depth is 1 (direct) or 2 (neighbours of neighbours). relationship_type optionally
    filters, e.g. 'uses'. The summary field counts all direct links by direction,
    relationship and target type before the limit is applied. Records MISP marks as
    'similar' (e.g. the MISP and ATT&CK entries for one actor) are read together and
    listed in linked_records. If ambiguous=true, choose one candidate and call again with
    its uuid. If found=false, say no supported relationship was found; do not infer one."""
    return retrieval.get_relationships(identifier, depth, limit, relationship_type)


@mcp.tool()
def get_actor_mitigations(identifier: str, limit: int = 10) -> dict:
    """For a threat actor or ATT&CK group (name or uuid): count the techniques it is recorded
    as using and list the mitigations that cover the most of those techniques. Use for
    questions like 'what mitigations apply to APT28?'. Direct group-to-technique links only."""
    return retrieval.get_actor_mitigations(identifier, limit)


@mcp.tool()
def semantic_search(query: str, entity_type: str | None = None, limit: int = 10) -> dict:
    """Find entities by MEANING from a free-text description (e.g. 'malware that steals
    credentials'). Returns similarity scores; treat low scores as weak matches."""
    return retrieval.semantic_search(query, entity_type, limit)


if __name__ == "__main__":
    mcp.run()

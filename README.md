# misp-rag

MISP Galaxy knowledge base in SQLite, exposed to an MCP client (e.g. Claude Desktop) through four read-only tools. The client's LLM writes the answers, so this project needs no LLM API key.

## Setup

```bash
python3 -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt

git clone --depth 1 https://github.com/MISP/misp-galaxy data/misp-galaxy
python3 ingest.py --galaxy-dir data/misp-galaxy          # entities, aliases, edges
python3 data_check.py                                    # which questions the data supports
python3 embed.py                                         # local MiniLM embeddings
python3 server.py                                        # MCP server over stdio
```

## Connect an MCP client

Claude Desktop (`claude_desktop_config.json`), using absolute paths:

```json
{
  "mcpServers": {
    "misp-rag": {
      "command": "/abs/path/to/.venv/bin/python",
      "args": ["/abs/path/to/misp-rag/server.py"],
      "env": { "MISP_DB": "/abs/path/to/misp-rag/misp.db" }
    }
  }
}
```

## Layout

| File | Purpose |
|---|---|
| `ingest.py` | Loads selected cluster files; keeps unresolved `dest-uuid` links separately |
| `data_check.py` | Counts, connectivity, edge types, type pairs, alias collisions |
| `embed.py` | Embeds name + type + aliases + description |
| `retrieval.py` | `search_entities`, `get_entity`, `get_relationships`, `semantic_search` |
| `server.py` | FastMCP wrappers around `retrieval.py` |

## Notes

- Test `retrieval.py` from a plain script before connecting a client.
- Only explicit `related` edges are returned. Empty results say so, and the client should not infer links.
- Same UUIDs can appear in several galaxy files; the first one loaded wins (count is printed by `ingest.py`).
- Demo-day fallback: copy `misp.db` to the work laptop (release asset) so it does not need to ingest or embed. The embedding model is still needed for `semantic_search`.
- Provenance here is light only: source file, commit SHA, `meta.refs`.

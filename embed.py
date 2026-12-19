"""Embed every entity with a local MiniLM model and store vectors in SQLite.

Usage: python embed.py [--db misp.db]
"""
import argparse
import sqlite3

import numpy as np
from sentence_transformers import SentenceTransformer

MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"


def entity_text(name, gtype, aliases, description):
    alias_part = f" Also known as: {', '.join(aliases)}." if aliases else ""
    return f"{name} ({gtype}).{alias_part} {description or ''}".strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="misp.db")
    args = ap.parse_args()

    conn = sqlite3.connect(args.db)
    rows = conn.execute(
        "SELECT uuid, name, galaxy_type, description FROM entities "
        "WHERE uuid NOT IN (SELECT entity_uuid FROM embeddings)"
    ).fetchall()
    if not rows:
        print("nothing to embed")
        return

    texts = []
    for uuid, name, gtype, desc in rows:
        aliases = [a for (a,) in conn.execute(
            "SELECT alias FROM aliases WHERE entity_uuid=? AND alias<>?", (uuid, name))]
        texts.append(entity_text(name, gtype, aliases, desc))

    model = SentenceTransformer(MODEL_NAME)
    vecs = model.encode(texts, batch_size=64, show_progress_bar=True,
                        normalize_embeddings=True).astype(np.float32)

    conn.executemany(
        "INSERT OR REPLACE INTO embeddings VALUES (?,?)",
        [(r[0], v.tobytes()) for r, v in zip(rows, vecs)],
    )
    conn.commit()
    print(f"embedded {len(rows)} entities")


if __name__ == "__main__":
    main()

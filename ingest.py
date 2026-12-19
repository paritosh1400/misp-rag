"""Load selected MISP Galaxy cluster files into SQLite.

Usage:
    git clone --depth 1 https://github.com/MISP/misp-galaxy data/misp-galaxy
    python ingest.py --galaxy-dir data/misp-galaxy
    python ingest.py --galaxy-dir data/misp-galaxy --all      # every cluster file
"""
import argparse
import json
import sqlite3
import subprocess
from pathlib import Path

DB_PATH = "misp.db"

# Starter subset: actors, malware, tools, ATT&CK objects, sectors, countries.
DEFAULT_FILES = [
    "threat-actor", "malpedia", "tool", "ransomware",
    "mitre-attack-pattern", "mitre-intrusion-set", "mitre-malware",
    "mitre-tool", "mitre-course-of-action",
    "sector", "country",
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS entities (
    uuid         TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    galaxy_type  TEXT NOT NULL,
    galaxy_name  TEXT,
    description  TEXT,
    refs         TEXT,          -- JSON list of meta.refs URLs
    revoked      INTEGER DEFAULT 0,
    source_file  TEXT,
    commit_sha   TEXT,
    raw          TEXT           -- original cluster JSON
);
CREATE TABLE IF NOT EXISTS aliases (
    entity_uuid TEXT NOT NULL REFERENCES entities(uuid),
    alias       TEXT NOT NULL,
    alias_norm  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_alias_norm ON aliases(alias_norm);
CREATE TABLE IF NOT EXISTS edges (
    src_uuid    TEXT NOT NULL REFERENCES entities(uuid),
    dest_uuid   TEXT NOT NULL REFERENCES entities(uuid),
    rel_type    TEXT,
    tags        TEXT,           -- JSON list, kept verbatim
    source_file TEXT
);
CREATE INDEX IF NOT EXISTS idx_edges_src  ON edges(src_uuid);
CREATE INDEX IF NOT EXISTS idx_edges_dest ON edges(dest_uuid);
CREATE TABLE IF NOT EXISTS unresolved_edges (
    src_uuid    TEXT,
    dest_uuid   TEXT,
    rel_type    TEXT,
    source_file TEXT
);
CREATE TABLE IF NOT EXISTS embeddings (
    entity_uuid TEXT PRIMARY KEY REFERENCES entities(uuid),
    vector      BLOB NOT NULL
);
"""


def norm(s: str) -> str:
    return " ".join(s.lower().strip().split())


def git_sha(repo: Path) -> str:
    try:
        return subprocess.check_output(
            ["git", "-C", str(repo), "rev-parse", "HEAD"], text=True
        ).strip()
    except Exception:
        return "unknown"


def is_revoked(meta: dict) -> int:
    return int(str(meta.get("revoked", "false")).lower() == "true")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--galaxy-dir", required=True, help="path to cloned misp-galaxy repo")
    ap.add_argument("--db", default=DB_PATH)
    ap.add_argument("--all", action="store_true", help="ingest every cluster file")
    args = ap.parse_args()

    repo = Path(args.galaxy_dir)
    clusters_dir = repo / "clusters"
    sha = git_sha(repo)

    if args.all:
        files = sorted(clusters_dir.glob("*.json"))
    else:
        files = [clusters_dir / f"{n}.json" for n in DEFAULT_FILES]
    files = [f for f in files if f.exists()]

    conn = sqlite3.connect(args.db)
    conn.executescript(SCHEMA)

    # Pass 1: entities + aliases. Collect edges for pass 2.
    pending = []
    dupes = 0
    for f in files:
        data = json.loads(f.read_text(encoding="utf-8"))
        gtype, gname = data.get("type"), data.get("name")
        for v in data.get("values", []):
            uuid, name = v.get("uuid"), v.get("value")
            if not uuid or not name:
                continue
            meta = v.get("meta", {}) or {}
            cur = conn.execute(
                "INSERT OR IGNORE INTO entities VALUES (?,?,?,?,?,?,?,?,?,?)",
                (uuid, name, gtype, gname, v.get("description"),
                 json.dumps(meta.get("refs", [])), is_revoked(meta),
                 f.name, sha, json.dumps(v)),
            )
            if cur.rowcount == 0:
                dupes += 1   # same uuid already loaded from another galaxy file
                continue
            names = {name} | set(meta.get("synonyms", []) or [])
            for a in names:
                conn.execute(
                    "INSERT INTO aliases VALUES (?,?,?)", (uuid, a, norm(a))
                )
            for r in v.get("related", []) or []:
                pending.append((uuid, r.get("dest-uuid"), (r.get("type") or "").strip(),
                                json.dumps(r.get("tags", [])), f.name))

    # Pass 2: edges. dest must exist as an entity, otherwise keep it as unresolved.
    known = {row[0] for row in conn.execute("SELECT uuid FROM entities")}
    ok = bad = 0
    for src, dest, rtype, tags, fname in pending:
        if dest in known:
            conn.execute("INSERT INTO edges VALUES (?,?,?,?,?)",
                         (src, dest, rtype, tags, fname))
            ok += 1
        else:
            conn.execute("INSERT INTO unresolved_edges VALUES (?,?,?,?)",
                         (src, dest, rtype, fname))
            bad += 1

    conn.commit()
    n = conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
    print(f"commit {sha[:10]} | files {len(files)} | entities {n} "
          f"| duplicate uuids skipped {dupes}")
    print(f"edges resolved {ok} | unresolved {bad}")


if __name__ == "__main__":
    main()

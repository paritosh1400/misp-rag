"""POC data check: tells you which demo and benchmark questions the data can support.

Usage: python data_check.py [--db misp.db]
"""
import argparse
import sqlite3


def show(conn, title, sql, params=()):
    print(f"\n== {title}")
    for row in conn.execute(sql, params):
        print("  ", " | ".join(str(x) for x in row))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="misp.db")
    args = ap.parse_args()
    conn = sqlite3.connect(args.db)

    show(conn, "Entities per galaxy type",
         "SELECT galaxy_type, COUNT(*) FROM entities GROUP BY 1 ORDER BY 2 DESC")

    show(conn, "Revoked / missing description",
         "SELECT SUM(revoked), SUM(description IS NULL OR description=''), COUNT(*) "
         "FROM entities")

    show(conn, "Entities with >=1 edge (either direction): connected, total",
         "SELECT (SELECT COUNT(*) FROM entities WHERE uuid IN "
         "(SELECT src_uuid FROM edges UNION SELECT dest_uuid FROM edges)), "
         "(SELECT COUNT(*) FROM entities)")

    show(conn, "Edges by relationship type",
         "SELECT rel_type, COUNT(*) FROM edges GROUP BY 1 ORDER BY 2 DESC")

    show(conn, "Top galaxy-type pairs (src -> dest)",
         "SELECT a.galaxy_type, b.galaxy_type, COUNT(*) AS n FROM edges e "
         "JOIN entities a ON a.uuid=e.src_uuid JOIN entities b ON b.uuid=e.dest_uuid "
         "GROUP BY 1,2 ORDER BY n DESC LIMIT 15")

    show(conn, "Unresolved vs resolved edges",
         "SELECT (SELECT COUNT(*) FROM unresolved_edges), (SELECT COUNT(*) FROM edges)")

    show(conn, "Alias coverage: entities with synonyms beyond their own name",
         "SELECT COUNT(*) FROM (SELECT entity_uuid FROM aliases "
         "GROUP BY 1 HAVING COUNT(*)>1)")

    show(conn, "Entities with reference URLs",
         "SELECT COUNT(*) FROM entities WHERE refs IS NOT NULL AND refs<>'[]'")

    show(conn, "Most connected entities (good demo candidates)",
         "SELECT e.name, e.galaxy_type, COUNT(*) AS n FROM entities e JOIN "
         "(SELECT src_uuid AS u FROM edges UNION ALL SELECT dest_uuid FROM edges) x "
         "ON x.u=e.uuid GROUP BY e.uuid ORDER BY n DESC LIMIT 15")

    show(conn, "Alias collisions (same alias on different entities)",
         "SELECT alias_norm, COUNT(DISTINCT entity_uuid) AS n FROM aliases "
         "GROUP BY 1 HAVING n>1 ORDER BY n DESC LIMIT 10")


if __name__ == "__main__":
    main()

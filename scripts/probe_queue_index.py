"""Screen a PostgreSQL partial index under broad and selective queue scopes.

Run against a disposable local PostgreSQL role via libpq environment variables.
This isolated fixture stores no application data. It is a query mechanism screen,
not a measurement of an Odoo HTTP request or a production workload.
"""

import json
from statistics import median

import psycopg2

CUTOFF = "2026-01-01 00:00:00"
QUERY = """
SELECT
    count(*) FILTER (WHERE start_at > %(at)s),
    count(*) FILTER (WHERE start_at <= %(at)s AND end_at > %(at)s),
    count(*) FILTER (WHERE end_at <= %(at)s)
FROM visit_index_probe
WHERE state = 'scheduled'
{scope}
"""


def measure(cursor, scope):
    statement = QUERY.format(scope=scope)
    params = {"at": CUTOFF}
    cursor.execute(statement, params)
    counts = cursor.fetchone()
    observations = []
    for _ in range(8):
        cursor.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + statement, params)
        document = cursor.fetchone()[0][0]
        plan = document["Plan"]
        observations.append({
            "ms": document["Execution Time"],
            "local_blocks_hit": plan.get("Local Hit Blocks", 0),
            "local_blocks_read": plan.get("Local Read Blocks", 0),
            "scan": plan["Plans"][0]["Node Type"],
        })
    return {"counts": counts, "scan": observations[-1]["scan"], "ms_median": median(x["ms"] for x in observations[1:]),
            "local_blocks_median": median(x["local_blocks_hit"] + x["local_blocks_read"] for x in observations[1:])}


with psycopg2.connect("") as connection, connection.cursor() as cur:
    cur.execute("SHOW server_version")
    version = cur.fetchone()[0]
    cur.execute("""
        CREATE TEMP TABLE visit_index_probe ON COMMIT DROP AS
        SELECT i AS id, ((i / 5) % 100) AS agent_id,
            CASE WHEN i % 5 = 0 THEN 'scheduled' ELSE 'done' END AS state,
            timestamp '2026-01-01' + (i % 20001 - 10000) * interval '1 minute' AS start_at,
            timestamp '2026-01-01' + (i % 20001 - 9940) * interval '1 minute' AS end_at
        FROM generate_series(1, 200000) AS i
    """)
    cur.execute("ANALYZE visit_index_probe")
    scopes = {"agent": "AND agent_id = 17", "team": ""}
    before = {key: measure(cur, scope) for key, scope in scopes.items()}
    cur.execute("""
        CREATE INDEX visit_index_probe_pending
        ON visit_index_probe (agent_id, start_at, end_at)
        WHERE state = 'scheduled'
    """)
    cur.execute("ANALYZE visit_index_probe")
    after = {key: measure(cur, scope) for key, scope in scopes.items()}
    assert all(before[role]["counts"] == after[role]["counts"] for role in before)
    print(json.dumps({"postgres": version, "rows": 200000, "before": before, "after": after}, indent=2))

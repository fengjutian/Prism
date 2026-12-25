"""Aggregates over the existing restricted in-memory SQLite connection."""

from app.services.tooling.developer_catalog import SQL, TEXT


def schema(name):
    props = {"path": {**TEXT, "maxLength": 1024}, **dict.fromkeys(SQL[name][1].split(), TEXT)}
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def report(db, name, a, q, value):
    op = name.split(".")[1]

    def run(query, params=()):
        result = db.execute(query, params)
        data = result.fetchmany(101)
        return {
            "columns": [c[0] for c in result.description or ()],
            "rows": [[value(x) for x in row] for row in data[:100]],
            "truncated": len(data) > 100,
        }

    direct = {
        "views": "SELECT name FROM main.sqlite_schema WHERE type='view' ORDER BY name",
        "triggers": "SELECT name,tbl_name FROM main.sqlite_schema WHERE type='trigger' ORDER BY name",
        "index_inventory": (
            "SELECT tbl_name,count(*) AS indexes FROM main.sqlite_schema WHERE type='index' GROUP BY tbl_name"
        ),
        "integrity": "PRAGMA main.integrity_check(100)",
        "fk_check": "PRAGMA main.foreign_key_check",
    }
    if op in direct:
        return run(direct[op])
    if op == "encoding":
        return {
            "encoding": db.execute("PRAGMA main.encoding").fetchone()[0],
            "user_version": db.execute("PRAGMA main.user_version").fetchone()[0],
        }
    tables = {
        r[1]
        for r in db.execute("PRAGMA main.table_list")
        if r[2] == "table" and not r[1].lower().startswith("sqlite_")
    }
    if op == "relationships":
        edges = []
        for t in sorted(tables)[:100]:
            for r in db.execute(f"PRAGMA main.foreign_key_list({q(t)})"):
                edges.append([value(t), value(r[3]), value(r[2]), value(r[4])])
                if len(edges) > 100:
                    break
            if len(edges) > 100:
                break
        return {"edges": edges[:100], "truncated": len(tables) > 100 or len(edges) > 100}
    table = a["table"]
    if table not in tables:
        raise ValueError
    ident = q(table)
    info = db.execute(f"PRAGMA main.table_xinfo({ident})").fetchall()
    if op == "primary_key":
        return {"keys": [value(c[1]) for c in sorted(info, key=lambda c: c[5]) if c[5]]}
    if op == "defaults":
        return {"defaults": [[value(c[1]), value(c[4])] for c in info if c[4] is not None][:100]}
    if op == "generated":
        return {
            "generated": [[value(c[1]), "stored" if c[6] == 3 else "virtual"] for c in info if c[6] in (2, 3)][
                :100
            ]
        }
    if op == "unique_keys":
        keys = []
        for row in db.execute(f"PRAGMA main.index_list({ident})").fetchmany(100):
            if row[2]:
                keys.append(
                    {
                        "columns": [
                            value(c[2]) for c in db.execute(f"PRAGMA main.index_info({q(row[1])})").fetchmany(32)
                        ],
                        "partial": bool(row[4]),
                    }
                )
        return {"indexes": keys}
    fields = [c[1] for c in info if c[6] == 0]
    source = f"main.{ident}"
    if op == "null_counts":
        columns = fields[:64]
        expr = ",".join(f"count(*)-count({q(c)})" for c in columns)
        return {
            "counts": dict(zip(columns, db.execute(f"SELECT {expr} FROM {source}").fetchone(), strict=True)),
            "truncated": len(fields) > 64,
        }
    if a["field"] not in fields or a.get("measure", a["field"]) not in fields:
        raise ValueError
    f = q(a["field"])
    m = q(a.get("measure", a["field"]))
    numeric = f"typeof({f}) IN ('integer','real')"
    queries = {
        "distinct_count": f"SELECT count(DISTINCT {f}) AS cardinality FROM {source}",
        "frequencies": f"SELECT {f}, count(*) AS frequency FROM {source} GROUP BY {f} ORDER BY 2 DESC",
        "duplicates": (
            f"SELECT {f}, count(*) AS frequency FROM {source} WHERE {f} IS NOT NULL "
            f"GROUP BY {f} HAVING count(*)>1 ORDER BY 2 DESC"
        ),
        "range": f"SELECT min({f}),max({f}) FROM {source}",
        "numeric": f"SELECT count(*),min({f}),max({f}),avg({f}),total({f}) FROM {source} WHERE {numeric}",
        "types": f"SELECT typeof({f}),count(*) FROM {source} GROUP BY 1",
        "lengths": (
            f"SELECT min(length({f})),max(length({f})),avg(length({f})) FROM {source} WHERE typeof({f})='text'"
        ),
        "blank": f"SELECT count(*) FROM {source} WHERE typeof({f})='text' AND trim({f},char(9,10,13,32))=''",
        "top": f"SELECT {f} FROM {source} WHERE {f} IS NOT NULL ORDER BY 1 DESC LIMIT 20",
        "bottom": f"SELECT {f} FROM {source} WHERE {f} IS NOT NULL ORDER BY 1 LIMIT 20",
        "group_sum": (
            f"SELECT {f},total({m}) FROM {source} WHERE typeof({m}) IN ('integer','real') "
            "GROUP BY 1 ORDER BY 2 DESC"
        ),
        "search": f"SELECT {f} FROM {source} WHERE typeof({f})='text' AND instr({f},?)>0",
        "histogram": f"""WITH vals(v) AS (SELECT {f} FROM {source} WHERE {numeric}),
        bounds(lo,hi) AS (SELECT min(v),max(v) FROM vals)
        SELECT CASE WHEN hi=lo THEN 0 ELSE min(9,cast(10.0*(v-lo)/(hi-lo) AS INTEGER)) END AS bucket,
        count(*),min(v),max(v) FROM vals,bounds GROUP BY 1 ORDER BY 1""",
    }
    return run(queries[op], (a["needle"],) if op == "search" else ())

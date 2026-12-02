"""Merge duplicate jobs: the same role found by a board poll, Simplify and an alert email.

    python jobbot.py dedupe [--dry-run]

Two rows are the same job when they share a public ATS posting (Greenhouse, Lever,
Ashby), the same requisition ID at the same company, or the same company and title
with compatible locations and no conflicting requisition IDs. Company spellings are
compared loosely ('Acme, Inc.' = 'acme').

The keeper is the row with application history, else a fetchable ATS link (packets verify
the live posting through it), else any posting link, else a fit score, else the earliest. Its blanks are filled from the others; fit, documents,
actions, follow-ups and contacts move to it. A group where more than one row has
documents or recorded actions is reported, never merged: that needs your judgment.
Strong matches (same posting or requisition) merge automatically, also during discovery;
likely ones only with `dedupe --likely` after you check the dry run.
Plain software: no AI.
"""
from __future__ import annotations

from . import core, discover

FILL = ("req_id", "url", "posted_at", "deadline", "raw_text", "raw_html", "parsed_json",
        "location")


def _loc_key(location: str) -> set[str]:
    """The city (or remote scope) of each listed place:
    'Boston, MA; Remote US' -> {'boston', 'remote us'}; 'San Jose, CA' != 'San Diego, CA'."""
    parts = [p for p in (location or "").replace("|", ";").split(";") if p.strip()]
    keys = set()
    for p in parts:
        norm = core.normalize(p)
        if norm:
            keys.add(norm if norm.startswith("remote") else core.normalize(p.split(",")[0]))
    return keys


def _url_key(url: str | None):
    if not url:
        return None
    from .simplify import clean_url
    return discover.posting_key(url) or clean_url(url).rstrip("/").lower()


def _same(a, b) -> str | None:
    """'strong' | 'likely' | None. Two different postings or requisitions are never the same,
    even when a company reuses a title (Greenhouse shares requisitions across locations)."""
    ka, kb = discover.posting_key(a["url"]), discover.posting_key(b["url"])
    ra, rb = (str(x["req_id"] or "").strip() for x in (a, b))
    if (ka and kb and ka != kb) or (ra and rb and ra != rb):
        return None
    ua, ub = _url_key(a["url"]), _url_key(b["url"])
    if ua and ub and ua != ub and not (ka and kb):
        return None                                    # two different posting pages
    if ka and kb:
        return "strong"
    if discover.company_key(a["company"] or "") != discover.company_key(b["company"] or ""):
        return None
    if ra and rb:
        return "strong"
    if core.normalize(a["title"]) != core.normalize(b["title"]):
        return None
    la, lb = _loc_key(a["location"]), _loc_key(b["location"])
    return "likely" if not la or not lb or la & lb else None


def find_groups(conn, strong_only: bool = False) -> list[dict]:
    """Clusters in which every pair is the same job (no chaining through a vague row)."""
    rows = conn.execute("SELECT * FROM jobs ORDER BY first_seen, id").fetchall()
    bucket_of_posting: dict[tuple, str] = {}
    buckets: dict[str, list[list]] = {}
    for r in rows:
        posting = discover.posting_key(r["url"])
        bucket = (bucket_of_posting.get(posting) if posting else None) or discover.company_key(r["company"] or "")
        if posting:
            bucket_of_posting.setdefault(posting, bucket)
        clusters = buckets.setdefault(bucket, [])
        for c in clusters:
            links = [_same(m["row"], r) for m in c]
            if all(links) and not (strong_only and "likely" in links):
                c.append({"row": r, "links": links})
                break
        else:
            clusters.append([{"row": r, "links": []}])
    groups = []
    for clusters in buckets.values():
        for c in clusters:
            if len(c) > 1:
                weak = any("likely" in m["links"] for m in c)
                groups.append({"rows": [m["row"] for m in c], "strength": "likely" if weak else "strong"})
    return groups


def _history(conn, job_id: str) -> bool:
    return bool(conn.execute("SELECT 1 FROM documents WHERE job_id=? UNION ALL SELECT 1 FROM actions "
                             "WHERE job_id=? AND actor NOT IN ('dedupe','discover') LIMIT 1", (job_id, job_id)).fetchone())


def _keeper(conn, rows):
    def rank(r):
        has_fit = conn.execute("SELECT 1 FROM fit WHERE job_id=?", (r["id"],)).fetchone() is not None
        return (not _history(conn, r["id"]), not discover.parse_ats_url(r["url"] or ""),
                not discover.posting_key(r["url"]),
                not has_fit, r["first_seen"] or "")
    return min(rows, key=rank)


def merge_group(conn, rows) -> str:
    keep = _keeper(conn, rows)
    others = [r for r in rows if r["id"] != keep["id"]]
    fills = {c: next((o[c] for o in others if o[c] not in (None, "")), None)
             for c in FILL if keep[c] in (None, "")}
    fills = {c: v for c, v in fills.items() if v is not None}
    if discover.pay_fields(keep)[:2] == (None, None):
        pay = next((discover.pay_fields(o) for o in others if discover.pay_fields(o)[:2] != (None, None)), None)
        if pay:
            fills.update(zip(discover.PAY_FIELDS, pay))
    first = min([r["first_seen"] for r in rows if r["first_seen"]] or [keep["first_seen"]])
    active = max(r["active"] or 0 for r in rows)
    sets = ", ".join(f"{c}=?" for c in fills)
    conn.execute(f"UPDATE jobs SET {sets + ', ' if sets else ''}first_seen=?, active=? WHERE id=?",
                 (*fills.values(), first, active, keep["id"]))
    keep_fit = conn.execute("SELECT 1 FROM fit WHERE job_id=?", (keep["id"],)).fetchone()
    for o in others:
        if keep_fit:
            conn.execute("DELETE FROM fit WHERE job_id=?", (o["id"],))
        else:
            moved = conn.execute("UPDATE fit SET job_id=? WHERE job_id=?", (keep["id"], o["id"])).rowcount
            if moved:
                keep_fit = True
                if o["status"] in ("scored", "shortlisted", "skipped", "blocked") and keep["status"] == "discovered":
                    conn.execute("UPDATE jobs SET status=? WHERE id=?", (o["status"], keep["id"]))
        for table in ("documents", "actions", "followups", "contacts"):
            conn.execute(f"UPDATE {table} SET job_id=? WHERE job_id=?", (keep["id"], o["id"]))
        conn.execute("DELETE FROM jobs WHERE id=?", (o["id"],))
        conn.execute("INSERT INTO actions (job_id, actor, action, detail, at) VALUES (?,?,?,?,?)",
                     (keep["id"], "dedupe", "merged", f"{o['id']} ({o['source']})", core.now()))
        core.log_decision("dedupe", keep["id"], "merged",
                          f"{o['id']} from {o['source']} merged into {keep['id']} from {keep['source']}",
                          [o["url"] or ""])
    conn.commit()
    return keep["id"]


def run(conn=None, dry_run: bool = False, strong_only: bool = False, likely: bool = False) -> dict:
    """Merge strong matches; likely ones (same company, title and city) only with `likely`."""
    conn = conn or core.connect()
    merged, skipped = [], []
    for g in find_groups(conn, strong_only):
        rows = g["rows"]
        busy = [r["id"] for r in rows if _history(conn, r["id"])]
        item = {"ids": [r["id"] for r in rows], "strength": g["strength"],
                "label": f"{rows[0]['title']}, {rows[0]['company']}",
                "sources": sorted({r["source"] or "?" for r in rows})}
        if len(busy) > 1:
            skipped.append(item | {"reason": "more than one has documents or recorded actions"})
            continue
        if g["strength"] == "likely" and not likely and not dry_run:
            skipped.append(item | {"reason": "likely match; check it, then rerun with --likely"})
            continue
        if not dry_run:
            item["kept"] = merge_group(conn, rows)
        merged.append(item)
    return {"merged": merged, "skipped": skipped}

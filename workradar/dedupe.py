"""Cross-source duplicates and reposts. Conservative: when unsure, keep adverts separate.

* Employer known: same employer + same normalised title + same town = one probable group.
* Agency advert with the client hidden: grouped only with the SAME agency's adverts (same title,
  town and rate). Two agencies with "Business Analyst, London" are never merged: they may be
  different clients.
* Cross-source: the same employer or agency, the same title, on two different sources (e.g. an agency's
  own site and Reed, or Jooble and the employer's own board). Joined only when the towns agree, or the
  rates agree, or one side gives no real town ("United Kingdom", blank). Never when both rates are known
  and differ, and never two different organisations.
* Repost: same source, new advert id, same employer/agency + title + town, appearing within
  30 days of the earlier one leaving the listing.
"""
import re

from . import db as D

STOP = re.compile(r"\b(senior|snr|sr|junior|jr|lead|principal|contract|contractor|interim|freelance|remote|hybrid|"
                  r"outside ir35|inside ir35|ir35|\d+ months?|urgent|immediate start)\b|[^a-z0-9 ]", re.I)


def norm_title(t):
    t = STOP.sub(" ", (t or "").lower())
    return " ".join(t.split())


def norm_org(n):
    n = re.sub(r"\b(ltd|limited|plc|llp|group|uk|inc|the)\b|[^a-z0-9 ]", " ", (n or "").lower())
    return " ".join(n.split())


def town(loc):
    loc = (loc or "").lower()
    if "remote" in loc:
        return "remote"
    return re.split(r"[,(/|-]", loc)[0].strip()


def key(j):
    emp = norm_org(j["employer_name"]) if j["employer_name"] else ""
    if emp:
        return "e:" + D.sha(emp, norm_title(j["title"]), town(j["location"]))
    ag = norm_org(j["agency_name"]) or j["source_id"]
    return "a:" + D.sha(ag, norm_title(j["title"]), town(j["location"]), j["rate_min"], j["rate_max"])


VAGUE = {"", "uk", "united kingdom", "gb", "great britain", "england", "global", "remote", "worldwide", "europe", "emea"}


def _org(j):
    return norm_org(j["employer_name"] or j["agency_name"] or "")


def _same_org(a, b):
    """Same organisation: equal names, or one name is the other plus extra words ("reed" / "reed technology")."""
    if not a or not b:
        return False
    return a == b or (a + " ").startswith(b + " ") or (b + " ").startswith(a + " ")


def _place(j):
    t = town(j["location"])
    return "" if t in VAGUE else t


def _rate(j):
    return j["rate_min"] if j["rate_min"] is not None else j["rate_max"]


def _compatible(a, b):
    ra, rb = _rate(a), _rate(b)
    if ra is not None and rb is not None and abs(ra - rb) > 0.5:
        return False
    ta, tb = _place(a), _place(b)
    if ra is not None and ra == rb:
        return True
    if not ta or not tb:
        return True
    return ta == tb or ta in tb or tb in ta


def cross_source(rows, base):
    """Union-find over the per-key groups, joining the same advert seen on different sources.
    base: {job_id: key}. Returns {key: root key}; all adverts sharing a key move together."""
    parent = {}

    def find(k):
        while parent.get(k, k) != k:
            parent[k] = parent.get(parent[k], parent[k])
            k = parent[k]
        return k

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            lo, hi = sorted((ra, rb))     # smallest key wins, so the group id is stable run to run
            parent[hi] = lo

    by_title = {}
    for r in rows:
        nt = norm_title(r["title"])
        if nt and _org(r):
            by_title.setdefault(nt, []).append(r)
    for members in by_title.values():
        if len(members) < 2 or len({m["source_id"] for m in members}) < 2:
            continue
        for i, a in enumerate(members):
            best = {}
            for b in members[i + 1:]:
                if b["source_id"] == a["source_id"] or not _same_org(_org(a), _org(b)) or not _compatible(a, b):
                    continue
                # a vague advert ("United Kingdom") joins one partner per source, preferring a UK one
                prev = best.get(b["source_id"])
                uk = bool(re.search(r"\b(uk|united kingdom|london|england|gb)\b", (b["location"] or "").lower()))
                if prev is None or (uk and not prev[1]):
                    best[b["source_id"]] = (b, uk)
            for b, _ in best.values():
                union(base[a["job_id"]], base[b["job_id"]])
    return {k: find(k) for k in set(base.values())}


def assign(db):
    rows = db.execute("SELECT job_id, source_id, title, location, employer_name, agency_name, rate_min, rate_max, "
                      "first_detected_at, listing_status, dup_group FROM jobs").fetchall()
    base = {r["job_id"]: key(r) for r in rows}
    live = [r for r in rows if r["listing_status"] == "listed"]
    joined = cross_source(live, base)
    groups = {}
    for r in rows:
        groups.setdefault(joined[base[r["job_id"]]], []).append(r)
    changed = 0
    for k, members in groups.items():
        gid = k if len(members) > 1 else None
        for m in members:
            if m["dup_group"] != gid:
                db.execute("UPDATE jobs SET dup_group=? WHERE job_id=?", (gid, m["job_id"]))
                changed += 1
        # reposts: within one source, a newer advert after an older one stopped being listed
        by_src = {}
        for m in sorted(members, key=lambda x: x["first_detected_at"]):
            by_src.setdefault(m["source_id"], []).append(m)
        for lst in by_src.values():
            for older, newer in zip(lst, lst[1:]):
                if older["listing_status"] != "listed" and newer["listing_status"] == "listed":
                    gap = (D.parse(newer["first_detected_at"]) - D.parse(older["first_detected_at"])).days
                    if gap <= 60:
                        cur = db.execute("UPDATE jobs SET repost_of=? WHERE job_id=? AND repost_of IS NULL", (older["job_id"], newer["job_id"]))
                        if cur.rowcount:
                            db.execute("INSERT INTO job_changes(job_id,at,kind,old_value,new_value) VALUES(?,?,?,?,?)",
                                       (newer["job_id"], D.iso(D.now()), "repost", older["job_id"], newer["job_id"]))
    return changed

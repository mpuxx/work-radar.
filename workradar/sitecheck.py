"""Check the site before it goes live. If this fails, the deploy is skipped and the last good site stays up.

  python -m workradar.sitecheck            # checks web/
Fails when: the page or a data file is missing or unreadable, or there are fewer than MIN_JOBS listed jobs
(a broken export or a database that lost its jobs would otherwise publish an empty site).
"""
import json
import sys
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"
MIN_JOBS = 500


def problems(web=WEB, min_jobs=MIN_JOBS):
    out = []
    page = web / "index.html"
    if not page.exists() or "<script>" not in page.read_text(encoding="utf-8"):
        out.append("web/index.html is missing or has no app script")
    data = {}
    for name in ("jobs", "status", "sources"):
        try:
            data[name] = json.loads((web / "data" / f"{name}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            out.append(f"data/{name}.json can't be read: {e}")
    jobs = data.get("jobs")
    if isinstance(jobs, list):
        listed = [j for j in jobs if j.get("listing_status") == "listed"]
        if len(listed) < min_jobs:
            out.append(f"only {len(listed)} listed jobs (need at least {min_jobs})")
        if listed and not any(j.get("fit", 0) > 0 for j in listed):
            out.append("no job fits the shortlist")
    return out


if __name__ == "__main__":
    p = problems()
    for x in p:
        print("SITE CHECK FAILED:", x)
    if not p:
        print("site check ok")
    sys.exit(1 if p else 0)

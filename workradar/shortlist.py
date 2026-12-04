"""Fit score for the daily shortlist: how well a job fits the owner (pilot customer #1, Mike).

His areas (2 Dec 2026): AI roles, business analysis, media and broadcast, digital, design ops (UK, Europe, remote),
Scrum Master and agile. He is a contractor, so permanent roles never make the shortlist.
The score is 0 to 100. 0 means "not for this shortlist". Every point comes with a plain reason the app shows.
Applied jobs are left out in the app, because what he applied to is kept on his device.
"""
import datetime as dt
import re

from .taxonomy import classify

# Title -> area. First match wins, so the most specific areas come first.
AREAS = [
    ("Scrum and agile", 40, re.compile(r"\bscrum\b|\bagile\b|\bsafe\b|release train|\bRTE\b|delivery coach|team coach|iteration manager|ways of working|kanban", re.I)),
    ("Business analysis", 40, None),   # taxonomy family "Business analysis"
    ("Design ops", 40, None),
    ("Media and broadcast", 36, None),
    ("AI", 36, None),                  # taxonomy family "AI & automation", minus build roles (below)
    ("Delivery", 30, re.compile(r"delivery (manager|lead)|head of delivery|digital delivery", re.I)),
    ("Digital", 30, None),             # taxonomy family "Digital, content & CMS"
    ("Delivery", 24, None),            # the rest of "Delivery & agile": project and programme managers
]
FAMILY_AREA = {"Business analysis": "Business analysis", "Design ops": "Design ops", "Media & broadcast": "Media and broadcast",
               "AI & automation": "AI", "Digital, content & CMS": "Digital", "Delivery & agile": "Delivery"}
# Build roles: AI engineers, developers and scientists are not his work.
BUILD_RX = re.compile(r"engineer|developer|scientist|researcher|\bML\b|machine learning|mlops|llmops|architect|programmer|"
                      r"data science|\bSRE\b|devops|software|full[ -]?stack|back[ -]?end|front[ -]?end|infrastructure|"
                      r"sales|account (executive|manager)|recruit|talent|intern\b|graduate|junior|apprentice|assistant|coordinator|administrator|"
                      r"contributor|annotat|tutor|trainer|copywriter|writer|service delivery|support", re.I)
AI_TITLE_RX = re.compile(r"(?<![A-Za-z0-9])(AI|GenAI|LLM|agentic|copilot|artificial intelligence|generative)(?![A-Za-z0-9])", re.I)
MEDIA_TEXT_RX = re.compile(r"\b(broadcast|broadcaster|BBC|ITV|Sky|Channel 4|Channel 5|streaming|media|publisher|newsroom)\b")

CONTRACT_POINTS = {"Day-rate contract": (25, "Day-rate contract"), "Contract, type not stated": (16, "Contract"),
                   "Fixed-term employment": (10, "Fixed-term"), "Temporary": (10, "Temporary")}


def area(title, family=None):
    """(area name, points) for a title in his areas, or (None, 0)."""
    if not title or BUILD_RX.search(title):
        return None, 0
    fam = family or classify(title)[0]
    mine = FAMILY_AREA.get(fam)
    for name, pts, rx in AREAS:
        if rx is not None:
            if rx.search(title) and (name != "Delivery" or mine == "Delivery"):
                return name, pts
        elif mine == name:
            return name, pts
    # An AI word in the title of a role in another family he does not cover ("AI Product Manager") still counts a little.
    if AI_TITLE_RX.search(title) and fam in ("Product", "Transformation & change"):
        return "AI", 26
    return None, 0


def age_days(job, now):
    t = job.get("published_at") or job.get("first_detected_at")
    if not t:
        return None
    try:
        d = dt.datetime.fromisoformat(str(t).replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return max(0.0, (now - d).total_seconds() / 86400)


def fit(job, now=None):
    """(score 0-100, [reasons]). Score 0: not on the shortlist."""
    now = now or dt.datetime.now(dt.timezone.utc)
    if job.get("engagement") == "Permanent":
        return 0, []
    name, pts = area(job.get("title"), job.get("family"))
    if not name:
        return 0, []
    score, why = pts, [f"{name} role" if name != "AI" else "AI role"]
    title = job.get("title") or ""
    if name in ("Business analysis", "Delivery", "Scrum and agile", "Digital") and AI_TITLE_RX.search(title):
        score += 8
        why[0] = f"AI + {name.lower() if name != 'Scrum and agile' else 'agile'} role"
    elif name != "AI" and job.get("ai"):
        score += 3
        why.append("Mentions AI")
    if name != "Media and broadcast" and MEDIA_TEXT_RX.search(" ".join(filter(None, [title, job.get("employer_name") or ""]))):
        score += 4
        why.append("Media company")
    pts, label = CONTRACT_POINTS.get(job.get("engagement"), (4, None))
    score += pts
    if label:
        why.append(label)
    if job.get("currency") == "GBP" and job.get("pay_period") == "day" and (job.get("rate_max") or job.get("rate_min")):
        top = job.get("rate_max") or job.get("rate_min")
        score += 8 + (4 if top >= 500 else 0)
        lo, hi = job.get("rate_min"), job.get("rate_max")
        why.append(f"£{int(lo)}" + (f" to £{int(hi)}" if hi and lo and hi != lo else "") + " a day")
    if job.get("ir35") == "Outside IR35":
        score += 6
        why.append("Outside IR35")
    att = job.get("attendance") or ""
    if att == "Remote":
        score += 6
        why.append("Remote")
    elif att.startswith("Hybrid"):
        score += 4
        why.append("Hybrid")
    age = age_days(job, now)
    if age is not None:
        if age < 1:
            score += 10
            why.append("New today")
        elif age < 3:
            score += 6
        elif age < 7:
            score += 2
    if job.get("source_kind") in ("employer", "agency"):
        score += 3
    if job.get("stale"):
        score -= 20
    return max(1, min(100, score)), why

"""Role families and search terms. One list drives: job-board queries, title matching, families in the app.

Matching is on the job TITLE, as a whole phrase (word boundaries, hyphens/spaces interchangeable).
No loose keywords: "architect" alone is not a term (building architects), nor "designer" alone (interiors, fashion).
A title belongs to the first family whose term it contains, so put specific families first.
"""
import re

FAMILIES = [
    # Business analysis comes first: "AI Business Analyst", "Salesforce BA" and "Business/Data Analyst" are BA roles.
    ("Business analysis", [
        "business analyst", "technical business analyst", "business systems analyst", "business process analyst",
        "requirements analyst", "process analyst", "functional analyst", "systems analyst", "data business analyst",
        "business analysis", "product analyst",
    ]),
    # Design ops: checked before Delivery, so "Design Program Manager" is Design ops, not a generic programme manager.
    ("Design ops", [
        "DesignOps", "design ops", "design operations", "ResearchOps", "research ops", "UX research operations",
        "user research operations", "design program manager", "design programme manager", "design project manager",
        "design delivery manager", "design delivery lead", "design producer", "UX producer", "creative operations",
        "creative ops", "studio operations", "design studio manager", "design enablement", "design systems manager",
        "design system lead", "design systems lead", "head of design operations", "design governance", "design portfolio manager",
        "design team coordinator", "creative project manager", "creative program manager",
        "creative programme manager", "design strategist", "design practice manager", "design chief of staff",
        "UX operations", "UX ops", "content operations", "brand operations",
    ]),
    ("AI & automation", [
        "AI engineer", "AI product manager", "AI consultant", "AI strategist", "AI lead", "head of AI", "AI transformation",
        "AI governance", "AI ethics", "AI adoption", "AI specialist", "AI solutions", "generative AI", "GenAI", "LLM",
        "prompt engineer", "conversational designer", "conversation designer", "conversational AI", "chatbot", "machine learning",
        "ML engineer", "MLOps", "applied scientist", "automation engineer", "automation lead", "intelligent automation", "RPA",
        "Power Automate", "UiPath", "Copilot", "AI product owner", "AI delivery manager", "AI project manager",
        "AI programme manager", "AI program manager", "AI analyst", "AI architect", "AI researcher", "AI enablement",
        "AI change", "AI operations", "AI risk", "responsible AI", "AI policy", "AI assurance", "AI agent", "agentic",
        "AI automation", "LLMOps", "AI platform", "AI",
    ]),
    # Media & broadcast: the sector the owner works in. Checked before Delivery so a "Broadcast Project Manager" lands here.
    ("Media & broadcast", [
        "broadcast", "broadcasting", "media technology", "media operations", "media workflow", "media supply chain",
        "content supply chain", "media asset", "MAM", "playout", "OTT", "video platform", "video streaming", "streaming platform", "streaming product",
        "VOD", "video on demand", "post production", "post-production", "media services", "media solutions",
        "media systems", "media engineer", "media project manager", "media business analyst", "metadata manager",
        "metadata analyst", "metadata specialist",
        "rights management", "content rights", "audience data", "newsroom", "publishing systems",
        "media product", "media change", "media transformation",
    ]),
    ("Delivery & agile", [
        "delivery manager", "delivery lead", "head of delivery", "agile delivery", "scrum master", "agile coach", "agile lead",
        "project manager", "programme manager", "program manager", "portfolio manager", "PMO", "project coordinator",
        "project lead", "release manager", "Jira", "Atlassian", "implementation manager", "technical project manager",
        "digital project manager", "programme director", "project director", "agile project manager", "agile practitioner",
        "SAFe", "release train engineer", "RTE", "scrum lead", "scrum team lead", "team coach", "agile team facilitator",
        "iteration manager", "ways of working", "agile transformation", "Kanban", "delivery coach",
        "digital delivery", "head of agile", "agile programme manager", "agile PM",
    ]),
    ("Product", [
        "product owner", "product manager", "product lead", "head of product", "product director", "product operations",
        "product ops", "platform product", "technical product", "digital product",
    ]),
    ("Design, UX & research", [
        "service designer", "service design", "UX designer", "UI designer", "UX/UI", "UI/UX", "product designer",
        "interaction designer", "content designer", "UX writer", "UX researcher", "user researcher", "UX research",
        "design manager", "head of design", "design lead", "design director", "design system", "accessibility",
    ]),
    ("Architecture & consulting", [
        "solution architect", "solutions architect", "enterprise architect", "technical architect", "data architect",
        "integration architect", "cloud architect", "business architect", "security architect", "technical consultant",
        "solutions consultant", "solution consultant", "implementation consultant", "functional consultant",
    ]),
    ("Transformation & change", [
        "transformation manager", "transformation lead", "transformation director", "head of transformation",
        "digital transformation", "business transformation", "change manager", "change analyst", "change lead",
        "business change", "change management", "operating model", "process improvement", "continuous improvement",
        "business improvement", "operational excellence", "organisational design", "Lean Six Sigma", "Six Sigma",
    ]),
    ("Digital, content & CMS", [
        "CMS", "headless", "content management", "Contentful", "Sitecore", "AEM", "Adobe Experience Manager", "Drupal",
        "WordPress", "Umbraco", "Storyblok", "Optimizely", "digital producer", "web producer", "content manager",
        "content strategist", "content strategy", "digital content", "web manager", "digital manager", "ecommerce manager",
        "e-commerce manager", "Shopify", "digital lead", "digital consultant", "digital specialist", "digital analyst",
        "digital officer", "digital services", "digital product manager", "digital programme", "digital change",
        "digital strategy", "digital strategist", "head of digital", "digital director", "digital experience", "DXP", "website manager", "digital channels", "digital platforms",
    ]),
    ("MarTech & digital marketing", [
        "MarTech", "marketing technology", "marketing operations", "marketing automation", "CRM manager", "CRM consultant",
        "CRM lead", "Salesforce Marketing Cloud", "HubSpot", "Braze", "Marketo", "digital marketing", "performance marketing",
        "growth marketing", "SEO", "PPC", "paid media", "campaign manager", "marketing analyst", "customer data platform",
        "CDP", "Adobe Analytics", "Google Analytics", "personalisation", "personalization", "web analytics",
        "product marketing", "marketing manager", "head of marketing", "marketing lead", "marketing director", "paid social",
        "social media manager", "email marketing", "lifecycle marketing", "CRO",
    ]),
    ("Data & analytics", [
        "data analyst", "data scientist", "data engineer", "analytics engineer", "BI developer", "BI analyst",
        "business intelligence", "Power BI", "Tableau", "data product", "data governance", "data quality", "data migration",
        "insight analyst", "insights analyst", "analytics manager", "head of data", "data lead", "data strategy",
    ]),
    ("Platforms & business systems", [
        "Salesforce", "Dynamics 365", "Microsoft Dynamics", "ServiceNow", "SAP", "Workday", "Oracle Cloud", "NetSuite",
        "CRM", "ERP", "Pega", "Appian", "Power Platform", "SharePoint",
    ]),
]


def _rx(term):
    body = r"[\s\-/]*".join(re.escape(w) for w in re.split(r"[\s\-]+", term))
    return re.compile(r"(?<![A-Za-z0-9])" + body + r"(?![A-Za-z0-9])", re.I)


GENERIC = {"AI", "GenAI", "generative AI", "LLM", "machine learning", "Copilot", "automation engineer", "chatbot"}
TERM_RX = [(fam, term, _rx(term)) for fam, terms in FAMILIES for term in terms]

# Extra Business analysis patterns that a plain phrase can't express:
#  - "Business & Data Analyst", "Business/Systems Analyst", "Business Change Analyst", "Business Solutions Analyst"
#    (not "Business Intelligence Analyst" or "Business Operations Analyst": those are data / ops roles)
#  - "BA" as a word in capitals: "Senior BA", "Salesforce BA", "BA - Contract" (never "BA (Hons)")
_BA_MID = r"(?:data|systems?|process|change|solutions?|project|technical|functional|digital|IT|requirements|product|applications?|transformation)"
BA_EXTRA = [
    ("business analyst", re.compile(r"(?<![A-Za-z0-9])business(?:\s*(?:&|and|/|,|\+)\s*|\s+)(?:" + _BA_MID + r"\s*(?:&|and|/|,|\+)?\s*){1,2}analysts?(?![A-Za-z0-9])", re.I)),
    ("business analyst", re.compile(r"(?<![A-Za-z0-9&])BAs?(?![A-Za-z0-9&])(?!\s*\(?\s*Hons)")),
    ("requirements analyst", re.compile(r"(?<![A-Za-z0-9])requirements\s+(?:engineer|manager|lead)(?![A-Za-z0-9])", re.I)),
]
FAMILY_NAMES = [f for f, _ in FAMILIES]
ALL_TERMS = [t for _, terms in FAMILIES for t in terms]

# The owner's core areas (2 Dec 2026): job-board searches are spent only on these. Other families stay as title matches
# for employer and agency feeds, but aren't searched for on Reed / Jooble / Adzuna.
CORE_FAMILIES = ["Business analysis", "Design ops", "AI & automation", "Media & broadcast", "Delivery & agile", "Digital, content & CMS"]

# Job-board queries: whole terms, most specific first; tool names that are only meaningful in titles are left out.
_NOT_QUERIES = ("AI", "CRM", "SAP", "Jira", "Atlassian", "accessibility", "headless", "LLM", "CDP", "RTE", "MAM", "OTT", "VOD",
                "SAFe", "Kanban", "agentic", "broadcast", "broadcasting", "metadata manager", "DXP", "agile PM")
SEARCH_TERMS = [t for fam, terms in FAMILIES if fam in CORE_FAMILIES for t in terms if t not in _NOT_QUERIES] + \
               ["broadcast business analyst", "broadcast project manager", "broadcast technology", "SAFe scrum master",
                "agentic AI", "Jira administrator", "headless CMS"]
SEARCH_TERMS = list(dict.fromkeys(SEARCH_TERMS))


def classify(title):
    """(family, term) for a title, or (None, None). Longest matching term wins within the first family that matches."""
    if not title:
        return None, None
    for term, rx in BA_EXTRA:
        if rx.search(title):
            hits = [t for f, t, r in TERM_RX if f == "Business analysis" and r.search(title)]
            return "Business analysis", max(hits, key=len) if hits else term
    for generic_pass in (False, True):  # broad terms ("AI", "machine learning") only decide when nothing more specific matches
        for fam, terms in FAMILIES:
            hits = [t for f, t, rx in TERM_RX if f == fam and (t in GENERIC) == generic_pass and rx.search(title)]
            if hits:
                return fam, max(hits, key=len)
    return None, None


def batch(terms, size, slot):
    """Rotate through terms: batch `slot` of `size` (wraps round)."""
    if not terms:
        return []
    n = max(1, (len(terms) + size - 1) // size)
    i = slot % n
    return terms[i * size:(i + 1) * size]


# Business analysis is the owner's priority: these are searched on every job-board run (with extra pages), before the
# rotating batch of all other terms. Title matching above still decides what is kept.
BA_PRIORITY = [
    "business analyst", "BA", "business analysis", "AI business analyst", "digital business analyst", "senior business analyst",
    "lead business analyst", "technical business analyst", "data business analyst", "business systems analyst",
    "AI BA", "GenAI business analyst", "generative AI business analyst", "AI ML business analyst", "machine learning business analyst",
    "data and AI business analyst", "AI product analyst", "AI analyst", "AI transformation business analyst",
    "AI automation business analyst", "intelligent automation business analyst", "LLM business analyst", "Copilot business analyst",
    "AI solutions analyst", "AI requirements analyst", "agentic AI business analyst", "AI data analyst", "AI governance analyst",
    "business process analyst", "systems analyst", "requirements analyst", "functional analyst", "process analyst",
    "agile business analyst", "product analyst", "business change analyst", "CRM business analyst", "Salesforce business analyst",
    "ERP business analyst", "SAP business analyst", "Dynamics business analyst", "ServiceNow business analyst",
    "data migration business analyst", "regulatory business analyst", "finance business analyst", "insurance business analyst",
    "payments business analyst", "public sector business analyst", "NHS business analyst", "GDS business analyst",
]
BA_CORE = 30   # the first 30 (incl. every AI BA variant) are searched every run; the narrower ones after them rotate a few per run


def ba_terms(slot, extra=5):
    """Priority queries for this run: core BA terms, a rotating handful of narrower BA terms, and the Design ops terms."""
    return BA_PRIORITY[:BA_CORE] + batch(BA_PRIORITY[BA_CORE:], extra, slot) + DESIGNOPS_PRIORITY


# Design ops is rare in the UK: these are searched every run too (one page each), on top of the rotating batch.
DESIGNOPS_PRIORITY = ["design operations", "DesignOps", "design ops", "design program manager", "design programme manager",
                      "design producer", "creative operations", "research operations"]

# How many result pages to read per board query for the broadest BA terms (others get one page).
BA_PAGES = {"business analyst": 10, "BA": 4, "AI business analyst": 4, "AI analyst": 2, "AI BA": 2, "business analysis": 3, "senior business analyst": 3, "systems analyst": 3,
            "digital business analyst": 2, "technical business analyst": 2, "business systems analyst": 2,
            "lead business analyst": 2, "process analyst": 2}

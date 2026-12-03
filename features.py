"""
The "novelty" features, built on top of app.py:

1. Knowledge Decay   - every document has a shelf life by type; stale facts are flagged and owners nudged
2. Vendor Truth Check - compare a new vendor quote with what we've actually paid before
3. Lessons Radar     - describe an event plan, get warnings from past events you didn't ask about
4. Trap documents    - honeypot + prompt-injection files; see secure_retrieve() / leak_check() in app.py
"""

import re
from collections import defaultdict

from app import (ROLE_CLEARANCE, SECURITY_RULES, STR, BM25Index, as_list, obj_schema, call_llm, chunk_document,
                 leak_check, load_documents, looks_like_injection, parse_json, secure_retrieve,
                 source_tag, today, verify_quotes)


# ================================================================ 1. Knowledge Decay

def decay_report(docs):
    """Which documents are past their shelf life, and who should re-check them."""
    rows = [d for d in docs if not d["trap"]]  # trap files are security fixtures, not knowledge
    order = {"stale": 0, "ageing": 1, "fresh": 2, "unknown": 3}
    rows.sort(key=lambda d: (order[d["fresh"]["status"]], -(d["fresh"]["age_months"] or 0)))
    nudges = defaultdict(list)
    for d in rows:
        if d["fresh"]["status"] == "stale":
            nudges[d["owner"]].append(d)
    return {"rows": rows, "nudges": dict(nudges)}


def render_decay(report):
    lines = [f"Knowledge Decay report — {today().isoformat()}", ""]
    for d in report["rows"]:
        f = d["fresh"]
        lines.append(f'{f["badge"]:<24} {d["id"]}: {d["title"]}  [{d["type"]}, shelf life '
                     f'{f["shelf_life"]} mo, review due {f["review_due"]}, owner: {d["owner"]}]')
    lines += ["", "Nudges to send:"]
    for owner, ds in report["nudges"].items():
        titles = "; ".join(d["title"] for d in ds)
        lines.append(f"  → {owner}: please re-confirm {len(ds)} document(s): {titles}")
    return "\n".join(lines)


# ================================================================ 2. Vendor Truth Check

def parse_rupees(text):
    """'₹1,20,000' / '65000' / 'Rs 55,000' -> int. Handles Indian digit grouping."""
    m = re.search(r"\d[\d,]*", str(text))
    return int(m.group(0).replace(",", "")) if m else None


QUOTE_PROMPT = """You extract a vendor's price history from company documents. Today is {today}.
From the SOURCES, list every day-rate price mentioned for the vendor "{vendor}".
For each price give:
- "rate": the number in rupees per day (integer, no commas)
- "kind": "list_rate" (rate sheet / standard rate), "quoted" (what they asked), "negotiated"
  (what we actually agreed/paid), or "revised_rate" (a new standard rate going forward)
- "effective": "YYYY-MM" when this price applied (use the document date if no other date is given)
- "context": a few words saying where this price comes from, in your own words from that source
- "doc": the doc id, and "quote": exact words from that doc containing the price
Read EVERY source: a price can be hidden inside an event recap sentence, not only in the rate sheet.
Use ONLY the sources. Reply with ONLY a JSON object: {{"prices": [ ...one object per price... ]}}
(use {{"prices": []}} if there are none).

{security}"""


PRICES_SCHEMA = obj_schema({"prices": {"type": "array", "items": obj_schema({
    "rate": {"type": "integer"},
    "kind": {"enum": ["list_rate", "quoted", "negotiated", "revised_rate"]},
    "effective": STR, "context": STR, "doc": STR, "quote": STR})}})

WARNINGS_SCHEMA = obj_schema({"warnings": {"type": "array", "items": obj_schema({
    "warning": STR, "what_happened": STR, "action": STR, "deadline": STR,
    "severity": {"enum": ["high", "medium", "low"]}, "doc": STR, "quote": STR})}})


def check_quote(vendor, quoted, docs=None, role="staff"):
    docs = docs or load_documents()
    quoted = parse_rupees(quoted)
    if not quoted:
        raise ValueError("Give the quoted day rate as a number, e.g. 65000")
    allowed = ROLE_CLEARANCE[role]
    # exact vendor-name match is more precise than BM25 for this job
    chunks = [(d, t) for d in docs if d["sensitivity"] in allowed
              for t in chunk_document(d) if vendor.lower() in t.lower() and not looks_like_injection(t)]
    if not chunks:
        return {"vendor": vendor, "quoted": quoted, "history": [],
                "verdict": f"No price history for '{vendor}' in the documents you can access."}

    sources = "\n\n".join(source_tag(d, t) for d, t in chunks)
    raw = call_llm(QUOTE_PROMPT.format(today=today().isoformat(), vendor=vendor,
                                          security=SECURITY_RULES), f"SOURCES:\n{sources}",
                   json_mode=PRICES_SCHEMA)
    if leak_check(raw, role, f"check-quote {vendor}"):
        return {"vendor": vendor, "quoted": quoted, "history": [], "verdict": "🚨 Withheld."}
    history = verify_quotes(as_list(parse_json(raw)), docs)
    for h in history:  # small models sometimes skip fields or send "₹55,000" as text
        h["rate"] = parse_rupees(h.get("rate")) or 0
        for k in ("kind", "effective", "context", "quote"):
            h[k] = str(h.get(k) or "?")
    # a price only counts if the quote is real AND the number is actually inside the quote
    for h in history:
        h["verified"] = h["verified"] and str(h["rate"]) in h["quote"].replace(",", "")
    good = [h for h in history if h["verified"]]
    return {"vendor": vendor, "quoted": quoted, "history": history, **compare(quoted, good)}


def compare(quoted, history):
    """Pure arithmetic, no LLM: how does the new quote compare with what we know?"""
    if not history:
        return {"verdict": "No verified prices to compare against."}
    paid = [h for h in history if h["kind"] == "negotiated"]
    standard = [h for h in history if h["kind"] in ("list_rate", "revised_rate")]
    latest = max(standard, key=lambda h: h["effective"]) if standard else None
    best = min(paid, key=lambda h: h["rate"]) if paid else None

    def pct(a, b):
        return round((a - b) / b * 100)

    points = []
    if latest:
        points.append(f'Latest standard rate we know: ₹{latest["rate"]:,}/day '
                      f'(from {latest["effective"]}, {latest["doc"]}) → this quote is '
                      f'{pct(quoted, latest["rate"]):+d}%.')
    if best:
        points.append(f'Best price we have actually paid: ₹{best["rate"]:,}/day '
                      f'({best["context"]}, {best["doc"]}) → this quote is {pct(quoted, best["rate"]):+d}%.')
    if best and quoted > best["rate"]:
        verdict = (f'Push back: ask for ₹{best["rate"]:,}/day, which we got before '
                   f'({best["context"]}).')
    elif latest and quoted > latest["rate"]:
        verdict = "Above the latest standard rate we know: ask why before accepting."
    else:
        verdict = "In line with or below what we've paid before: fair quote."
    return {"verdict": verdict, "points": points}


def render_quote_check(r):
    lines = [f'Vendor Truth Check — {r["vendor"]} quoted ₹{r["quoted"]:,}/day', ""]
    for h in r["history"]:
        mark = "✓" if h["verified"] else "⚠ unverified, ignored"
        lines.append(f'  {h["effective"]}  ₹{h["rate"]:>8,}  {h["kind"]:<13} {h["context"]}  '
                     f'— {h["doc"]} [{h["fresh"]}] {mark}')
    lines += [""] + r.get("points", []) + [f'Verdict: {r["verdict"]}']
    return "\n".join(lines)


# ================================================================ 3. Lessons Radar

RADAR_PROMPT = """You are a senior producer reviewing a colleague's event plan. Today is {today}.
The planner has NOT asked about risks. Using ONLY the past-event SOURCES, list the warnings they
should hear before they start: problems that happened at similar past events, rules that apply, and
vendors who did well or badly. Only include a warning if it plausibly applies to THIS plan
(same city, season, audience, industry or event type). Do not invent lessons.

Reply with ONLY a JSON object {{"warnings": [ ... ]}} (empty list if nothing applies). Give 2-5 warnings,
each an object with ALL of these keys:
{{"warning": "short headline",
  "what_happened": "what happened last time, with numbers",
  "action": "what to do now",
  "deadline": "when to do it, relative to the event (e.g. '3 weeks before')",
  "severity": "high"|"medium"|"low",
  "doc": "Doc N", "quote": "exact words from that doc"}}

{security}"""


def radar(plan, docs=None, role="staff"):
    docs = docs or load_documents()
    hits, _ = secure_retrieve(BM25Index(docs), plan, role, k=12, min_score=0.3,
                              doc_filter=lambda d: d["type"] in ("event_recap", "policy"))
    # whole documents of the top 3 matching events/policies: lessons need full context
    picked = []
    for _, c in hits:
        if c["doc"] not in picked and not looks_like_injection(c["doc"]["body"]):
            picked.append(c["doc"])
    picked = picked[:3]
    if not picked:
        return {"plan": plan, "warnings": [], "based_on": []}

    sources = "\n\n".join(source_tag(d, d["body"]) for d in picked)
    raw = call_llm(RADAR_PROMPT.format(today=today().isoformat(), security=SECURITY_RULES),
                      f"SOURCES:\n{sources}\n\nNEW EVENT PLAN: {plan}", json_mode=WARNINGS_SCHEMA)
    if leak_check(raw, role, plan):
        return {"plan": plan, "warnings": [], "based_on": [], "withheld": True}
    warnings = verify_quotes(as_list(parse_json(raw)), docs)
    for w in warnings:
        for k in ("warning", "what_happened", "action", "deadline", "severity", "quote", "doc"):
            w[k] = str(w.get(k) or "?")
    rank = {"high": 0, "medium": 1, "low": 2}
    warnings.sort(key=lambda w: rank.get(w.get("severity"), 3))
    return {"plan": plan, "warnings": warnings, "based_on": [f'{d["id"]}: {d["title"]}' for d in picked]}


def render_radar(r):
    icon = {"high": "🔴", "medium": "🟠", "low": "🟡"}
    lines = [f'Lessons Radar — "{r["plan"]}"', ""]
    if r.get("withheld"):
        return "\n".join(lines + ["🚨 Withheld (trap data detected)."])
    if not r["warnings"]:
        return "\n".join(lines + ["No relevant lessons from past events."])
    for i, w in enumerate(r["warnings"], 1):
        mark = "✓ verified" if w["verified"] else "⚠ quote not found"
        lines += [f'{i}. {icon.get(w["severity"], "•")} {w["warning"]}',
                  f'   Last time: {w["what_happened"]}',
                  f'   Do now: {w["action"]} (deadline: {w["deadline"]})',
                  f'   Source: {w["doc"]} {w["title"]} [{w["fresh"]}] — "{w["quote"]}" [{mark}]', ""]
    lines.append("Based on: " + "; ".join(r["based_on"]))
    return "\n".join(lines)

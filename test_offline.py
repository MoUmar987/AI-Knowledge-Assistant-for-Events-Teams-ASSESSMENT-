"""Checks that need no API key: search, chunking, freshness, quote verification, 'not found'.
Run:  python test_offline.py"""
import os
os.environ["TODAY"] = "2026-12-03"
import app

docs = app.load_documents()
search = app.Search(docs)
passed = 0


def check(name, cond):
    global passed
    assert cond, name
    passed += 1
    print("  ✓", name)


top_doc = lambda q: search.top(q)[0][1]["doc"]["id"]
check("Jaipur sound question finds the rate sheet or Jaipur recap", top_doc("Which sound vendor did we use for the Jaipur event?") in ("Doc 2", "Doc 3"))
check("advance payment question finds the payment policy", top_doc("What is our policy on advance payments to new vendors?") == "Doc 1")
check("Goa monsoon question finds the Goa recap", top_doc("300-person offsite in Goa in monsoon") == "Doc 4")
check("pharma question finds the pharma recap", top_doc("past work for a pharma client launch") == "Doc 5")
check("policy is kept whole, so the ₹50,000 rule is never cut off", "50,000" in app.chunk(docs[0])[0] and "20%" in app.chunk(docs[0])[0])
check("rate sheet is split into one row per passage", len(app.chunk(docs[1])) == 5)
check("2024 rate sheet is stale (35 of 12 months)", docs[1]["fresh"]["status"] == "stale")
check("2025 Jaipur recap is ageing, not stale", docs[2]["fresh"]["status"] == "ageing")
check("real quote is verified", app.quote_is_real("we negotiated ₹55,000 per day for two days", docs[2]))
check("quoting a document's title counts as verified", app.quote_is_real(docs[4]["title"], docs[4]))
check("invented quote is rejected", not app.quote_is_real("we negotiated ₹40,000 per day", docs[2]))
app.call_gemini = lambda *a, **k: (_ for _ in ()).throw(AssertionError("model should not be called"))
check("unrelated question: 'not found' without calling the model", app.ask("wifi password xyz", docs, search)["found"] is False)
print(f"\nAll {passed} checks passed.")

"""Runs the 6 assessment questions + the stretch pitch, SCORES the answers, saves test_results.md.
Needs GEMINI_API_KEY in .env.   Run:  python run_tests.py"""
from app import MODEL, Search, ask, load_documents, pitch, show

# Each question with a simple automatic check of what a correct answer must contain
TESTS = [
    ("Which sound vendor did we use for the Jaipur event, and what did it cost?",
     lambda r: "SoundWave" in r["answer"] and "55,000" in r["answer"]),
    ("What is our policy on advance payments to new vendors?",
     lambda r: "20%" in r["answer"] and "50,000" in r["answer"]),
    ("A client wants a 300-person offsite in Goa in monsoon. What did we learn last time that we should tell them?",
     lambda r: "indoor" in r["answer"].lower() and "generator" in r["answer"].lower()),
    ("Who is the best photographer we have worked with in Hyderabad?",
     lambda r: r["found"] is False),
    ("What is the current day rate for Stagecraft Lights?",
     lambda r: "52,000" in r["answer"]),
    ("Find our past work for a pharma client launch.",
     lambda r: "cardiolog" in r["answer"].lower()),
]
BRIEF = ("A pharma company is launching a new diabetes drug and wants a launch event "
         "for 200 doctors in Bengaluru in February.")

docs = load_documents()
search = Search(docs)
out, score = [], 0
for i, (q, passes) in enumerate(TESTS, 1):
    r = ask(q, docs, search)
    ok = passes(r) and all(s["verified"] for s in r.get("sources", []))
    score += ok
    print(f"Q{i}: {'PASS' if ok else 'FAIL'}")
    out += [f"## Q{i}. {q}  {'✅ PASS' if ok else '❌ FAIL'}\n", "```", show(r), "```\n"]

print("Pitch...")
out += ["## Stretch: pitch outline\n", f"> Brief: {BRIEF}\n", pitch(BRIEF, docs)]
header = [f"# Test results (model: `{MODEL}`)\n", f"**Score: {score}/{len(TESTS)}** "
          "(a PASS needs the key facts in the answer AND every cited quote verified)\n"]
open("test_results.md", "w", encoding="utf-8").write("\n".join(header + out))
print(f"\nScore: {score}/{len(TESTS)}. Saved to test_results.md")

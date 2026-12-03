# Events knowledge assistant: prototype

Answers questions from the company's documents in `data/`. Every answer names its source with a quote that the code **checks** really exists in that document, and when the answer isn't in the documents it says so instead of guessing.

## Run it (4 steps)

1. `python3 -m venv .venv && source .venv/bin/activate` (Python 3.10+)
2. `pip install -r requirements.txt`
3. Get a free key at https://aistudio.google.com/apikey and create a file `.env` in this folder containing `GEMINI_API_KEY=your-key` (it's git-ignored, never commit it)
4. `python app.py "What is our policy on advance payments to new vendors?"`

More: `python run_tests.py` runs the 6 assessment questions, scores them and writes `test_results.md`. `python app.py --pitch "brief"` drafts a pitch outline. `python app.py --decay` shows which documents are stale. `python test_offline.py` runs 11 checks without a key.

## How it works (all in `app.py`, about 200 lines)

```
data/*.md ─► 1 LOAD (title, type, date) ─► 2 FRESH (how old vs shelf life)
         ─► 3 CHUNK (policies whole · table rows · 3-sentence groups) ─► 4 SEARCH (BM25 keywords)
question ─► top 6 passages ─► none? → "not found", no AI call
                          └─► 5 ASK Gemini: "answer only from these dated sources, quote exactly, JSON"
                               └─► 6 CHECK: is every quote really in the cited document? ✓ / ⚠
```

## Key decisions

- **Keyword search (BM25) instead of embeddings:** with 5 documents it's free, needs no extra service, and is easy to explain. At 6,000 files I'd add embeddings (hybrid search).
- **Quotes are checked by code, not trusted.** If the model "cites" something that isn't in the document, it's flagged ⚠.
- **Dates on every document (Knowledge Decay).** Rate sheets go stale after 12 months, policies after 24, recaps after 36. This is how Q5's catch is handled: the 2024 rate sheet (₹45,000) is stale, and a 2025 recap says ₹52,000.
- **Policies are never split up.** An earlier version split them into pieces and missed the ₹50,000 approval rule in Q2.

## Bonus

`../bonus-web-app/` is an extended version: a web interface with separate Staff / Manager / Admin sign-in, a vendor quote checker, a lessons radar, and prompt-injection security tests. It's not needed for the assessment.

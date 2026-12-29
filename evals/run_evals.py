"""Score labelled enquiries and report agreement. Uses the model if LLM_API_KEY is set, else rules."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import llm, qualify  # noqa: E402

cases = json.loads((Path(__file__).parent / "cases.json").read_text(encoding="utf-8"))
right = 0
for i, case in enumerate(cases, 1):
    facts = qualify.extract(case["message"])
    total, band, _ = qualify.score(facts, case.get("email"), None, case.get("company"))
    ok = band == case["band"]
    right += ok
    print(f"{i:2} {'ok  ' if ok else 'MISS'} expected={case['band']:5} got={band:5} score={total:3} via={facts.method}")
print(f"\n{right}/{len(cases)} correct ({'model' if llm.available() else 'rules only'})")

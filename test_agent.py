"""Two required test inputs, exercised against a running server.

Usage:
    # In one terminal:
    uvicorn app.main:app --reload
    # In another:
    python test_agent.py

This hits the live API and downloads both .docx files into outputs/.
"""
import sys
import urllib.request
import urllib.error
import json

BASE = "http://127.0.0.1:8000"

# 1) Standard business request.
STANDARD = "Create a project proposal to launch a customer feedback mobile app for a mid-sized retail company."

# 2) Complex request: ambiguous, multi-step, missing info, conflicting constraints.
COMPLEX = (
    "We need some kind of document for the leadership offsite next month about improving "
    "our onboarding. It should cover both the HR side and the engineering side, keep costs "
    "flat but also somehow speed things up, and honestly I'm not sure if it should be a plan "
    "or a report — you decide. Assume we have no budget details yet."
)


def call_agent(label: str, request: str) -> None:
    print(f"\n{'=' * 70}\n{label}\n{'=' * 70}")
    body = json.dumps({"request": request}).encode()
    req = urllib.request.Request(
        f"{BASE}/agent", data=body, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        print("HTTP error:", e.code, e.read().decode())
        return
    except urllib.error.URLError as e:
        print("Could not reach server. Is `uvicorn app.main:app` running?", e)
        sys.exit(1)

    print("Message      :", data["message"])
    print("Document type:", data["document_type"])
    print("Title        :", data["title"])
    print("Used real LLM:", data["used_llm"])
    print("\nAgent-generated plan:")
    for t in data["plan"]:
        print(f"  {t['id']}. {t['section_heading']}")
    print("\nAssumptions:")
    for a in data["assumptions"]:
        print("  -", a)
    print("\nReflection notes (self-check):")
    for n in data["reflection_notes"]:
        print("  -", n)

    # Download the generated Word document.
    filename = data["document_filename"]
    url = BASE + data["download_url"]
    with urllib.request.urlopen(url, timeout=60) as r:
        content = r.read()
    with open(f"outputs/{filename}", "wb") as f:
        f.write(content)
    print(f"\nSaved document -> outputs/{filename}  ({len(content):,} bytes)")


if __name__ == "__main__":
    call_agent("TEST 1 — STANDARD BUSINESS REQUEST", STANDARD)
    call_agent("TEST 2 — COMPLEX / AMBIGUOUS REQUEST", COMPLEX)

"""Behavioural evidence verification against the pinned spec.

A quote counts only if, after stripping, it is non-blank and literally
inside the spec section for the claimed rule (e.g. `## R1`). Ambiguity is
derived from the target: anything about cancelled-order loyalty points
(R5) yields needs_human because the spec is silent there. A heading or
unrelated section text never supports a claim.
"""
import hashlib
import re


def _section(spec_text: str, rule: str) -> str:
    bodies = []
    active = False
    for line in spec_text.splitlines():
        if line.startswith("## "):
            active = bool(re.match(r"^## +"+ re.escape(rule) + r"(?:\s|$)", line))
            if active:
                bodies.append([])
        elif active:
            bodies[-1].append(line)
    return "\n".join(bodies[0]) if len(bodies) == 1 else ""


def verify_quote(spec_text: str, quote: str, rule: str = "R1") -> bool:
    q = (quote or "").strip()
    if len(q) < 8:
        return False
    return q in _section(spec_text, rule)


def excerpt_sha(spec_text: str, quote: str, rule: str = "R1") -> str:
    return hashlib.sha256(quote.strip().encode()).hexdigest() if verify_quote(spec_text, quote, rule) else ""


def decide(spec_text: str, claim_quote: str, rule: str = "R1",
           subject: str = "") -> dict:
    if rule == "R5" or "cancel" in subject.lower():
        return {"verdict": "needs_human", "confidence": "LOW",
                "reason": "spec R5 is silent on cancelled orders"}
    if not verify_quote(spec_text, claim_quote, rule):
        return {"verdict": "needs_human", "confidence": "LOW",
                "reason": "quoted evidence not found in the claimed spec rule"}
    subj = subject.strip().split()[0] if subject.strip() else ""
    if subj and subj not in _section(spec_text, rule):
        return {"verdict": "needs_human", "confidence": "LOW",
                "reason": "subject not bound to the claimed spec rule"}
    return {"verdict": "killable", "confidence": "HIGH",
            "reason": f"quote verified inside spec {rule}"}

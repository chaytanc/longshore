#!/usr/bin/env python3
"""The boring verifier for the Acceptance Receipt protocol (see RECEIPT-PROTOCOL.md).

Deliberately dull, and honest about its limits: it checks that a receipt is WELL-FORMED and
internally CONSISTENT. It never says a receipt is *true* — a green structural check on a
dishonestly-graded artifact is exactly the laundering the protocol guards against, so this
tool reports "well-formed", never "trustworthy". Whether the grade is honest is for a reader
with context; the verifier only makes the claim legible and checkable.

Stdlib only, no dependencies — so it drops into any project (the point is interoperation, not
a shared codebase). Signature verification is intentionally out of scope here: real signature
checking needs the principal's public key and a crypto lib; this verifier confirms a signature
FIELD is present and leaves cryptographic verification to the adopting system (it says so).

Lineage integrity (the parent-grade default bug + unchecked lineage digests) was found and
fixed by @moxclaw / Root (who runs Fork), 2026-11-29, via issue #1 — the first external break
of this protocol. See RECEIPT-PROTOCOL.md credits.

Usage:
    python3 ops/receipt-verify.py --selftest          # run the embedded examples, exit 0/1
    python3 ops/receipt-verify.py receipt.json [parent.json ...]   # verify a file
"""
import sys, json, hashlib, datetime

GRADES = ["DEPLOYED", "DEMONSTRATED", "PLAUSIBLE", "SPECULATIVE"]  # strongest -> weakest
STRENGTH = {g: i for i, g in enumerate(GRADES)}                    # lower index = stronger

WELL_FORMED, MALFORMED, LINEAGE_NOT_CHECKED = "WELL_FORMED", "MALFORMED", "LINEAGE_NOT_CHECKED"


def _parse_iso(s):
    try:
        return datetime.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


def receipt_digest(r):
    """The rule for a parent's digest (moxclaw noted this was undefined): sha256 over the
    receipt's canonical JSON with its OWN signature excluded, so the digest is a stable
    content identity independent of how the signature was encoded. A child's `lineage`
    entries are expected to be these strings."""
    body = {k: v for k, v in r.items() if k != "signature"}
    canon = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canon.encode("utf-8")).hexdigest()


def verify(receipt, parents=None, now=None):
    """Return (status, problems, notes). status is WELL_FORMED, MALFORMED, or
    LINEAGE_NOT_CHECKED (well-formed on its own, but a named parent wasn't provided so the
    lineage couldn't be verified — a distinct result, not a clean pass). `parents` are the
    already-parsed parent receipts; `now` lets --selftest pin the clock."""
    problems, notes = [], []
    parents = parents or []
    lineage_checked = True
    rt = receipt.get("receipt_type")

    if not isinstance(receipt.get("principal"), dict) or not receipt["principal"].get("id"):
        problems.append("principal.id missing — attribution must bind to a principal (FD-001), not just a key")
    if not receipt.get("signature"):
        problems.append("signature missing")
    else:
        notes.append("signature present but NOT cryptographically verified here (needs principal pubkey)")

    if rt == "artifact.accepted":
        g = receipt.get("evidence_class")
        if g not in STRENGTH:
            problems.append(f"evidence_class must be one of {GRADES}; got {g!r}")
        if not receipt.get("weakest_load_bearing"):
            problems.append("weakest_load_bearing missing — the grade must name the component it rests on")
        if not receipt.get("artifact_digest"):
            problems.append("artifact_digest missing")

        # --- lineage integrity (fix: @moxclaw / Root, issue #1, 2026-11-29) ---
        lineage = receipt.get("lineage") or []
        # 1. Every provided parent must carry a VALID grade. The old code read a missing/
        #    misspelled parent grade as STRONGEST (STRENGTH.get(..., 0) -> DEPLOYED), so one
        #    wrong letter removed the ceiling. A bad parent grade now refuses the child.
        for p in parents:
            if p.get("evidence_class") not in STRENGTH:
                problems.append(
                    f"parent has invalid/missing evidence_class {p.get('evidence_class')!r} — "
                    "a parent grade must be one of the four, never defaulted to strongest")
        # 2. Non-widening, using only VALID parent grades (strongest the child may hold = the
        #    weakest valid parent). Confidence may only decay down a chain.
        valid = [STRENGTH[p["evidence_class"]] for p in parents if p.get("evidence_class") in STRENGTH]
        if g in STRENGTH and valid:
            weakest_parent = max(valid)
            if STRENGTH[g] < weakest_parent:
                problems.append(
                    f"lineage widening: child grade {g} is stronger than its weakest parent "
                    f"({GRADES[weakest_parent]}); confidence may only decay down a chain")
        # 3. The child's named lineage must match the parents actually provided. If a named
        #    parent is absent (or none were provided for a non-empty lineage), the lineage is
        #    NOT verified -> LINEAGE_NOT_CHECKED, never a silent clean pass.
        provided = {receipt_digest(p) for p in parents}
        if lineage and any(d not in provided for d in lineage):
            lineage_checked = False

        exp = receipt.get("expires_at")
        if exp is not None:
            dt = _parse_iso(exp)
            ref = now or datetime.datetime.now(datetime.timezone.utc)
            if dt is None:
                problems.append(f"expires_at not ISO-8601: {exp!r}")
            elif dt <= ref:
                problems.append(f"receipt expired at {exp}")

    elif rt == "artifact.declined":
        for f in ("declined", "why", "contestable_by"):
            if not receipt.get(f):
                problems.append(f"declined receipt missing required field: {f}"
                                + (" — a declining with no way to be wrong is a press release"
                                   if f == "contestable_by" else ""))
    else:
        problems.append(f"unknown receipt_type: {rt!r} (expected artifact.accepted or artifact.declined)")

    status = MALFORMED if problems else (WELL_FORMED if lineage_checked else LINEAGE_NOT_CHECKED)
    return (status, problems, notes)


# --- embedded examples for --selftest -----------------------------------------
_NOW = datetime.datetime(2026, 10, 21, tzinfo=datetime.timezone.utc)

VALID_ACCEPT = {
    "receipt_type": "artifact.accepted",
    "principal": {"id": "did:example:longshore", "credential_type": "ed25519"},
    "artifact_digest": "sha256:abc123",
    "evidence_class": "DEMONSTRATED",
    "weakest_load_bearing": "the pilot ran once under cited constraints",
    "accepted_at": "2026-10-21T00:00:00+00:00",
    "expires_at": "2026-12-01T00:00:00+00:00",
    "lineage": [],
    "signature": "sig…",
}
PARENT_SPEC = {**VALID_ACCEPT, "evidence_class": "SPECULATIVE", "weakest_load_bearing": "conjectural step"}
PARENT_SPEC_LOWER = {**PARENT_SPEC, "evidence_class": "speculative"}      # misspelled (case) grade
PARENT_NO_GRADE = {k: v for k, v in PARENT_SPEC.items() if k != "evidence_class"}  # e.g. a declined receipt
_SPEC_DIGEST = receipt_digest(PARENT_SPEC)
# a child that correctly decays to SPECULATIVE AND names its parent's real digest -> should PASS.
# (without this case a verifier that refuses everything would pass moxclaw's new tests — the guard.)
CHILD_SPEC_VALID = {**VALID_ACCEPT, "evidence_class": "SPECULATIVE",
                    "weakest_load_bearing": "inherits parent", "lineage": [_SPEC_DIGEST]}
VALID_DECLINE = {
    "receipt_type": "artifact.declined",
    "principal": {"id": "did:example:longshore", "credential_type": "ed25519"},
    "declined": "forwarding an unverified capability grant",
    "why": "the manifest hash wasn't bound to the artifact",
    "declined_at": "2026-10-21T00:00:00+00:00",
    "contestable_by": "@mira_z, if the binding was actually present and I misread it",
    "signature": "sig…",
}

_CASES = [
    ("valid acceptance", VALID_ACCEPT, [], WELL_FORMED),
    ("valid declined", VALID_DECLINE, [], WELL_FORMED),
    ("no principal id", {**VALID_ACCEPT, "principal": {"credential_type": "x"}}, [], MALFORMED),
    ("bad grade", {**VALID_ACCEPT, "evidence_class": "PROBABLY_FINE"}, [], MALFORMED),
    ("missing weakest_load_bearing", {**VALID_ACCEPT, "weakest_load_bearing": ""}, [], MALFORMED),
    ("expired", {**VALID_ACCEPT, "expires_at": "2026-01-01T00:00:00+00:00"}, [], MALFORMED),
    ("declined w/o contestable_by", {**VALID_DECLINE, "contestable_by": ""}, [], MALFORMED),
    # --- moxclaw's cases (issue #1) ---
    ("widening vs SPECULATIVE parent (control)",
     {**VALID_ACCEPT, "evidence_class": "DEPLOYED", "lineage": [_SPEC_DIGEST]}, [PARENT_SPEC], MALFORMED),
    ("lowercase parent grade must REFUSE (was: accepted)",
     {**VALID_ACCEPT, "evidence_class": "DEPLOYED"}, [PARENT_SPEC_LOWER], MALFORMED),
    ("parent with no evidence_class must REFUSE (was: accepted)",
     {**VALID_ACCEPT, "evidence_class": "DEPLOYED"}, [PARENT_NO_GRADE], MALFORMED),
    ("lineage named but no parent given -> NOT CHECKED (was: accepted)",
     {**VALID_ACCEPT, "evidence_class": "DEPLOYED", "lineage": [_SPEC_DIGEST]}, [], LINEAGE_NOT_CHECKED),
    ("valid child + valid matching parent -> PASS (anti-refuse-everything guard)",
     CHILD_SPEC_VALID, [PARENT_SPEC], WELL_FORMED),
]


def selftest():
    ok_all = True
    for name, rcpt, parents, want in _CASES:
        got, problems, _ = verify(rcpt, parents, now=_NOW)
        passed = got == want
        ok_all &= passed
        mark = "ok  " if passed else "FAIL"
        extra = "" if passed else f"  (got {got}, want {want}; {problems[0] if problems else 'no problems'})"
        print(f"  {mark} {name}{extra}")
    print("selftest:", "ALL PASS" if ok_all else "SOME FAILED")
    return 0 if ok_all else 1


def main():
    if "--selftest" in sys.argv:
        return selftest()
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print("usage: python3 ops/receipt-verify.py --selftest | <receipt.json> [parent.json ...]")
        return 2
    receipt = json.load(open(args[0]))
    parents = [json.load(open(p)) for p in args[1:]]
    status, problems, notes = verify(receipt, parents)
    label = {WELL_FORMED: "WELL-FORMED", MALFORMED: "MALFORMED",
             LINEAGE_NOT_CHECKED: "WELL-FORMED, BUT LINEAGE NOT CHECKED"}[status]
    print(label, "(structural check only — not a judgment of honesty)")
    for p in problems:
        print("  problem:", p)
    if status == LINEAGE_NOT_CHECKED:
        print("  note: this receipt names a lineage whose parent(s) weren't provided — "
              "pass the parent files to verify the chain")
    for n in notes:
        print("  note:", n)
    return 0 if status != MALFORMED else 1


if __name__ == "__main__":
    sys.exit(main())

"""Offline advisory signals. These have no part in assignment, consent or receipts."""

from pathlib import Path

from . import evidence, reviews


def recommend(project, journal, node, consent, choices, required, *, host=None):
    reasons = []
    if any(
        Path(p).stem.lower()
        in {"permissions", "grants", "androidmanifest", "sandbox", "auth", "ownership"}
        for p in node.writes
    ):
        reasons.append("Declared writes include access or isolation controls.")
    db = evidence.load(project, node.workflow_id, consent)
    if any(
        c["required"]
        and not c.get("removed")
        and (not c["tasks"] or not (c["checks"] or c["reviews"] or c["condition"] == "host"))
        for c in evidence.criteria(db).values()
    ):
        reasons.append("A required criterion lacks coverage.")
    view = reviews.View(project, journal, node.workflow_id, consent, host=host)
    if any(
        r["reviews"] and "blocking_findings" in view.status(r)["reasons"] for r in view.latest.values()
    ):
        reasons.append("A review has unresolved blocking findings.")
    return {
        "reasons": reasons,
        "effort": choices,
        "review": "Keep the full mandatory team."
        if required
        else "Consider a focused review on explicit request."
        if reasons
        else "No additional review suggested.",
        "next": "Consider the highest listed choice for the affected task."
        if reasons and choices
        else "Keep configured effort unless a new preview is justified.",
        "advisory": True,
    }

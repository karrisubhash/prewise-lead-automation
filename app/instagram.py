"""Turn an Instagram-style payload (simulated; the real API needs Meta approval) into the common schema."""
from .pipeline import LeadIn


def normalise(payload: dict) -> LeadIn:
    kind = payload["type"]
    if kind not in ("dm", "comment", "lead_form"):
        raise ValueError("unknown type")
    user = payload["from"]
    fields = payload.get("fields", {})
    return LeadIn(
        name=user.get("name", ""), instagram=user["username"],
        email=fields.get("email"), phone=fields.get("phone"), company=fields.get("company"),
        message=payload.get("text") or fields.get("message", ""),
        # Someone who sends a DM or comment may be answered there; a form carries its own consent box.
        consent=bool(fields.get("consent")) if kind == "lead_form" else True,
        external_id=payload.get("id"),
    )

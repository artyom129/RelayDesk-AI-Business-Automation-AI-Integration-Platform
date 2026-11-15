from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Contact, utcnow


def _text(value) -> str:
    return " ".join(str(value or "").split())


def upsert_contact(db: Session, payload: dict) -> Contact | None:
    email = str(payload.get("email", "")).strip().lower()
    if not email:
        return None

    contact = db.scalar(select(Contact).where(Contact.email == email))
    if not contact:
        contact = Contact(email=email)
        db.add(contact)

    # A repeat submission with an empty name or company used to wipe what we
    # already knew. Blank fields now leave the stored value alone.
    contact.name = _text(payload.get("name")) or contact.name or ""
    contact.company = _text(payload.get("company")) or contact.company or ""
    contact.source = _text(payload.get("source")) or contact.source or "webhook"
    if payload.get("ai_score") is not None:
        contact.score = int(payload["ai_score"])
    contact.stage = "qualified" if (contact.score or 0) >= 50 else "new"
    contact.updated_at = utcnow()
    db.commit()
    db.refresh(contact)
    return contact

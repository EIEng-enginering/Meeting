"""The few things the link code needs from its host program."""
from __future__ import annotations

AUDIO_CONSENT_TEXT = ("Allow phones to record and send audio to this PC?\n\nOnly if everyone in the meeting has been told it is being recorded and agrees. "
                      "The audio is kept encrypted on this PC until you delete it. The switch turns itself off whenever the link stops.")


class CaseError(ValueError):
    pass


def person_actor(actor: str) -> str:
    """The name recorded beside corrections and deletions."""
    if not isinstance(actor, str) or not actor.strip() or len(actor.strip()) > 120:
        raise CaseError("Enter your name (up to 120 characters).")
    return actor.strip()


def get_case_info(session) -> dict:
    return {"title": session.case_title}

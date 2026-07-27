"""Invitation links: minting, validating, redeeming.

Kept out of the routers because three different entry points redeem the
same link - registering through it, an already-signed-in user opening it,
and the admin panel previewing whether it still works - and they must
agree on the rules exactly.
"""

import secrets
from datetime import datetime

from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from app.models import Invitation, InvitationRedemption, User, user_groups


def generate_token() -> str:
    # 32 bytes of CSPRNG output, URL-safe. The token *is* the credential
    # for joining a group, so it is sized to be unguessable rather than
    # typeable - these get clicked, not retyped.
    return secrets.token_urlsafe(32)


def usability(invitation: Invitation) -> tuple[bool, str | None]:
    """(is_usable, human reason if not)."""
    if not invitation.is_active:
        return False, "This invitation has been disabled"
    if invitation.expires_at is not None and invitation.expires_at <= datetime.utcnow():
        return False, "This invitation has expired"
    if invitation.max_uses is not None and invitation.uses_count >= invitation.max_uses:
        return False, "This invitation has reached its maximum number of uses"
    return True, None


def remaining_uses(invitation: Invitation) -> int | None:
    if invitation.max_uses is None:
        return None
    return max(invitation.max_uses - invitation.uses_count, 0)


def find_usable(db: Session, token: str) -> Invitation | None:
    invitation = db.scalar(select(Invitation).where(Invitation.token == token))
    if invitation is None:
        return None
    usable, _ = usability(invitation)
    return invitation if usable else None


def redeem(db: Session, invitation: Invitation, user: User) -> bool:
    """Enrol `user` via `invitation`. Returns False if they already were.

    Does not commit - the caller owns the transaction, because on the
    registration path this has to land in the same transaction as the new
    account itself. A second click by the same person is a no-op rather
    than a second use: otherwise refreshing the page would burn through a
    limited-use link.
    """
    already_redeemed = db.scalar(
        select(InvitationRedemption.id).where(
            InvitationRedemption.invitation_id == invitation.id,
            InvitationRedemption.user_id == user.id,
        )
    )
    if already_redeemed is not None:
        return False

    already_member = db.scalar(
        select(user_groups.c.user_id).where(
            user_groups.c.user_id == user.id,
            user_groups.c.group_id == invitation.group_id,
        )
    )
    if already_member is None:
        db.execute(insert(user_groups).values(user_id=user.id, group_id=invitation.group_id))

    db.add(InvitationRedemption(invitation_id=invitation.id, user_id=user.id))
    invitation.uses_count += 1
    return True

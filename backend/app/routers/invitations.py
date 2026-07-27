"""The public half of invitations: looking one up, and accepting it.

Creating and revoking links is admin work and lives in
routers/admin_groups.py. These two routes are what the person holding the
link actually touches.
"""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_user
from app.models import Invitation, User
from app.schemas import InvitationInfoOut, MessageOut
from app.services import invitations as invitation_service

router = APIRouter(prefix="/invitations", tags=["invitations"])


@router.get("/{token}", response_model=InvitationInfoOut)
def invitation_info(token: str, db: Session = Depends(get_db)):
    """What this link is, without requiring a login.

    An unknown token and an expired one are answered the same way an
    invalid one is - with `valid: false` and a reason - rather than a 404,
    because the page showing this needs to render a message either way.
    Nothing about the group's membership is exposed; see
    schemas.InvitationInfoOut.
    """
    invitation = db.scalar(select(Invitation).where(Invitation.token == token))
    if invitation is None:
        return InvitationInfoOut(valid=False, reason="This invitation link is not valid")

    usable, reason = invitation_service.usability(invitation)
    if not usable:
        return InvitationInfoOut(valid=False, reason=reason, group_name=invitation.group.name)

    return InvitationInfoOut(
        valid=True,
        group_name=invitation.group.name,
        allow_register=invitation.allow_register,
        expires_at=invitation.expires_at,
        remaining_uses=invitation_service.remaining_uses(invitation),
    )


@router.post("/{token}/accept", response_model=MessageOut)
def accept_invitation(
    token: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    """Join the group this link points at, as the signed-in user.

    The other way in is registering with the token (see
    routers/auth.py::register); this one covers someone who already has an
    account and was sent the link afterwards.
    """
    invitation = invitation_service.find_usable(db, token)
    if invitation is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This invitation link is no longer valid",
        )

    group_name = invitation.group.name
    joined = invitation_service.redeem(db, invitation, user)
    db.commit()

    if not joined:
        return MessageOut(success=True, message=f"You are already a member of {group_name}")
    return MessageOut(success=True, message=f"You have joined {group_name}")

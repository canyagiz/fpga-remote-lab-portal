import secrets
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.deps import get_current_user
from app.models import GuestSessionAttempt, LoginAttempt, LoginEvent, RegistrationAttempt, TwoFactorCode, User, UserProfile
from app.schemas import (
    CaptchaOut,
    LoginRequest,
    LoginResult,
    MessageOut,
    RegisterRequest,
    UserOut,
    Verify2FARequest,
    validate_registration_email,
    validate_registration_full_name,
    validate_registration_password,
    validate_registration_username,
)
from app.security import generate_two_factor_code, hash_password, mask_email, verify_password
from app.services.admin import sync_user_role
from app.services import invitations as invitation_service
from app.services.captcha import CAPTCHA_TOLERANCE_PX, generate_puzzle
from app.services.email import send_two_factor_code
from app.services.email_settings import is_email_verification_enabled

router = APIRouter(prefix="/auth", tags=["auth"])


def _format_wait_text(wait_seconds: int) -> str:
    # m:ss, not a rounded "2 minutes" - flooring to whole minutes used to
    # report e.g. 179 remaining seconds as "2 minutes" while the frontend's
    # live countdown (which starts from this same number, see
    # ApiError.retryAfterSeconds) correctly ticks all the way down from
    # 2:59, so the button stayed disabled for a minute longer than the
    # toast had just promised.
    minutes, seconds = divmod(wait_seconds, 60)
    return f"{minutes}:{seconds:02d}"


def _code_sent_message(sent: bool, email: str) -> str:
    """What to put in front of someone who is now looking at a code entry
    box. Delivery failing does not undo anything that came before it - the
    account and the code both exist either way, only the email doesn't -
    so saying so beats sending them to check an inbox nothing is going to
    arrive in. Every real failure here is already logged with its
    traceback by services/email.py::_deliver.
    """
    if sent:
        return f"A verification code has been sent to {mask_email(email)}"
    return (
        f"Your account is ready, but we couldn't email the code to {mask_email(email)} just now. "
        "Try 'Resend code' in a moment, or ask an administrator to check the mail settings."
    )


def _two_factor_cooldown_remaining(db: Session, user_id: int) -> int:
    """Seconds until another 2FA code may be sent to this user, or 0 if
    none is currently pending. Single source of truth for the cooldown -
    used both by resend-2fa (to reject early) and by login (to avoid
    firing a second email instead of just re-showing the code prompt) -
    so closing the verification dialog and signing in again can't be used
    to route around the resend button's own rate limit.
    """
    last_code = db.scalar(
        select(TwoFactorCode).where(TwoFactorCode.user_id == user_id).order_by(TwoFactorCode.created_at.desc())
    )
    if last_code is None:
        return 0
    elapsed_seconds = (datetime.utcnow() - last_code.created_at).total_seconds()
    return max(int(settings.two_factor_resend_cooldown_seconds - elapsed_seconds), 0)


def _user_out(user: User) -> UserOut:
    """full_name lives on the separate UserProfile row (user.profile),
    not a column on User itself, so it can't just fall out of Pydantic's
    from_attributes conversion the way id/username/email/role do -
    built explicitly here instead. Shared by /me and /verify-2fa so both
    return the same shape."""
    return UserOut(
        id=user.id,
        username=user.username,
        email=user.email,
        role=user.role,
        full_name=user.profile.full_name if user.profile else None,
        is_guest=user.is_guest,
    )


def _login_rate_limit_retry_at(db: Session, ip_address: str) -> datetime | None:
    """When this IP may next attempt a login, or None if it's clear right
    now. Same sliding-window shape as the registration limiter
    (RegistrationAttempt) - the window clears from its oldest end, not
    all at once. Only failed attempts are ever written here (see the
    call site in login()), so this only ever fires on a real string of
    wrong guesses, never on ordinary use.
    """
    now = datetime.utcnow()
    window_start = now - timedelta(minutes=settings.login_rate_limit_window_minutes)
    recent_attempt_times = db.scalars(
        select(LoginAttempt.attempt_time)
        .where(LoginAttempt.ip_address == ip_address)
        .where(LoginAttempt.attempt_time > window_start)
        .order_by(LoginAttempt.attempt_time)
    ).all()
    if len(recent_attempt_times) < settings.login_rate_limit_max_attempts:
        return None
    return recent_attempt_times[0] + timedelta(minutes=settings.login_rate_limit_window_minutes)


@router.get("/captcha", response_model=CaptchaOut)
def get_captcha(request: Request):
    puzzle = generate_puzzle()

    request.session["captcha_result"] = puzzle.target_x
    return CaptchaOut(
        background_image=puzzle.background_image,
        piece_image=puzzle.piece_image,
        canvas_width=puzzle.canvas_width,
        canvas_height=puzzle.canvas_height,
        piece_width=puzzle.piece_width,
        piece_height=puzzle.piece_height,
        piece_top=puzzle.piece_top,
    )


@router.get("/csrf-token")
def get_csrf_token(request: Request):
    token = secrets.token_hex(32)
    request.session["csrf_token"] = token
    return {"success": True, "token": token}


@router.post("/register", response_model=LoginResult)
def register(payload: RegisterRequest, request: Request, db: Session = Depends(get_db)):
    # Honeypot: bots fill every field, including this hidden one. Report
    # fake success so the bot doesn't learn its submission was rejected.
    # Not rate-limited - it's a guaranteed instant fake success, nothing
    # here for an attacker to probe or brute-force.
    if payload.website:
        return LoginResult(success=True, require_2fa=True, message="Registration successful")

    # Rate-limited from here on, BEFORE csrf/captcha/content validation -
    # all of those used to run first, so a submission that merely had a
    # bad email, a weak password, or a wrong captcha answer never
    # consumed a slot at all. RegisterRequest itself is deliberately
    # unvalidated (plain str fields, see schemas.py) specifically so that
    # any pydantic-level rejection can't happen before this point either -
    # otherwise FastAPI would 422 the request before this function body
    # (and this check) ever ran.
    # `or "unknown"`, not just the None-client guard: uvicorn runs with
    # --proxy-headers, and when every hop in X-Forwarded-For is itself a
    # trusted proxy it hands back a client whose host is None. That None
    # reached the NOT NULL ip_address column below and turned the whole
    # request into a 500.
    ip_address = (request.client.host if request.client else None) or "unknown"
    now = datetime.utcnow()
    window_start = now - timedelta(minutes=settings.registration_rate_limit_window_minutes)
    recent_attempt_times = db.scalars(
        select(RegistrationAttempt.attempt_time)
        .where(RegistrationAttempt.ip_address == ip_address)
        .where(RegistrationAttempt.attempt_time > window_start)
        .order_by(RegistrationAttempt.attempt_time)
    ).all()
    if len(recent_attempt_times) >= settings.registration_rate_limit_max_attempts:
        # The window clears from its oldest end, not all at once - once the
        # earliest of these attempts ages past the window, the count drops
        # below the limit again and a retry succeeds.
        retry_at = recent_attempt_times[0] + timedelta(minutes=settings.registration_rate_limit_window_minutes)
        wait_seconds = max(int((retry_at - now).total_seconds()), 1)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many attempts. Please try again in {_format_wait_text(wait_seconds)}.",
            headers={"Retry-After": str(wait_seconds)},
        )
    # Committed immediately, decoupled from whatever happens next - a bad
    # csrf token, wrong captcha, or failed content validation below must
    # still burn this slot, not roll back with the rest of the request.
    db.add(RegistrationAttempt(ip_address=ip_address))
    db.commit()

    if not payload.csrf_token or payload.csrf_token != request.session.get("csrf_token"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid security token")
    request.session.pop("csrf_token", None)

    stored_captcha = request.session.pop("captcha_result", None)
    if stored_captcha is None or abs(payload.captcha_answer - stored_captcha) > CAPTCHA_TOLERANCE_PX:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Incorrect security check")

    try:
        validate_registration_username(payload.username)
        validate_registration_email(payload.email)
        validate_registration_password(payload.password)
        validate_registration_full_name(payload.full_name)
    except ValueError as err:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(err))

    # Case-insensitive on both sides: "Canyagiz" and "canyagiz" (or two
    # differently-cased emails) must collide as the same account, not
    # register as two - a plain == comparison let that duplicate through.
    existing = db.scalar(
        select(User).where(
            (func.lower(User.username) == payload.username.lower())
            | (func.lower(User.email) == payload.email.lower())
        )
    )
    if existing:
        # Nothing to commit here - the RegistrationAttempt above was
        # already committed on its own, and this was only a read.
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Username or email already exists")

    # Resolved once, up front: whether email verification is even
    # required site-wide right now (admin panel -> Settings -> Email,
    # see services/email_settings.py). Off means this account is trusted
    # immediately, the same as an account that has already completed 2FA.
    email_enabled = is_email_verification_enabled(db)

    user = User(
        username=payload.username,
        email=payload.email,
        password_hash=hash_password(payload.password),
        two_factor_enabled=email_enabled,
    )
    db.add(user)
    # Promote immediately if this address is on the admin allowlist (root
    # config email, or one an admin pre-authorized before this person
    # registered) - see services/admin.py.
    sync_user_role(db, user)
    try:
        db.commit()
    except IntegrityError:
        # Two requests for the same (or same-but-differently-cased)
        # username/email racing past the check above - the check above is
        # best-effort, this is the actual guarantee (DB-level unique index
        # on lower(username)/lower(email), see the matching migration).
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Username or email already exists")

    # full_name is required at registration (validated above), so every
    # account from this point on gets a profile row with it filled in -
    # accounts registered before this field existed simply have none
    # (profile is nullable, see User.profile / UserOut.full_name).
    db.add(UserProfile(user_id=user.id, full_name=payload.full_name.strip()))
    db.commit()

    # Verify the email address right away, the way most sites do it -
    # not deferred until whatever this person's first login happens to
    # be. two_factor_enabled defaults to True for every new account (see
    # models.py), so this always fires. verify-2fa/resend-2fa below don't
    # need to change for this - both already key off pending_2fa_user_id
    # in the session, whether login() set it or this did.
    # Enrol via the invitation link they arrived through, if any. A stale
    # or unknown token is ignored rather than failing the registration:
    # the account is the thing they came here for, and an expired link is
    # something only an admin can fix - stranding the person over it would
    # be the worse failure. They can be added to the group by hand, or
    # given a fresh link, afterwards.
    if payload.invitation_token:
        invitation = invitation_service.find_usable(db, payload.invitation_token)
        if invitation is not None:
            invitation_service.redeem(db, invitation, user)

    if not email_enabled:
        # Verification is switched off site-wide: sign the new account
        # straight in, exactly like login() does below for an account
        # whose two_factor_enabled is already False.
        user.active_session_token = secrets.token_hex(32)
        request.session["user_id"] = user.id
        request.session["session_token"] = user.active_session_token
        db.add(LoginEvent(user_id=user.id))
        db.commit()
        return LoginResult(success=True, require_2fa=False, message="Registration successful")

    code = generate_two_factor_code()
    expires_at = datetime.utcnow() + timedelta(seconds=settings.two_factor_code_ttl_seconds)
    db.add(TwoFactorCode(user_id=user.id, code=code, expires_at=expires_at))
    db.commit()
    sent = send_two_factor_code(db, user.email, user.username, code)

    request.session["pending_2fa_user_id"] = user.id
    return LoginResult(
        success=True,
        require_2fa=True,
        message=_code_sent_message(sent, user.email),
    )


def _guest_rate_limit_retry_at(db: Session, ip_address: str) -> datetime | None:
    """When this IP may next start a guest session, or None if it's clear
    right now. Same sliding-window shape as the registration/login
    limiters, but every attempt counts here (not just failures) - a guest
    session always succeeds, so there is no wrong-password-style signal
    to wait for; the limit exists purely to cap how many throwaway
    accounts one IP can mint.
    """
    now = datetime.utcnow()
    window_start = now - timedelta(minutes=settings.guest_session_rate_limit_window_minutes)
    recent_attempt_times = db.scalars(
        select(GuestSessionAttempt.attempt_time)
        .where(GuestSessionAttempt.ip_address == ip_address)
        .where(GuestSessionAttempt.attempt_time > window_start)
        .order_by(GuestSessionAttempt.attempt_time)
    ).all()
    if len(recent_attempt_times) < settings.guest_session_rate_limit_max_attempts:
        return None
    return recent_attempt_times[0] + timedelta(minutes=settings.guest_session_rate_limit_window_minutes)


@router.post("/guest", response_model=LoginResult)
def start_guest_session(request: Request, db: Session = Depends(get_db)):
    """Sign in as a throwaway guest - no form, no account to create by hand.

    Deliberately skips every hurdle register() has (captcha, CSRF token,
    email, password): the whole point is one click from the landing page.
    What stands in for them is the IP rate limit below - a guest session
    is the cheapest way to mint an account on this server, since it needs
    none of those - and User.is_guest itself, which
    routers/reservations.py reads to refuse anything but a demo-mode
    reservation. No CSRF check either, unlike register(): there is no
    state here worth forging a request for (it can only ever hand the
    caller's own browser a fresh, capability-limited guest identity), so
    the extra round trip to fetch a token first would only cost the
    "one click" experience this exists for.
    """
    # `or "unknown"`, not just the None-client guard: uvicorn runs with
    # --proxy-headers, and when every hop in X-Forwarded-For is itself a
    # trusted proxy it hands back a client whose host is None. That None
    # reached the NOT NULL ip_address column below and turned the whole
    # request into a 500.
    ip_address = (request.client.host if request.client else None) or "unknown"
    retry_at = _guest_rate_limit_retry_at(db, ip_address)
    if retry_at is not None:
        wait_seconds = max(int((retry_at - datetime.utcnow()).total_seconds()), 1)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                f"Too many guest sessions started from this network. "
                f"Please try again in {_format_wait_text(wait_seconds)}."
            ),
            headers={"Retry-After": str(wait_seconds)},
        )
    # Committed immediately, same reasoning as the registration limiter:
    # this slot is spent whether or not the rest of the function below
    # succeeds.
    db.add(GuestSessionAttempt(ip_address=ip_address))
    db.commit()

    suffix = secrets.token_hex(5)
    user = User(
        username=f"guest_{suffix}",
        # .invalid is the IANA-reserved TLD for addresses guaranteed to
        # never be deliverable (RFC 2606) - unlike example.com (used by
        # tests), it can't be confused for a real domain someone might
        # actually register.
        email=f"guest_{suffix}@guest.invalid",
        # Random and never shown to anyone: a guest account is only ever
        # entered through this endpoint, never /auth/login, so nothing
        # needs to be able to reproduce this password - it exists purely
        # because the column is NOT NULL.
        password_hash=hash_password(secrets.token_urlsafe(32)),
        two_factor_enabled=False,
        is_guest=True,
    )
    db.add(user)
    db.commit()

    # Same session-issuing shape as register()'s no-2FA path and login()'s
    # success path - a guest is a real row in the same users table, so it
    # rides the existing single-active-session-per-account machinery
    # (deps.get_current_user) for free.
    user.active_session_token = secrets.token_hex(32)
    request.session["user_id"] = user.id
    request.session["session_token"] = user.active_session_token
    db.add(LoginEvent(user_id=user.id))
    db.commit()
    return LoginResult(success=True, require_2fa=False, message="Guest session started")


@router.post("/login", response_model=LoginResult)
def login(payload: LoginRequest, request: Request, db: Session = Depends(get_db)):
    # Checked before touching the password hash at all - a string of
    # wrong guesses from one IP gets a flat 429, not another bcrypt
    # comparison (bcrypt is slow on purpose, but that's not a substitute
    # for an actual lockout: it only throttles a single worker's request
    # rate, not a distributed/parallel guesser).
    # `or "unknown"`, not just the None-client guard: uvicorn runs with
    # --proxy-headers, and when every hop in X-Forwarded-For is itself a
    # trusted proxy it hands back a client whose host is None. That None
    # reached the NOT NULL ip_address column below and turned the whole
    # request into a 500.
    ip_address = (request.client.host if request.client else None) or "unknown"
    retry_at = _login_rate_limit_retry_at(db, ip_address)
    if retry_at is not None:
        wait_seconds = max(int((retry_at - datetime.utcnow()).total_seconds()), 1)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many attempts. Please try again in {_format_wait_text(wait_seconds)}.",
            headers={"Retry-After": str(wait_seconds)},
        )

    # Case-insensitive, and matches either username or email - both are
    # unique per user (see the matching lower() indexes on User), so
    # matching on either can never resolve to more than one account.
    identifier = payload.username.lower()
    user = db.scalar(
        select(User).where(
            (func.lower(User.username) == identifier) | (func.lower(User.email) == identifier)
        )
    )

    # Deliberately no plaintext fallback here: the old repo accepted
    # `password === stored_value` as a bypass, which was a real backdoor.
    if user is None or not verify_password(payload.password, user.password_hash):
        # Recorded only on a genuine failure (unknown identifier or wrong
        # password) - a successful login never writes a row here, so
        # normal use never eats into the window, only a real string of
        # wrong guesses does.
        db.add(LoginAttempt(ip_address=ip_address))
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid username or password")

    # Both conditions matter: the account's own flag (set once, off after
    # its first successful verification - see verify_two_factor below) AND
    # the site-wide switch (services/email_settings.py, admin panel ->
    # Settings -> Email). An admin turning verification off must let
    # every not-yet-verified account log in too, not just new ones - so
    # this account's own flag is grandfathered off right here rather than
    # asked for again the moment the switch is later turned back on.
    if user.two_factor_enabled and not is_email_verification_enabled(db):
        user.two_factor_enabled = False

    if user.two_factor_enabled:
        # The pending user id lives server-side in the session, never in the
        # response body - the client can't verify 2FA for an arbitrary user.
        request.session["pending_2fa_user_id"] = user.id

        # Signing in again (e.g. after closing the code dialog) must not
        # be a free way to re-trigger a send that resend-2fa would have
        # rate-limited - the earlier, still-valid/unexpired code just
        # gets re-shown instead of firing another email.
        if _two_factor_cooldown_remaining(db, user.id) > 0:
            return LoginResult(
                success=True,
                require_2fa=True,
                message=f"A code was already sent to {mask_email(user.email)} - check your email.",
            )

        code = generate_two_factor_code()
        expires_at = datetime.utcnow() + timedelta(seconds=settings.two_factor_code_ttl_seconds)
        db.query(TwoFactorCode).filter(
            TwoFactorCode.user_id == user.id, TwoFactorCode.used == False  # noqa: E712
        ).update({"used": True})
        db.add(TwoFactorCode(user_id=user.id, code=code, expires_at=expires_at))
        db.commit()

        sent = send_two_factor_code(db, user.email, user.username, code)

        return LoginResult(
            success=True,
            require_2fa=True,
            message=_code_sent_message(sent, user.email),
        )

    # Overwriting this column invalidates any other browser/device already
    # signed into this account - see the comparison in deps.get_current_user.
    user.active_session_token = secrets.token_hex(32)
    request.session["user_id"] = user.id
    request.session["session_token"] = user.active_session_token
    sync_user_role(db, user)
    db.add(LoginEvent(user_id=user.id))
    db.commit()
    return LoginResult(success=True, require_2fa=False)


@router.post("/verify-2fa", response_model=UserOut)
def verify_two_factor(payload: Verify2FARequest, request: Request, db: Session = Depends(get_db)):
    user_id = request.session.get("pending_2fa_user_id")
    if user_id is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No pending verification")

    code_row = db.scalar(
        select(TwoFactorCode)
        .where(TwoFactorCode.user_id == user_id)
        .where(TwoFactorCode.code == payload.code)
        .where(TwoFactorCode.used == False)  # noqa: E712
        .where(TwoFactorCode.expires_at > datetime.utcnow())
        .order_by(TwoFactorCode.created_at.desc())
    )
    if code_row is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired code")

    code_row.used = True
    user = db.get(User, user_id)
    # 2FA is only meant to confirm the email address once, right after
    # registration - not on every subsequent login. The first successful
    # verification turns it off for this account; future logins skip
    # straight through.
    user.two_factor_enabled = False
    sync_user_role(db, user)
    # This is the moment a 2FA login actually succeeds - the sign-in is
    # recorded here, not in /login (which only sent the code).
    db.add(LoginEvent(user_id=user.id))
    # Overwriting this column invalidates any other browser/device already
    # signed into this account - see the comparison in deps.get_current_user.
    user.active_session_token = secrets.token_hex(32)
    db.commit()

    request.session.pop("pending_2fa_user_id", None)
    request.session["user_id"] = user.id
    request.session["session_token"] = user.active_session_token
    return _user_out(user)


@router.post("/resend-2fa", response_model=MessageOut)
def resend_two_factor(request: Request, db: Session = Depends(get_db)):
    # Identity comes from the pending-2FA session key, not a client-supplied
    # userId - otherwise anyone could trigger codes for any account.
    user_id = request.session.get("pending_2fa_user_id")
    if user_id is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No pending verification")

    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    # Cooldown against hammering this button - without it, nothing stops
    # hundreds of resend clicks from each firing a fresh email/SMS.
    wait_seconds = _two_factor_cooldown_remaining(db, user.id)
    if wait_seconds > 0:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Please wait {_format_wait_text(wait_seconds)} before requesting another code.",
            headers={"Retry-After": str(wait_seconds)},
        )

    code = generate_two_factor_code()
    expires_at = datetime.utcnow() + timedelta(seconds=settings.two_factor_code_ttl_seconds)
    db.add(TwoFactorCode(user_id=user.id, code=code, expires_at=expires_at))
    db.commit()

    sent = send_two_factor_code(db, user.email, user.username, code)
    if not sent:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Failed to send code")

    return MessageOut(success=True, message=f"New code sent to {mask_email(user.email)}")


@router.post("/logout", response_model=MessageOut)
def logout(request: Request):
    request.session.clear()
    return MessageOut(success=True, message="Logged out")


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return _user_out(user)

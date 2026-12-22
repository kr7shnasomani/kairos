"""
Auth router — sign-in (Amazon Cognito, api/cognito.py) and user profile.
"""

import asyncio
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field

from api.cloud import connect
from api.cognito import AuthApiError, AuthInvalidJwtError
from api.dependencies import (
    AuthUnavailable,
    CurrentUserDep,
    DbDep,
    RedisDep,
    SettingsDep,
    _auth_cache_drop,
    bearer_scheme,
    end_session,
)
from api.middleware.ratelimit import client_ip
from api.services import login_throttle

log = structlog.get_logger(__name__)

router = APIRouter()


class LoginRequest(BaseModel):
    # Bounded: unbounded strings were forwarded to the sign-in service as they came.
    email: str = Field(..., max_length=320)
    password: str = Field(..., max_length=1024)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(..., max_length=4096)


class LogoutRequest(BaseModel):
    refresh_token: str | None = Field(None, max_length=4096)


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user_id: str


def _wrong_credentials(exc: Exception) -> bool:
    """Cognito refused these credentials (a 4xx other than its own rate limit), as opposed to failing."""
    return isinstance(exc, AuthApiError) and 400 <= (exc.status or 0) < 500 and exc.status != 429


def _known_wrong(email: str, password: str, settings) -> bool:
    """Wrong without asking. Cognito locks an account for everyone after a few wrong passwords, whoever sent them, so a
    wrong one for the public demo account must not reach it. Nor may a user id, which Cognito also takes for an email
    and which every demo token carries."""
    demo = settings.NEXT_PUBLIC_DEMO_PASSWORD and email == settings.NEXT_PUBLIC_DEMO_EMAIL.lower()
    return "@" not in email or bool(demo and password != settings.NEXT_PUBLIC_DEMO_PASSWORD)


@router.post("/login", response_model=TokenResponse, summary="Exchange credentials for JWT")
async def login(payload: LoginRequest, request: Request, settings: SettingsDep, redis: RedisDep) -> TokenResponse:
    ip = client_ip(request)
    if await login_throttle.reserve(redis, ip, payload.email):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed sign-in attempts. Try again in 15 minutes.",
            headers={"Retry-After": str(login_throttle.WINDOW_SECONDS)},
        )
    email = payload.email.strip().lower()  # one spelling, so no other form of the demo email gets past the check
    if _known_wrong(email, payload.password, settings):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    auth_client = connect()
    try:
        result = await asyncio.to_thread(
            lambda: auth_client.auth.sign_in_with_password(
                {"email": email, "password": payload.password}
            )
        )
    except Exception as e:
        # The upstream text distinguishes "no such user" from "wrong password", which lets a caller
        # enumerate accounts. Log it, answer the same thing every time.
        log.info("auth.login_failed", error=str(e))
        # Only a rejected password counts toward the throttle. An outage, a timeout or Cognito's own
        # 429 is not the user's guess, and counting it locked people out after the service recovered.
        # It is also not "invalid credentials": saying so made people retype a correct password.
        if not _wrong_credentials(e):
            await login_throttle.release(redis, ip, payload.email)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Sign-in is unavailable right now. Try again shortly.",
            )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    if not result.session:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    await login_throttle.clear_account(redis, ip, payload.email)
    return TokenResponse(
        access_token=result.session.access_token,
        refresh_token=result.session.refresh_token,
        user_id=str(result.user.id),
    )


@router.post("/refresh", response_model=TokenResponse, summary="Refresh an expired JWT")
async def refresh(payload: RefreshRequest, settings: SettingsDep) -> TokenResponse:
    auth_client = connect()
    try:
        result = await asyncio.to_thread(
            lambda: auth_client.auth.refresh_session(payload.refresh_token)
        )
    except AuthApiError as e:
        code = getattr(e, "status", None)
        if code and 400 <= code < 500 and code != 429:
            log.info("auth.refresh_failed", error=str(e), status=code)
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token") from e
        log.warning("auth.refresh_unavailable", error=str(e), status=code)
        raise AuthUnavailable() from e
    except Exception as e:
        # Outage, timeout or rate limit: Cognito did not reject the token, so the client must not
        # treat it as a sign-out (a 401 here ended every session during a blip).
        log.warning("auth.refresh_unavailable", error=str(e))
        raise AuthUnavailable() from e
    if not result.session:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token")
    return TokenResponse(
        access_token=result.session.access_token,
        refresh_token=result.session.refresh_token,
        user_id=str(result.user.id),
    )


@router.post("/logout", summary="Revoke the caller's session")
async def logout(
    db: DbDep,
    settings: SettingsDep,
    payload: LogoutRequest | None = None,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)] = None,
) -> dict:
    """Ends the session behind this token and its refresh token. `ok` also means there was nothing left to end.
    A 503 means the sign-out could not be saved, so the token may work until it expires: call again.
    """
    if not credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Bearer token required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = credentials.credentials
    _auth_cache_drop(token)  # else the verified-token cache keeps honouring it for up to its TTL

    try:
        await end_session(db, token, payload and payload.refresh_token, settings)
    except (AuthApiError, AuthInvalidJwtError) as e:  # already ended, or never a session of ours
        log.info("auth.logout_nothing_to_end", error=str(e))
    except Exception as e:
        log.warning("auth.logout_failed", error=str(e))
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The sign-out could not be saved, try again") from e
    return {"status": "ok"}


@router.get("/me", summary="Get current user profile from JWT claims")
async def get_me(current_user: CurrentUserDep) -> dict:
    return current_user

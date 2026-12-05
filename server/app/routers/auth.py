"""Authentication endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from ..deps import AppContainer, get_container, get_current_session, get_current_user
from ..models import ChangePasswordRequest, LoginRequest, LoginResponse, UserInfo
from ..services.auth_service import AuthError

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest, container: AppContainer = Depends(get_container)) -> LoginResponse:
    try:
        return container.auth.login(payload.username, payload.password)
    except AuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc


@router.post("/logout")
def logout(
    session: tuple[UserInfo, str] = Depends(get_current_session),
    container: AppContainer = Depends(get_container),
) -> dict[str, bool]:
    _, jti = session
    container.auth.logout(jti)
    return {"ok": True}


@router.get("/me", response_model=UserInfo)
def me(user: UserInfo = Depends(get_current_user)) -> UserInfo:
    return user


@router.post("/change-password")
def change_password(
    payload: ChangePasswordRequest,
    session: tuple[UserInfo, str] = Depends(get_current_session),
    container: AppContainer = Depends(get_container),
) -> dict[str, bool]:
    user, jti = session
    try:
        container.auth.change_password(
            user.id, payload.oldPassword, payload.newPassword, jti
        )
    except AuthError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return {"ok": True}

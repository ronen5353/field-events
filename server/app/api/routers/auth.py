from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm

from app.api.deps import ActorDep, ContainerDep
from app.api.schemas import LoginOut, UserOut
from app.infrastructure.security import hash_password, issue_token, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])

# Verifying against a dummy hash when the user does not exist keeps response time the same,
# so the login endpoint cannot be used to discover which usernames exist.
_DUMMY_HASH = hash_password("not-a-real-password")


@router.post("/login", response_model=LoginOut)
def login(form: Annotated[OAuth2PasswordRequestForm, Depends()], c: ContainerDep) -> LoginOut:
    with c.uow_factory() as uow:
        user = uow.users.get_by_username(form.username)
    ok = verify_password(form.password, user.password_hash if user else _DUMMY_HASH)
    if not user or not ok or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong username or password")
    token = issue_token(
        user_id=user.id, role=user.role, name=user.display_name,
        secret=c.settings.jwt_secret.get_secret_value(), expires_minutes=c.settings.jwt_expires_minutes,
    )
    return LoginOut(access_token=token, user=UserOut(id=user.id, username=user.username,
                                                      display_name=user.display_name, role=user.role))


@router.get("/me", response_model=UserOut)
def me(actor: ActorDep, c: ContainerDep) -> UserOut:
    with c.uow_factory() as uow:
        user = uow.users.get(actor.user_id)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User no longer exists")
    return UserOut(id=user.id, username=user.username, display_name=user.display_name, role=user.role)

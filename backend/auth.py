import hashlib
import os
import secrets
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
import psycopg
from psycopg import errors
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field


router = APIRouter(prefix="/api/v1/auth")
COOKIE = "ccrqs_session"
Login = Annotated[str, Field(min_length=3, max_length=40, pattern=r"^[a-zA-Z0-9_.-]+$")]
Password = Annotated[str, Field(min_length=10, max_length=128)]


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    login: Login
    password: Password


class Registration(Credentials):
    experience: Annotated[int | None, Field(ge=0, le=80)] = None
    specialization: Annotated[str, Field(max_length=160, pattern=r"^[^\x00]*$")] = ""
    workplace: Annotated[str, Field(max_length=160, pattern=r"^[^\x00]*$")] = ""
    demo_consent: bool


class PasswordChange(BaseModel):
    current_password: Password
    new_password: Password


def hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=1, maxmem=64 * 1024 * 1024)
    return f"{salt.hex()}:{digest.hex()}"


def verify_password(password, stored):
    salt = bytes.fromhex(stored.split(":", 1)[0]) if stored else b"\0" * 16
    digest = hash_password(password, salt)
    return bool(stored) and secrets.compare_digest(digest, stored)


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def public_user(user):
    return {field: user[field] for field in ("id", "login", "role", "must_change")}


def get_db(request: Request):
    with psycopg.connect(request.app.state.database_url, autocommit=True, connect_timeout=3, row_factory=dict_row) as db:
        yield db


def current_user(request: Request, db=Depends(get_db)):
    token = request.cookies.get(COOKIE, "")
    if not token or len(token) > 128:
        raise HTTPException(401, "Войдите в аккаунт.")
    user = db.execute("""
        SELECT u.* FROM portal_users u JOIN portal_sessions s ON s.user_id = u.id
        WHERE s.token_hash = %s AND s.expires_at > now()
    """, (token_hash(token),)).fetchone()
    if user is None:
        raise HTTPException(401, "Сессия завершилась. Войдите снова.")
    return user


def admin_user(user=Depends(current_user)):
    if user["role"] != "admin" or user["must_change"]:
        raise HTTPException(403, "Требуется доступ администратора.")
    return user


def expert_user(user=Depends(current_user)):
    if user["role"] != "expert" or user["must_change"]:
        raise HTTPException(403, "Требуется доступ эксперта.")
    return user


def issue_session(request, response, db, user_id):
    token = secrets.token_urlsafe(32)
    old_token = request.cookies.get(COOKIE, "")
    if old_token and len(old_token) <= 128:
        db.execute("DELETE FROM portal_sessions WHERE token_hash = %s", (token_hash(old_token),))
    db.execute("DELETE FROM portal_sessions WHERE user_id = %s AND expires_at <= now()", (user_id,))
    db.execute("INSERT INTO portal_sessions (token_hash, user_id) VALUES (%s, %s)", (token_hash(token), user_id))
    response.set_cookie(COOKIE, token, max_age=604800, httponly=True, samesite="strict",
                        secure=request.app.state.secure_cookie)


def limit_attempts(db, request, action, maximum):
    host = request.client.host if request.client else "unknown"
    key = token_hash(f"{action}:{host}")
    count = db.execute("""
        INSERT INTO auth_limits VALUES (%s, 1, now() + interval '15 minutes')
        ON CONFLICT (bucket) DO UPDATE SET
          attempts = CASE WHEN auth_limits.until <= now() THEN 1 ELSE auth_limits.attempts + 1 END,
          until = CASE WHEN auth_limits.until <= now() THEN excluded.until ELSE auth_limits.until END
        RETURNING attempts
    """, (key,)).fetchone()["attempts"]
    if count > maximum:
        raise HTTPException(429, "Слишком много попыток. Повторите через 15 минут.")


def bootstrap_admin(database_url):
    login = os.environ.get("CCRQS_ADMIN_LOGIN")
    password = os.environ.get("CCRQS_ADMIN_PASSWORD")
    if login is None and password is None:
        return
    credentials = Credentials(login=login, password=password)
    with psycopg.connect(database_url, connect_timeout=3) as db:
        existing = db.execute("SELECT role FROM portal_users WHERE login = %s", (credentials.login.lower(),)).fetchone()
        if existing is not None:
            if existing[0] != "admin":
                raise RuntimeError("The configured admin login is already assigned to an expert")
            return
        db.execute("""
            INSERT INTO portal_users (id, login, password_hash, role)
            VALUES (%s, %s, %s, 'admin') ON CONFLICT (login) DO NOTHING
        """, (uuid4(), credentials.login.lower(), hash_password(credentials.password)))


@router.get("/me")
def me(user=Depends(current_user)):
    return public_user(user)


@router.post("/register", status_code=201)
def register(form: Registration, request: Request, response: Response, db=Depends(get_db)):
    limit_attempts(db, request, "register", 8)
    if not form.demo_consent:
        raise HTTPException(422, "Подтвердите участие в технической проверке.")
    if form.login.lower() == os.environ.get("CCRQS_ADMIN_LOGIN", "").lower():
        raise HTTPException(409, "Этот логин уже занят.")
    profile = form.model_dump(include={"experience", "specialization", "workplace"})
    profile.update(version="demo-profile-v1", technical_demo=True)
    try:
        with db.transaction():
            user = db.execute("""
            INSERT INTO portal_users (id, login, password_hash, role, profile)
            VALUES (%s, %s, %s, 'expert', %s) RETURNING *
            """, (uuid4(), form.login.lower(), hash_password(form.password), Jsonb(profile))).fetchone()
            issue_session(request, response, db, user["id"])
    except errors.UniqueViolation:
        raise HTTPException(409, "Этот логин уже занят.") from None
    return public_user(user)


@router.post("/login")
def login(form: Credentials, request: Request, response: Response, db=Depends(get_db)):
    limit_attempts(db, request, "login", 30)
    with db.transaction():
        user = db.execute("SELECT * FROM portal_users WHERE login = %s FOR UPDATE", (form.login.lower(),)).fetchone()
        if not verify_password(form.password, user["password_hash"] if user else None):
            raise HTTPException(401, "Неверный логин или пароль.")
        issue_session(request, response, db, user["id"])
    return public_user(user)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db=Depends(get_db)):
    token = request.cookies.get(COOKIE, "")
    if token and len(token) <= 128:
        db.execute("DELETE FROM portal_sessions WHERE token_hash = %s", (token_hash(token),))
    response.delete_cookie(COOKIE, samesite="strict", secure=request.app.state.secure_cookie, httponly=True)


@router.post("/password")
def change_password(form: PasswordChange, request: Request, response: Response,
                    user=Depends(current_user), db=Depends(get_db)):
    if form.current_password == form.new_password:
        raise HTTPException(422, "Выберите новый пароль.")
    with db.transaction():
        account = db.execute("SELECT * FROM portal_users WHERE id = %s FOR UPDATE", (user["id"],)).fetchone()
        if not verify_password(form.current_password, account["password_hash"]):
            raise HTTPException(401, "Текущий пароль указан неверно.")
        db.execute("UPDATE portal_users SET password_hash = %s, must_change = false WHERE id = %s",
                   (hash_password(form.new_password), user["id"]))
        db.execute("DELETE FROM portal_sessions WHERE user_id = %s", (user["id"],))
        issue_session(request, response, db, user["id"])
    return public_user({**user, "must_change": False})

import time
from typing import Any, Dict, Optional

import bcrypt
from aiogram import types

from ..db import (
    init_db,
    get_active_session,
    get_user_by_login,
    get_user_by_telegram,
    create_user,
    create_session,
    deactivate_sessions_for_telegram,
    get_invite_by_code,
    mark_invite_used,
)
from ..bot.auth_states import AuthStates
from ..bot.account_states import AccountStates


def _payload(text: Optional[str] = None, parse_mode: Optional[str] = None, reply_markup=None, next_state=None) -> Dict[str, Any]:
    return {
        "text_messages": ([{"text": text, "parse_mode": parse_mode, "reply_markup": reply_markup}] if text else []),
        "documents": [],
        "next_state": next_state,
    }


def check_active_session(telegram_user_id: int) -> bool:
    row = get_active_session(telegram_user_id)
    return row is not None and bool(row["is_active"]) is True


def start_or_auth_screen(telegram_user_id: int, kb_auth):
    if check_active_session(telegram_user_id):
        return _payload("Загружаю ЛК…", reply_markup=None, next_state=AccountStates.SHOW_ACCOUNTS_MENU)
    return _payload("Выберите действие:", reply_markup=kb_auth(), next_state=None)


def register_begin() -> Dict[str, Any]:
    return _payload("Введи инвайт-код", next_state=AuthStates.WAIT_INVITE_CODE_NEW)


def validate_invite(code: str):
    inv = get_invite_by_code((code or "").strip())
    if not inv:
        return _payload("Неверный или уже использованный код. Регистрация запрещена.")
    # SQLite stores boolean as 0/1, not True/False
    if bool(inv["is_used"]) or inv["is_used"] == 1:
        return _payload("Неверный или уже использованный код. Регистрация запрещена.")
    return {"ok": True, "invite_id": int(inv["id"])}


def ask_login_new():
    return _payload("Придумай логин", next_state=AuthStates.WAIT_LOGIN_NEW)


def ask_password_new():
    return _payload("Придумай пароль", next_state=AuthStates.WAIT_PASSWORD_NEW)


def do_register(telegram_user_id: int, invite_id: int, login: str, password: str):
    if get_user_by_telegram(telegram_user_id) is not None:
        return _payload("Ты уже зарегистрирован. Используй Войти.")
    salt = bcrypt.gensalt(rounds=12)
    phash = bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")
    user_id = create_user(telegram_user_id, login, phash)
    deactivate_sessions_for_telegram(telegram_user_id)
    create_session(user_id, telegram_user_id)
    mark_invite_used(invite_id, user_id)
    return _payload(
        "Регистрация успешна. Переходим в ЛК…",
        reply_markup=types.ReplyKeyboardRemove(),
        next_state=AccountStates.SHOW_ACCOUNTS_MENU,
    )


def login_begin():
    return _payload("Логин?", next_state=AuthStates.WAIT_LOGIN_EXISTING)


def ask_password_existing():
    return _payload("Пароль?", next_state=AuthStates.WAIT_PASSWORD_EXISTING)


def do_login(telegram_user_id: int, login: str, password: str):
    u = get_user_by_login(login)
    if not u:
        return _payload("Неверные учётные данные")
    ok = False
    try:
        ok = bcrypt.checkpw(password.encode("utf-8"), str(u["password_hash"]).encode("utf-8"))
    except Exception:
        ok = False
    if not ok:
        return _payload("Неверные учётные данные")
    deactivate_sessions_for_telegram(telegram_user_id)
    create_session(int(u["id"]), telegram_user_id)
    return _payload(
        "Вход выполнен. Переходим в ЛК…",
        reply_markup=types.ReplyKeyboardRemove(),
        next_state=AccountStates.SHOW_ACCOUNTS_MENU,
    )


def do_logout(telegram_user_id: int):
    from ..db import logout_session
    logout_session(telegram_user_id)
    return _payload(
        "Вы вышли. Нажмите /start",
        reply_markup=types.ReplyKeyboardRemove(),
        next_state=None,
    )

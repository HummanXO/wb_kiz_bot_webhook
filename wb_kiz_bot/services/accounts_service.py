from typing import Any, Dict, List, Optional, Tuple

from ..db import (
    get_active_session,
    get_user_by_telegram,
    get_accounts_by_user,
    create_account,
    update_account_name,
    update_account_token,
    delete_account,
    get_account_by_id,
)
from ..utils.crypto import encrypt_token
from ..bot.account_states import AccountStates


def _payload(texts: List[str], next_state=None, kb=None):
    return {
        "text_messages": [{"text": t, "reply_markup": kb} for t in texts] if texts else [],
        "documents": [],
        "next_state": next_state,
    }


def mask_token(token: str) -> str:
    if not token:
        return ""
    if len(token) <= 8:
        return token[:2] + "..." + token[-2:]
    return token[:4] + "..." + token[-4:]


def _access_denied() -> Dict[str, Any]:
    payload = _payload(["Доступ запрещён. Сначала авторизуйся."], next_state=AccountStates.SHOW_ACCOUNTS_MENU)
    payload["refresh_accounts"] = False
    payload["allow_work"] = False
    return payload


def _get_authorized_user(telegram_user_id: int) -> Tuple[Optional[Any], Optional[Dict[str, Any]]]:
    sess = get_active_session(telegram_user_id)
    if not sess or not bool(sess["is_active"]):
        return None, _access_denied()
    u = get_user_by_telegram(telegram_user_id)
    if not u:
        return None, _access_denied()
    return u, None


def show_accounts_menu(telegram_user_id: int, kb_builder):
    u, error_payload = _get_authorized_user(telegram_user_id)
    if error_payload:
        return error_payload
    accounts = get_accounts_by_user(int(u["id"]))
    kb = kb_builder(accounts)
    lines = ["Ваши ЛК:"]
    for i, a in enumerate(accounts, 1):
        lines.append(f"{i}) {a['name']}")
    return {
        "text_messages": [{"text": "\n".join(lines), "reply_markup": kb}],
        "documents": [],
        "next_state": AccountStates.SHOW_ACCOUNTS_MENU,
    }


def add_account_name_prompt(telegram_user_id: int):
    _, error_payload = _get_authorized_user(telegram_user_id)
    if error_payload:
        return error_payload
    return _payload(["Введи понятное название ЛК (например 'ИП Иванов')"], next_state=AccountStates.ADD_WAIT_NAME)


def add_account_token_prompt(telegram_user_id: int):
    _, error_payload = _get_authorized_user(telegram_user_id)
    if error_payload:
        return error_payload
    return _payload(["Теперь пришли API-токен WB для этого ЛК."], next_state=AccountStates.ADD_WAIT_TOKEN)


def add_account_save(telegram_user_id: int, name: str, token: str):
    u, error_payload = _get_authorized_user(telegram_user_id)
    if error_payload:
        return error_payload
    enc = encrypt_token(token)
    create_account(int(u["id"]), name, enc)
    payload = _payload(["ЛК добавлен."], next_state=AccountStates.SHOW_ACCOUNTS_MENU)
    payload["refresh_accounts"] = True
    return payload


def edit_choose_account_prompt(kb_builder, telegram_user_id: int):
    u, error_payload = _get_authorized_user(telegram_user_id)
    if error_payload:
        return error_payload
    accounts = get_accounts_by_user(int(u["id"]))
    if not accounts:
        return _payload(["Нет ЛК для редактирования."], next_state=AccountStates.SHOW_ACCOUNTS_MENU)
    return {
        "text_messages": [{"text": "Выбери ЛК для редактирования", "reply_markup": kb_builder(accounts)}],
        "documents": [],
        "next_state": AccountStates.EDIT_CHOOSE_ACCOUNT,
    }


def edit_choose_field_prompt(kb):
    return _payload(["Что поменять?"], next_state=AccountStates.EDIT_CHOOSE_FIELD, kb=kb)


def edit_update_name(account_id: int, telegram_user_id: int, new_name: str):
    u, error_payload = _get_authorized_user(telegram_user_id)
    if error_payload:
        return error_payload
    acc = get_account_by_id(account_id)
    if not acc or int(acc["user_id"]) != int(u["id"]):
        payload = _payload(["ЛК не найден."], next_state=AccountStates.SHOW_ACCOUNTS_MENU)
        payload["refresh_accounts"] = True
        return payload
    update_account_name(account_id, int(u["id"]), new_name)
    payload = _payload(["Имя обновлено."], next_state=AccountStates.SHOW_ACCOUNTS_MENU)
    payload["refresh_accounts"] = True
    return payload


def edit_update_token(account_id: int, telegram_user_id: int, new_token: str):
    u, error_payload = _get_authorized_user(telegram_user_id)
    if error_payload:
        return error_payload
    acc = get_account_by_id(account_id)
    if not acc or int(acc["user_id"]) != int(u["id"]):
        payload = _payload(["ЛК не найден."], next_state=AccountStates.SHOW_ACCOUNTS_MENU)
        payload["refresh_accounts"] = True
        return payload
    enc = encrypt_token(new_token)
    update_account_token(account_id, int(u["id"]), enc)
    payload = _payload(["Токен обновлён."], next_state=AccountStates.SHOW_ACCOUNTS_MENU)
    payload["refresh_accounts"] = True
    return payload


def delete_choose_account_prompt(kb_builder, telegram_user_id: int):
    u, error_payload = _get_authorized_user(telegram_user_id)
    if error_payload:
        return error_payload
    accounts = get_accounts_by_user(int(u["id"]))
    if not accounts:
        return _payload(["Нет ЛК для удаления."], next_state=AccountStates.SHOW_ACCOUNTS_MENU)
    return {
        "text_messages": [{"text": "Какой ЛК удалить?", "reply_markup": kb_builder(accounts)}],
        "documents": [],
        "next_state": AccountStates.DELETE_CHOOSE_ACCOUNT,
    }


def delete_confirm_prompt(name: str, kb):
    return _payload([f"Точно удалить {name}?"], next_state=AccountStates.DELETE_CONFIRM, kb=kb)


def delete_account_do(account_id: int, telegram_user_id: int):
    u, error_payload = _get_authorized_user(telegram_user_id)
    if error_payload:
        return error_payload
    acc = get_account_by_id(account_id)
    if not acc or int(acc["user_id"]) != int(u["id"]):
        payload = _payload(["ЛК не найден."], next_state=AccountStates.SHOW_ACCOUNTS_MENU)
        payload["refresh_accounts"] = True
        return payload
    delete_account(account_id, int(u["id"]))
    payload = _payload(["Удалено."], next_state=AccountStates.SHOW_ACCOUNTS_MENU)
    payload["refresh_accounts"] = True
    return payload


def choose_account_for_work(account_id: int, telegram_user_id: int) -> Dict[str, Any]:
    u, error_payload = _get_authorized_user(telegram_user_id)
    if error_payload:
        error_payload["allow_work"] = False
        return error_payload
    acc = get_account_by_id(account_id)
    if not acc or int(acc["user_id"]) != int(u["id"]):
        payload = _payload(["Доступ запрещён."], next_state=AccountStates.SHOW_ACCOUNTS_MENU)
        payload["refresh_accounts"] = True
        payload["allow_work"] = False
        return payload
    payload = _payload(["Ок. Пришли Excel (.xlsx) из ЛК WB"], next_state=None)
    payload["allow_work"] = True
    return payload

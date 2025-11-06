import asyncio
from pathlib import Path
from typing import Any, Dict

from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext

from .. import config
from ..db import init_db, get_user_by_telegram, get_account_by_id
from ..storage.session_store import InMemorySessionStore
from .fsm_states import Steps
from .auth_states import AuthStates
from .account_states import AccountStates
from .keyboards import kb_main, kb_yes_no
from ..services import session_flow
from ..services import auth_service, accounts_service
from ..utils.crypto import decrypt_token
from .middleware import AuthMiddleware


def kb_auth():
    return types.ReplyKeyboardMarkup(
        keyboard=[[types.KeyboardButton(text="Войти")],[types.KeyboardButton(text="Зарегистрироваться")]],
        resize_keyboard=True,
    )


def kb_edit_field():
    return types.ReplyKeyboardMarkup(
        keyboard=[[types.KeyboardButton(text="Имя ЛК")],[types.KeyboardButton(text="Токен WB")]],
        resize_keyboard=True,
    )


def accounts_inline_kb(accounts, include_actions: bool = True):
    buttons = [
        [types.InlineKeyboardButton(text=str(a["name"]), callback_data=f"acct:{a['id']}")]
        for a in accounts
    ]
    if include_actions:
        action_rows = [[types.InlineKeyboardButton(text="➕ Добавить ЛК", callback_data="acct_add")]]
        if accounts:
            action_rows.append([types.InlineKeyboardButton(text="✏ Редактировать ЛК", callback_data="acct_edit")])
            action_rows.append([types.InlineKeyboardButton(text="🗑 Удалить ЛК", callback_data="acct_del")])
        action_rows.append([types.InlineKeyboardButton(text="🚪 Выйти", callback_data="acct_logout")])
        buttons.extend(action_rows)
    return types.InlineKeyboardMarkup(inline_keyboard=buttons)


def choose_account_inline_kb(accounts):
    buttons = []
    for a in accounts:
        buttons.append([types.InlineKeyboardButton(text=str(a["name"]), callback_data=f"pick:{a['id']}")])
    return types.InlineKeyboardMarkup(inline_keyboard=buttons)


def delete_confirm_kb():
    return types.ReplyKeyboardMarkup(
        keyboard=[[types.KeyboardButton(text="Да")],[types.KeyboardButton(text="Нет")]],
        resize_keyboard=True,
    )


def is_protected(message: types.Message) -> bool:
    # Protect everything except start/help/auth screens
    txt = (message.text or "").lower()
    if txt in {"/start", "/help", "войти", "зарегистрироваться"}:
        return False
    return True


def register_handlers(dp: Dispatcher, store: InMemorySessionStore):
    init_db()
    dp.message.middleware(AuthMiddleware(is_protected))

    async def _send_payload(message: types.Message, state: FSMContext, payload: Dict[str, Any]):
        for tm in payload.get("text_messages", []):
            await message.answer(
                tm.get("text", ""),
                parse_mode=tm.get("parse_mode"),
                reply_markup=tm.get("reply_markup"),
            )
        for doc in payload.get("documents", []):
            await message.answer_document(
                types.FSInputFile(Path(doc["path"])),
                caption=doc.get("caption"),
            )
        if payload.get("clear_session"):
            store.clear(message.chat.id)
            await state.clear()
        if payload.get("next_state") is not None:
            await state.set_state(payload["next_state"])

    @dp.message(Command("start"))
    async def cmd_start(message: types.Message, state: FSMContext):
        payload = auth_service.start_or_auth_screen(message.from_user.id, kb_auth)
        await _send_payload(message, state, payload)
        if payload.get("next_state") == AccountStates.SHOW_ACCOUNTS_MENU:
            from ..services.accounts_service import show_accounts_menu
            payload2 = show_accounts_menu(message.from_user.id, accounts_inline_kb)
            await _send_payload(message, state, payload2)

    @dp.message(Command("help"))
    async def cmd_help(message: types.Message, state: FSMContext):
        from .keyboards import HELP_TEXT
        await message.answer(HELP_TEXT, reply_markup=kb_main())

    @dp.message(F.text.casefold().in_({"ℹ️ помощь".casefold(), "помощь", "help"}))
    async def btn_help(message: types.Message, state: FSMContext):
        from .keyboards import HELP_TEXT
        await message.answer(HELP_TEXT, reply_markup=kb_main())

    @dp.message(F.text.casefold().in_({"🔁 рестарт".casefold(), "рестарт", "restart"}))
    async def btn_restart(message: types.Message, state: FSMContext):
        await state.clear()
        store.clear(message.chat.id)
        payload = auth_service.start_or_auth_screen(message.from_user.id, kb_auth)
        await _send_payload(message, state, payload)
        if payload.get("next_state") == AccountStates.SHOW_ACCOUNTS_MENU:
            from ..services.accounts_service import show_accounts_menu
            payload2 = show_accounts_menu(message.from_user.id, accounts_inline_kb)
            await _send_payload(message, state, payload2)

    @dp.message(F.text.casefold().in_({"❌ отмена".casefold(), "отмена", "cancel"}))
    async def btn_cancel(message: types.Message, state: FSMContext):
        await state.clear()
        store.clear(message.chat.id)
        payload = session_flow.reset_session(store, message.chat.id)
        await _send_payload(message, state, payload)

    # Auth menu buttons
    @dp.message(F.text.lower() == "зарегистрироваться")
    async def btn_register(message: types.Message, state: FSMContext):
        payload = auth_service.register_begin()
        await _send_payload(message, state, payload)

    @dp.message(F.text.lower() == "войти")
    async def btn_login(message: types.Message, state: FSMContext):
        payload = auth_service.login_begin()
        await _send_payload(message, state, payload)

    # Registration flow
    @dp.message(AuthStates.WAIT_INVITE_CODE_NEW)
    async def reg_invite(message: types.Message, state: FSMContext):
        res = auth_service.validate_invite(message.text or "")
        if "ok" in res:
            await state.update_data(invite_id=res["invite_id"])
            payload = auth_service.ask_login_new()
        else:
            payload = res
        await _send_payload(message, state, payload)

    @dp.message(AuthStates.WAIT_LOGIN_NEW)
    async def reg_login(message: types.Message, state: FSMContext):
        await state.update_data(reg_login=(message.text or "").strip())
        payload = auth_service.ask_password_new()
        await _send_payload(message, state, payload)

    @dp.message(AuthStates.WAIT_PASSWORD_NEW)
    async def reg_password(message: types.Message, state: FSMContext):
        data = await state.get_data()
        invite_id = data.get("invite_id")
        login = data.get("reg_login")
        payload = auth_service.do_register(message.from_user.id, invite_id, login, message.text or "")
        await state.clear()
        await _send_payload(message, state, payload)
        if payload.get("next_state") == AccountStates.SHOW_ACCOUNTS_MENU:
            payload2 = accounts_service.show_accounts_menu(message.from_user.id, accounts_inline_kb)
            await _send_payload(message, state, payload2)

    # Login flow
    @dp.message(AuthStates.WAIT_LOGIN_EXISTING)
    async def login_login(message: types.Message, state: FSMContext):
        await state.update_data(login=(message.text or "").strip())
        payload = auth_service.ask_password_existing()
        await _send_payload(message, state, payload)

    @dp.message(AuthStates.WAIT_PASSWORD_EXISTING)
    async def login_password(message: types.Message, state: FSMContext):
        data = await state.get_data()
        login = data.get("login")
        payload = auth_service.do_login(message.from_user.id, login, message.text or "")
        await state.clear()
        await _send_payload(message, state, payload)
        if payload.get("next_state") == AccountStates.SHOW_ACCOUNTS_MENU:
            payload2 = accounts_service.show_accounts_menu(message.from_user.id, accounts_inline_kb)
            await _send_payload(message, state, payload2)

    # Accounts menu callbacks
    @dp.callback_query(F.data == "acct_logout")
    async def cb_logout(call: types.CallbackQuery, state: FSMContext):
        await call.answer()
        payload = auth_service.do_logout(call.from_user.id)
        await _send_payload(call.message, state, payload)
        store.clear(call.message.chat.id)
        await state.clear()

    @dp.callback_query(F.data == "acct_add")
    async def cb_add(call: types.CallbackQuery, state: FSMContext):
        await call.answer()
        payload = accounts_service.add_account_name_prompt(call.from_user.id)
        await _send_payload(call.message, state, payload)

    @dp.message(AccountStates.ADD_WAIT_NAME)
    async def add_wait_name(message: types.Message, state: FSMContext):
        await state.update_data(new_acct_name=(message.text or "").strip())
        payload = accounts_service.add_account_token_prompt(message.from_user.id)
        await _send_payload(message, state, payload)

    @dp.message(AccountStates.ADD_WAIT_TOKEN)
    async def add_wait_token(message: types.Message, state: FSMContext):
        data = await state.get_data()
        name = data.get("new_acct_name")
        payload = accounts_service.add_account_save(message.from_user.id, name, message.text or "")
        await state.clear()
        await _send_payload(message, state, payload)
        if payload.get("refresh_accounts"):
            payload2 = accounts_service.show_accounts_menu(message.from_user.id, accounts_inline_kb)
            await _send_payload(message, state, payload2)

    @dp.message(Steps.waiting_token)
    async def waiting_token_handler(message: types.Message, state: FSMContext):
        payload = session_flow.got_token(store, message.chat.id, message.text or "")
        await _send_payload(message, state, payload)

    @dp.callback_query(F.data == "acct_edit")
    async def cb_edit(call: types.CallbackQuery, state: FSMContext):
        await call.answer()
        payload = accounts_service.edit_choose_account_prompt(
            lambda accs: accounts_inline_kb(accs, include_actions=False),
            call.from_user.id,
        )
        await _send_payload(call.message, state, payload)

    @dp.callback_query(AccountStates.EDIT_CHOOSE_ACCOUNT, F.data.startswith("acct:"))
    async def pick_edit_account(call: types.CallbackQuery, state: FSMContext):
        await call.answer()
        acct_id = int(call.data.split(":")[1])
        user = get_user_by_telegram(call.from_user.id)
        acc = get_account_by_id(acct_id)
        if not user or not acc or int(acc["user_id"]) != int(user["id"]):
            await call.message.answer("Доступ запрещён. Сначала авторизуйся.")
            await state.set_state(AccountStates.SHOW_ACCOUNTS_MENU)
            return
        await state.update_data(edit_acct_id=acct_id)
        payload = accounts_service.edit_choose_field_prompt(kb_edit_field())
        await call.message.answer(payload["text_messages"][0]["text"], reply_markup=payload["text_messages"][0]["reply_markup"])
        await state.set_state(AccountStates.EDIT_CHOOSE_FIELD)

    @dp.message(AccountStates.EDIT_CHOOSE_FIELD)
    async def edit_choose_field(message: types.Message, state: FSMContext):
        data = await state.get_data()
        acct_id = data.get("edit_acct_id")
        txt = (message.text or "").lower()
        if "имя" in txt:
            await state.set_state(AccountStates.EDIT_WAIT_NEW_NAME)
            await message.answer("Новое имя?", reply_markup=None)
        elif "токен" in txt:
            await state.set_state(AccountStates.EDIT_WAIT_NEW_TOKEN)
            await message.answer("Новый токен WB?", reply_markup=None)
        else:
            await message.answer("Выберите 'Имя ЛК' или 'Токен WB'", reply_markup=kb_edit_field())

    @dp.message(AccountStates.EDIT_WAIT_NEW_NAME)
    async def edit_new_name(message: types.Message, state: FSMContext):
        data = await state.get_data()
        acct_id = data.get("edit_acct_id")
        payload = accounts_service.edit_update_name(acct_id, message.from_user.id, message.text or "")
        await state.clear()
        await _send_payload(message, state, payload)
        if payload.get("refresh_accounts"):
            payload2 = accounts_service.show_accounts_menu(message.from_user.id, accounts_inline_kb)
            await _send_payload(message, state, payload2)

    @dp.message(AccountStates.EDIT_WAIT_NEW_TOKEN)
    async def edit_new_token(message: types.Message, state: FSMContext):
        data = await state.get_data()
        acct_id = data.get("edit_acct_id")
        payload = accounts_service.edit_update_token(acct_id, message.from_user.id, message.text or "")
        await state.clear()
        await _send_payload(message, state, payload)
        if payload.get("refresh_accounts"):
            payload2 = accounts_service.show_accounts_menu(message.from_user.id, accounts_inline_kb)
            await _send_payload(message, state, payload2)

    @dp.callback_query(F.data == "acct_del")
    async def cb_del(call: types.CallbackQuery, state: FSMContext):
        await call.answer()
        payload = accounts_service.delete_choose_account_prompt(
            lambda accs: accounts_inline_kb(accs, include_actions=False),
            call.from_user.id,
        )
        await _send_payload(call.message, state, payload)

    @dp.callback_query(AccountStates.DELETE_CHOOSE_ACCOUNT, F.data.startswith("acct:"))
    async def pick_delete_account(call: types.CallbackQuery, state: FSMContext):
        await call.answer()
        acct_id = int(call.data.split(":")[1])
        user = get_user_by_telegram(call.from_user.id)
        acc = get_account_by_id(acct_id)
        if not user or not acc or int(acc["user_id"]) != int(user["id"]):
            await call.message.answer("Доступ запрещён. Сначала авторизуйся.")
            await state.set_state(AccountStates.SHOW_ACCOUNTS_MENU)
            return
        name = acc["name"]
        await state.update_data(del_acct_id=acct_id)
        await call.message.answer(f"Точно удалить {name}? Да / Нет", reply_markup=delete_confirm_kb())
        await state.set_state(AccountStates.DELETE_CONFIRM)

    @dp.message(AccountStates.DELETE_CONFIRM)
    async def confirm_delete(message: types.Message, state: FSMContext):
        data = await state.get_data()
        acct_id = data.get("del_acct_id")
        text = (message.text or "").lower()
        refresh_accounts = False
        if text == "да":
            payload = accounts_service.delete_account_do(acct_id, message.from_user.id)
            refresh_accounts = bool(payload.get("refresh_accounts"))
            await _send_payload(message, state, payload)
        await state.clear()
        if text != "да" or refresh_accounts:
            payload2 = accounts_service.show_accounts_menu(message.from_user.id, accounts_inline_kb)
            await _send_payload(message, state, payload2)

    @dp.callback_query(F.data.startswith("acct:"))
    async def cb_pick_for_work(call: types.CallbackQuery, state: FSMContext):
        await call.answer()
        acct_id = int(call.data.split(":")[1])
        payload = accounts_service.choose_account_for_work(acct_id, call.from_user.id)
        if payload.get("allow_work"):
            text_messages = payload.get("text_messages", [])
            for tm in text_messages:
                await call.message.answer(
                    tm.get("text", ""),
                    parse_mode=tm.get("parse_mode"),
                    reply_markup=kb_main(),
                )
            await state.update_data(current_account_id=acct_id)
            await state.set_state(Steps.waiting_excel)
        else:
            await _send_payload(call.message, state, payload)

    # Business flow (token from selected account)
    @dp.message(Steps.waiting_excel, F.document.mime_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    async def got_excel(message: types.Message, state: FSMContext):
        chat = message.chat.id
        doc = message.document
        fpath = config.WORKDIR / f"{chat}_{int(__import__('time').time())}_{doc.file_name}"
        await message.bot.download(doc, destination=fpath)

        data = await state.get_data()
        acct_id = data.get("current_account_id")
        acc = get_account_by_id(acct_id)
        if not acc:
            await message.answer("ЛК не найден.", reply_markup=kb_main())
            return
        token = decrypt_token(acc["api_token"])  # WB token for this account

        # run the original flow but inject token into session store
        sess = store.get(chat)
        sess["wb_token"] = token
        store.set(chat, sess)

        await message.answer(
            "📥 Excel получен. Обрабатываю, запрашиваю статусы и стикеры у WB — это может занять пару минут...",
            reply_markup=kb_main(),
        )
        payload = session_flow.got_excel(store, chat, fpath)
        await _send_payload(message, state, payload)

    @dp.message(
        Steps.maybe_dict,
        F.document.mime_type.in_({"text/csv", "application/vnd.ms-excel", "application/octet-stream"}),
    )
    async def got_name2type_csv(message: types.Message, state: FSMContext):
        chat = message.chat.id
        doc = message.document
        fname = doc.file_name or "name2type.csv"
        dest = config.WORKDIR / f"{chat}_{int(__import__('time').time())}_{fname}"
        await message.bot.download(doc, destination=dest)
        payload = session_flow.got_dict_csv(store, chat, dest)
        await _send_payload(message, state, payload)

    @dp.message(Steps.maybe_dict)
    async def wait_name2type_fallback(message: types.Message, state: FSMContext):
        await message.answer(
            "Пришли CSV файл `name2type.csv` с колонками `name;type` и разделителем `;`, или повтори загрузку Excel заново.",
            reply_markup=kb_main(),
        )

    @dp.message(Steps.collecting_kiz)
    async def collecting_kiz(message: types.Message, state: FSMContext):
        if message.document:
            chat = message.chat.id
            fname = message.document.file_name or "upload"
            if fname.lower().endswith(".pdf"):
                dummy = config.WORKDIR / f"{chat}_{int(__import__('time').time())}_{fname}"
                payload = session_flow.collecting_kiz_file(store, chat, dummy)
                await _send_payload(message, state, payload)
            elif fname.lower().endswith(('.xlsx', '.xlsm', '.xls')):
                tmp_path = config.WORKDIR / f"{chat}_{int(__import__('time').time())}_{fname}"
                await message.bot.download(message.document, destination=tmp_path)
                payload = session_flow.collecting_kiz_excel(store, chat, tmp_path)
                tmp_path.unlink(missing_ok=True)
                await _send_payload(message, state, payload)
            else:
                tmp_path = config.WORKDIR / f"{chat}_{int(__import__('time').time())}_{fname}"
                await message.bot.download(message.document, destination=tmp_path)
                try:
                    content = tmp_path.read_text(encoding="utf-8-sig")
                except UnicodeDecodeError:
                    tmp_path.unlink(missing_ok=True)
                    await message.answer(
                        "Не удалось прочитать файл. Пришли текстовый файл в UTF-8 или отправь коды сообщением.",
                        reply_markup=kb_main(),
                    )
                    return
                tmp_path.unlink(missing_ok=True)
                payload = session_flow.collecting_kiz_lines(store, chat, content)
                await _send_payload(message, state, payload)
            return

        payload = session_flow.collecting_kiz_text(store, message.chat.id, message.text or "")
        await _send_payload(message, state, payload)

    @dp.message(Steps.confirm_print)
    async def confirm_print_handler(message: types.Message, state: FSMContext):
        payload = session_flow.confirm_print_choice(store, message.chat.id, message.text or "")
        finalize_now = payload.pop("finalize_now", False)
        await _send_payload(message, state, payload)
        if finalize_now:
            await message.answer("Принял.\n\nФормирую файлы…", reply_markup=kb_main())
            loop = asyncio.get_running_loop()
            final_payload = await loop.run_in_executor(None, session_flow.finalize_and_build, store, message.chat.id)
            await _send_payload(message, state, final_payload)

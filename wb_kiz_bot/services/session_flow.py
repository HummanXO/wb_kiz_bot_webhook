import os
import re
import time
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd

from .. import config
from ..bot.fsm_states import Steps
from ..bot.keyboards import kb_main, kb_yes_no, HELP_TEXT
from ..storage.session_store import InMemorySessionStore
from ..utils.helpers import norm_name, read_name2type_csv, detect_kiz_col, sort_assignments_by_qty_then_name
from ..services.kiz_assigner import (
    assign_kiz_for_type,
    normalize_kiz,
    is_valid_kiz,
    prepare_kiz_pool,
    sanitize_kiz_list,
    human_readable_kiz,
    strip_gs_separators,
    GS,
)
from ..services.order_processing import (
    detect_excel_profile,
    explain_required_excel,
    read_and_prepare_excel,
    filter_confirm_orders,
    map_types,
)
from ..services.report_builder import (
    build_labels_pdf,
    build_picking_pdf,
    write_filled_excel,
)
from ..wb_api.wildberries_client import (
    check_wb_token,
    wb_fetch_stickers,
    gather_enriched_orders,
)


Payload = Dict[str, Any]


logger = logging.getLogger(__name__)


def _payload(texts: List[Dict[str, Any]] = None, docs: List[Dict[str, Any]] = None, next_state: Optional[Any] = None, clear: bool = False) -> Payload:
    return {
        "text_messages": texts or [],
        "documents": docs or [],
        "next_state": next_state,
        "clear_session": clear,
    }


def _normalize_manual_line(line: str) -> str:
    s = (line or "").strip()
    if not s:
        return ""
    # Replace visible representations of GS with actual GS character
    s = s.replace("\\x1d", GS)
    s = s.replace("\\u001d", GS)
    s = s.replace("␟", GS)
    s = s.replace("\u241d", GS)
    s = s.replace("\x1d", GS)
    s = re.sub(r"_x0*01d_", GS, s, flags=re.IGNORECASE)
    s = s.replace("\r", "")
    return s


def _split_manual_entries(payload: Any) -> List[str]:
    items = [payload] if isinstance(payload, str) else list(payload or [])
    result: List[str] = []
    for item in items:
        if not item:
            continue
        normalized = str(item).replace("\r", "\n")
        for part in normalized.split("\n"):
            if part.strip():
                result.append(part)
    return result


def reset_session(store: InMemorySessionStore, chat_id: int) -> Payload:
    store.clear(chat_id)
    return _payload([
        {"text": "Сессия сброшена. Нажмите /start", "reply_markup": kb_main()}
    ], next_state=None, clear=True)


def start(store: InMemorySessionStore, chat_id: int) -> Payload:
    store.set(chat_id, {})
    return _payload([
        {"text": "Привет! Пришли *WB API токен* (строкой)", "parse_mode": "Markdown", "reply_markup": kb_main()}
    ], next_state=Steps.waiting_token)


def help_payload() -> Payload:
    return _payload([
        {"text": HELP_TEXT, "reply_markup": kb_main()}
    ])


def got_token(store: InMemorySessionStore, chat_id: int, token: str) -> Payload:
    token = (token or "").strip()
    if not token or len(token) < 10:
        return _payload([
            {"text": "Токен пустой/слишком короткий. Пришлите корректный WB API токен.", "reply_markup": kb_main()}
        ])

    ok, err = check_wb_token(config.API_BASE, token)
    if not ok:
        return _payload([
            {"text": f"Токен не принят WB: {err}\nПришлите другой токен.", "reply_markup": kb_main()}
        ])

    sess = store.get(chat_id)
    sess["wb_token"] = token
    store.set(chat_id, sess)

    return _payload([
        {"text": "Ок. Теперь пришлите *Excel из ЛК WB* (файл .xlsx).", "parse_mode": "Markdown", "reply_markup": kb_main()}
    ], next_state=Steps.waiting_excel)


def got_excel(store: InMemorySessionStore, chat_id: int, file_path: Path) -> Payload:
    try:
        raw_df = pd.read_excel(file_path)
        logger.info("chat %s: Excel read (%s rows)", chat_id, len(raw_df))
    except Exception as e:
        return _payload([
            {"text": f"Не удалось прочитать Excel: {e}", "reply_markup": kb_main()}
        ])

    profile = detect_excel_profile(raw_df)
    if profile != "WB_ORDERS":
        if profile == "SGTIN_TEMPLATE":
            return _payload([
                {"text": "Этот файл похож на шаблон SGTIN/КИЗ, а нужен — *список заданий (заказы) из ЛК WB*.\n" + explain_required_excel(raw_df), "parse_mode": "Markdown", "reply_markup": kb_main()}
            ])
        else:
            return _payload([
                {"text": explain_required_excel(raw_df), "reply_markup": kb_main()}
            ])

    logger.info("chat %s: detecting Excel profile", chat_id)
    try:
        df, id_col, name_col = read_and_prepare_excel(file_path)
    except ValueError:
        return _payload([
            {"text": explain_required_excel(raw_df), "reply_markup": kb_main()}
        ])

    sess = store.get(chat_id)
    token = sess.get("wb_token")
    if not token:
        return _payload([
            {"text": "Требуется WB токен. Нажмите /start", "reply_markup": kb_main()}
        ])

    logger.info("chat %s: fetching order statuses, rows=%s", chat_id, len(df))
    try:
        df_confirm, confirm_ids, not_confirm_ids = filter_confirm_orders(config.API_BASE, token, df)
    except Exception as e:
        return _payload([
            {"text": f"Ошибка запроса статусов (/orders/status): {e}", "reply_markup": kb_main()}
        ])
    logger.info("chat %s: confirm=%s not_confirm=%s", chat_id, len(confirm_ids), len(not_confirm_ids))

    if not confirm_ids:
        return _payload([
            {"text": "❌ Ни одно задание из Excel не в статусе `confirm`.\nСначала добей статус `confirm` в ЛК WB, потом снова прогоняй.", "reply_markup": kb_main()}
        ])

    logger.info("chat %s: fetching stickers for %s orders", chat_id, len(confirm_ids))
    try:
        stickers_map = wb_fetch_stickers(config.API_BASE, token, confirm_ids, config.LABEL_SIZE)
    except Exception as e:
        return _payload([
            {"text": f"Ошибка запроса стикеров (/orders/stickers): {e}", "reply_markup": kb_main()}
        ])
    logger.info("chat %s: stickers fetched", chat_id)

    missing_from_confirm = [oid for oid in confirm_ids if not stickers_map.get(oid, {}).get("png")]
    if missing_from_confirm:
        msg = (
            "⚠ Части confirm-заданий WB не вернул стикеры.\n"
            "Проверь эти orderId вручную:\n" + "\n".join(map(str, missing_from_confirm[:30]))
        )
        confirm_ids = [oid for oid in confirm_ids if oid not in missing_from_confirm]
        df_confirm = df_confirm[df_confirm["_orderId"].isin(confirm_ids)].copy()
        if df_confirm.empty:
            return _payload([
                {"text": "❌ WB не отдал стикеры ни по одному confirm-заказу. Печатать нечего.", "reply_markup": kb_main()}
            ])
        texts = [
            {"text": f"✅ Готово к печати (confirm): {len(confirm_ids)} шт.", "reply_markup": kb_main()},
            {"text": msg, "reply_markup": kb_main()},
        ]
    else:
        lines = [f"✅ Готово к печати (confirm): {len(confirm_ids)} шт."]
        if not_confirm_ids:
            lines.append(f"⏳ Ещё не confirm: {len(not_confirm_ids)} шт. (они не пойдут сейчас)")
        texts = [{"text": "\n".join(lines), "reply_markup": kb_main()}]

    sess["wb_stickers_cache"] = stickers_map
    sess["excel_path"] = str(file_path)
    sess["raw_df"] = raw_df
    sess["df_raw"] = df_confirm.copy()
    sess["id_col"] = id_col
    sess["name_col"] = name_col

    kz_col = detect_kiz_col(raw_df)
    if kz_col in raw_df.columns:
        prefill_map: Dict[int, str] = {}
        for idx, value in raw_df[kz_col].items():
            val = normalize_kiz(value)
            if is_valid_kiz(val):
                prefill_map[int(idx)] = strip_gs_separators(val)
        sess["prefill_map"] = prefill_map
        sess["kiz_col"] = kz_col
    else:
        sess["prefill_map"] = {}
        sess["kiz_col"] = None

    dict_path = config.WORKDIR / "name2type.csv"
    if not dict_path.exists():
        local = Path.cwd() / "name2type.csv"
        if local.exists():
            dict_path = local

    if not dict_path.exists():
        store.set(chat_id, sess)
        return _payload([
            {"text": "Не нашли `name2type.csv` (колонки: `name;type`, разделитель `;`). Пришлите CSV сюда.", "reply_markup": kb_main()}
        ], next_state=Steps.maybe_dict)

    try:
        t = read_name2type_csv(dict_path)
        t["name_key"] = t["name"].apply(norm_name)
        name2type = dict(zip(t["name_key"], t["type"]))
    except Exception as e:
        store.set(chat_id, sess)
        return _payload([
            {"text": f"Ошибка чтения name2type.csv: {e}\nПришлите корректный CSV.", "reply_markup": kb_main()}
        ], next_state=Steps.maybe_dict)

    df_mapped = map_types(df_confirm.copy(), name2type)
    unknown = df_mapped[df_mapped["_type"].isna()]
    if not unknown.empty:
        samples = (
            df_mapped.loc[unknown.index, "_itemName"].drop_duplicates().tolist()[:10]
        )
        store.set(chat_id, sess)
        return _payload([
            {"text": "В словаре нет типов для части наименований. Пришлите обновлённый `name2type.csv`.\nПримеры:\n- " + "\n- ".join(samples), "reply_markup": kb_main()}
        ], next_state=Steps.maybe_dict)

    sess["name2type"] = name2type
    sess["df"] = df_mapped
    store.set(chat_id, sess)

    return prepare_kiz_round(store, chat_id)


def got_dict_csv(store: InMemorySessionStore, chat_id: int, csv_path: Path) -> Payload:
    sess = store.get(chat_id)
    if not sess or "df_raw" not in sess:
        store.clear(chat_id)
        return _payload([
            {"text": "Сессия устарела. Нажми /start и загрузи Excel заново.", "reply_markup": kb_main()}
        ], next_state=None, clear=True)
    try:
        t = read_name2type_csv(csv_path)
        t["name_key"] = t["name"].apply(norm_name)
        name2type = dict(zip(t["name_key"], t["type"]))
    except Exception as e:
        return _payload([
            {"text": f"CSV не прочитан: {e}\nПроверь колонки `name;type` и разделитель `;`.", "reply_markup": kb_main()}
        ])

    df_confirm = sess["df_raw"].copy()
    df_mapped = map_types(df_confirm, name2type)

    unknown = df_mapped[df_mapped["_type"].isna()]
    if not unknown.empty:
        samples = (
            df_mapped.loc[unknown.index, "_itemName"].drop_duplicates().tolist()[:10]
        )
        return _payload([
            {"text": "В словаре всё ещё есть неизвестные наименования. Подправь CSV.\nПримеры:\n- " + "\n- ".join(samples), "reply_markup": kb_main()}
        ])

    sess["name2type"] = name2type
    sess["df"] = df_mapped
    store.set(chat_id, sess)
    return prepare_kiz_round(store, chat_id)


def prepare_kiz_round(store: InMemorySessionStore, chat_id: int) -> Payload:
    sess = store.get(chat_id)
    df = sess["df"]

    type_order: List[str] = []
    for t in df["_type"].tolist():
        if t not in type_order:
            type_order.append(t)

    sess["type_order"] = type_order
    sess["kiz_by_type"] = {}
    sess["kiz_used_set"] = set()
    sess["kiz_progress_idx"] = 0
    sess["print_flags"] = {}
    sess["kiz_require_flags"] = {}

    prefill_map: Dict[int, str] = sess.get("prefill_map", {})
    prefill_by_type: Dict[str, List[str]] = {}
    used_prefill: set = set()

    for t in type_order:
        block = df[df["_type"] == t]
        collected: List[str] = []
        for _, row in block.iterrows():
            raw_idx = int(row.get("_raw_idx", -1))
            code = prefill_map.get(raw_idx)
            if code and code not in used_prefill and code not in collected:
                collected.append(code)
                used_prefill.add(code)
        prefill_by_type[t] = collected

    sess["prefill_by_type"] = prefill_by_type
    store.set(chat_id, sess)
    return ask_next_type_kiz(store, chat_id)


def ask_next_type_kiz(store: InMemorySessionStore, chat_id: int) -> Payload:
    sess = store.get(chat_id)
    df = sess["df"]
    type_order = sess["type_order"]

    i = sess["kiz_progress_idx"]
    if i >= len(type_order):
        return finalize_and_build(store, chat_id)

    t = type_order[i]
    need = int((df["_type"] == t).sum())

    prefill_all = sess.get("prefill_by_type", {}).get(t, [])
    already_used = sess["kiz_used_set"]
    prefill_unique: List[str] = []
    for code in prefill_all:
        if code not in already_used and code not in prefill_unique:
            prefill_unique.append(code)

    sess["current_type"] = t
    sess["current_need"] = need
    sess["current_prefill"] = prefill_unique[:need]
    sess.setdefault("kiz_require_flags", {})[t] = True
    sess.setdefault("manual_buffer", {}).pop(t, None)
    sess.setdefault("manual_ready", {})[t] = False
    store.set(chat_id, sess)

    return _prompt_kiz_collection(store, chat_id)


def _prompt_kiz_collection(store: InMemorySessionStore, chat_id: int) -> Payload:
    sess = store.get(chat_id)
    t = sess["current_type"]
    need = sess["current_need"]
    have = len(sess["current_prefill"])
    msg = (
        f"*Тип:* {t}\n"
        f"Нужно КИЗ: {need}. Уже валидных из Excel: {have}.\n"
        + (
            "Отправь `manual`, затем пришли КИЗ *текстом* (по одному в строке) или вложи .txt/.xlsx с одной колонкой."
            if need - have > 0
            else "Все уже есть — можно `skip`, чтобы использовать только Excel."
        )
        + "\n\nФормат КИЗ: `01..21..91..` — полный код с криптохвостом, символы GS не нужны. Загрузка PDF временно недоступна."
    )
    return _payload([
        {"text": msg, "parse_mode": "Markdown", "reply_markup": kb_main()}
    ], next_state=Steps.collecting_kiz)


def collecting_kiz_file(store: InMemorySessionStore, chat_id: int, pdf_path: Path) -> Payload:
    try:
        if pdf_path.exists():
            pdf_path.unlink()
    except Exception:
        pass
    logger.info("chat %s: PDF upload rejected for current type", chat_id)
    return _payload([
        {"text": "Загрузка PDF с КИЗ временно отключена. Используй `manual` и пришли КИЗ текстом (по одному в строке).", "reply_markup": kb_main()}
    ], next_state=Steps.collecting_kiz)


def _append_manual_codes(store: InMemorySessionStore, chat_id: int, raw_lines: List[str]) -> Payload:
    sess = store.get(chat_id)
    if not sess:
        return reset_session(store, chat_id)

    t = sess["current_type"]
    need = sess["current_need"]
    prefill = list(sess["current_prefill"])
    used = sess["kiz_used_set"]

    manual_buffer: Dict[str, List[str]] = sess.setdefault("manual_buffer", {})
    existing_valid = sanitize_kiz_list(manual_buffer.get(t, []))
    manual_buffer[t] = existing_valid  # store only sanitized valid strings

    existing_set = set(existing_valid)
    valid_new: List[str] = []
    invalid_count = 0
    duplicate_count = 0

    for raw in raw_lines:
        norm = _normalize_manual_line(raw)
        if not norm:
            continue
        if not is_valid_kiz(norm):
            invalid_count += 1
            continue
        if norm in existing_set or norm in valid_new or norm in used:
            duplicate_count += 1
            continue
        valid_new.append(norm)

    manual_buffer[t] = existing_valid + valid_new

    prefill_clean, uniq_new, dropped_all = prepare_kiz_pool(prefill, manual_buffer[t], used)
    total_unique = len(prefill_clean) + len(uniq_new)
    missing = max(0, need - total_unique)

    store.set(chat_id, sess)

    def _status_text(prefix: str) -> str:
        parts = [prefix]
        if invalid_current:
            parts.append(f"Игнорировано некорректных строк: {len(invalid_current)}")
        if duplicate_current:
            parts.append(f"Повторы: {len(set(duplicate_current))}")
        return "\n".join(parts)

    if missing > 0:
        accepted = len(valid_new)
        logger.info(
            "chat %s: buffered %s manual KIZ for %s (need %s more)",
            chat_id,
            accepted,
            t,
            missing,
        )
        msg_lines = [
            f"Принято {accepted} из {need - len(prefill_clean)} КИЗ для типа «{t}». Осталось прислать {missing}."
        ]
        if invalid_count:
            msg_lines.append(f"Игнорировано некорректных строк: {invalid_count}")
        if duplicate_count:
            msg_lines.append(f"Повторы: {duplicate_count}")
        msg = "\n".join(msg_lines)
        return _payload([
            {"text": msg, "reply_markup": kb_main()}
        ], next_state=Steps.collecting_kiz)

    taken, dropped_final, used_updated = assign_kiz_for_type(used, t, prefill, manual_buffer[t], need)
    sess["kiz_used_set"] = used_updated
    sess.setdefault("kiz_by_type", {})[t] = taken
    note_lines: List[str] = []
    if dropped_final:
        dropped_clean = sanitize_kiz_list(dropped_final)
        if dropped_clean:
            sample = ", ".join(dropped_clean[:3])
            note_lines.append(f"Отброшено (повторы/лишние): {len(dropped_clean)} ({sample})")
    if invalid_count:
        note_lines.append(f"Игнорировано некорректных строк: {invalid_count}")
    if duplicate_count:
        note_lines.append(f"Повторы: {duplicate_count}")

    manual_buffer.pop(t, None)
    sess.setdefault("manual_ready", {}).pop(t, None)
    logger.info(
        "chat %s: accepted %s KIZ for %s (dropped=%s)",
        chat_id,
        len(taken),
        t,
        len(dropped_final),
    )
    store.set(chat_id, sess)

    text = f"Ок, для типа {t} принято {len(taken)} КИЗ."
    if note_lines:
        text += "\n" + "\n".join(note_lines)

    follow = ask_print_flag_for_current_type(store, chat_id)
    texts = [{"text": text, "reply_markup": kb_main()}]
    texts.extend(follow.get("text_messages", []))
    return _payload(texts, follow.get("documents"), follow.get("next_state"))


def collecting_kiz_text(store: InMemorySessionStore, chat_id: int, text: str) -> Payload:
    sess = store.get(chat_id)
    t = sess["current_type"]
    need = sess["current_need"]
    prefill = list(sess["current_prefill"])

    txt_raw = text or ""
    txt = txt_raw.strip().lower()
    if txt == "skip":
        try:
            taken, dropped, used = assign_kiz_for_type(sess["kiz_used_set"], t, prefill, [], need)
        except ValueError as e:
            return _payload([
                {"text": f"`skip` нельзя: {e}", "reply_markup": kb_main()}
            ])
        sess["kiz_used_set"] = used
        sess.setdefault("kiz_by_type", {})[t] = taken
        sess.setdefault("manual_buffer", {}).pop(t, None)
        sess.setdefault("manual_ready", {}).pop(t, None)
        logger.info("chat %s: used Excel KIZ for %s via skip", chat_id, t)
        store.set(chat_id, sess)
        texts = [{"text": f"Ок, взял КИЗ из Excel для типа {t}: {len(taken)}.", "reply_markup": kb_main()}]
        follow = ask_print_flag_for_current_type(store, chat_id)
        texts.extend(follow.get("text_messages", []))
        return _payload(texts, follow.get("documents"), follow.get("next_state"))

    if txt == "manual":
        sess.setdefault("manual_buffer", {}).pop(t, None)
        sess.setdefault("manual_ready", {})[t] = True
        store.set(chat_id, sess)
        return _payload([
            {"text": "Ок, пришли КИЗ *по одному в строке* одним сообщением или вложи .txt/.xlsx с одной колонкой:\n`01..21..91..\n01..21..91..\n...`\nФормат — полный код с криптохвостом, символы GS не нужны.", "parse_mode": "Markdown", "reply_markup": kb_main()}
        ])

    entries = _split_manual_entries(txt_raw)
    if entries:
        manual_ready = sess.setdefault("manual_ready", {})
        if not manual_ready.get(t):
            return _payload([
                {"text": "Сначала напиши `manual`, затем пришли КИЗ списком или вложи .txt/.xlsx.", "reply_markup": kb_main()}
            ], next_state=Steps.collecting_kiz)
        return _append_manual_codes(store, chat_id, entries)

    return _payload([
        {"text": "Напиши `manual`, затем пришли КИЗ текстом (по одному в строке) или приложи .txt/.xlsx с одной колонкой. Формат: `01..21..91..` (полный код с криптохвостом без GS). Либо `skip`, если хватает Excel.", "reply_markup": kb_main()}
    ])


def collecting_kiz_lines(store: InMemorySessionStore, chat_id: int, lines: Any) -> Payload:
    sess = store.get(chat_id)
    if not sess or "current_type" not in sess:
        return reset_session(store, chat_id)

    t = sess["current_type"]
    manual_flags = sess.setdefault("manual_ready", {})
    if not manual_flags.get(t):
        return _payload([
            {"text": "Сначала напиши `manual`, затем пришли КИЗ списком или приложи .txt/.xlsx с одной колонкой.", "reply_markup": kb_main()}
        ], next_state=Steps.collecting_kiz)

    entries = _split_manual_entries(lines)
    if not entries:
        return _payload([
            {"text": "Файл пустой. Пришли КИЗ текстом по одному в строке.", "reply_markup": kb_main()}
        ], next_state=Steps.collecting_kiz)
    return _append_manual_codes(store, chat_id, entries)


def collecting_kiz_excel(store: InMemorySessionStore, chat_id: int, path: Path) -> Payload:
    try:
        df = pd.read_excel(path, dtype=str)
    except Exception as e:
        return _payload([
            {"text": f"Не удалось прочитать Excel с КИЗ: {e}", "reply_markup": kb_main()}
        ], next_state=Steps.collecting_kiz)

    if df.empty:
        return _payload([
            {"text": "Excel пустой. Пришли КИЗ текстом или другим файлом.", "reply_markup": kb_main()}
        ], next_state=Steps.collecting_kiz)

    first_col = df.columns[0]
    values = [str(v) for v in df[first_col].dropna().tolist()]
    if values and values[0].strip().lower().startswith("к"):
        values = values[1:]

    lines = [v.strip() for v in values if str(v).strip()]
    if not lines:
        return _payload([
            {"text": "В Excel не нашли значений в первой колонке. Проверь файл.", "reply_markup": kb_main()}
        ], next_state=Steps.collecting_kiz)

    return collecting_kiz_lines(store, chat_id, lines)


def ask_print_flag_for_current_type(store: InMemorySessionStore, chat_id: int) -> Payload:
    sess = store.get(chat_id)
    t = sess["current_type"]
    return _payload([
        {"text": (
            f"Печатать ли КИЗ (DataMatrix) на этикетках для типа «{t}»?\n"
            "✅ Печатать — labels_<t>.pdf будет WB-стикер + КИЗ.\n"
            "❌ Не печатать — labels_<t>.pdf будет ТОЛЬКО WB-стикер без КИЗ.\n"
            "В обоих случаях picking_list_<t>.pdf всё равно сделаем.\n"
            "И КИЗы уже занесены в Excel."
        ), "reply_markup": kb_yes_no()}
    ], next_state=Steps.confirm_print)


def confirm_print_choice(store: InMemorySessionStore, chat_id: int, text: str) -> Payload:
    sess = store.get(chat_id)
    t = sess["current_type"]
    txt = (text or "").strip().lower()

    if "не печат" in txt or "непечат" in txt or "не печата" in txt:
        sess["print_flags"][t] = False
    elif "печатать" in txt:
        sess["print_flags"][t] = True
    else:
        return _payload([
            {"text": "Жми кнопку:\n✅ Печатать\n❌ Не печатать", "reply_markup": kb_yes_no()}
        ], next_state=Steps.confirm_print)

    sess["kiz_progress_idx"] += 1
    store.set(chat_id, sess)

    finalize_needed = sess["kiz_progress_idx"] >= len(sess.get("type_order", []))
    if finalize_needed:
        payload = _payload([], next_state=Steps.confirm_print)
        payload["finalize_now"] = True
        return payload

    texts = [{"text": "Принял.", "reply_markup": kb_main()}]
    nxt = ask_next_type_kiz(store, chat_id)
    texts.extend(nxt["text_messages"])  # chain next prompt
    payload = _payload(texts, nxt.get("documents") or [], nxt.get("next_state"))
    payload["finalize_now"] = False
    return payload


def finalize_and_build(store: InMemorySessionStore, chat_id: int) -> Payload:
    sess = store.get(chat_id)
    token = sess["wb_token"]
    df = sess["df"].copy()
    type_order = sess["type_order"]
    kiz_by_type = sess["kiz_by_type"]
    print_flags = sess["print_flags"]
    require_flags = sess.get("kiz_require_flags", {})

    for t in type_order:
        need = int((df["_type"] == t).sum())
        have = len(kiz_by_type.get(t, []))
        if require_flags.get(t, True):
            if have != need:
                return _payload([
                    {"text": f"[ERROR] Для типа '{t}' КИЗ: {have} из {need}. Дополни ввод.", "reply_markup": kb_main()}
                ])
        else:
            if have:
                kiz_by_type[t] = []
            continue

    stickers_map = sess.get("wb_stickers_cache") or {}
    if not stickers_map:
        order_ids = df["_orderId"].tolist()
        try:
            stickers_map = wb_fetch_stickers(config.API_BASE, token, order_ids, config.LABEL_SIZE)
        except Exception as e:
            return _payload([
                {"text": f"Ошибка запроса стикеров: {e}", "reply_markup": kb_main()}
            ])
        sess["wb_stickers_cache"] = stickers_map

    raw_path = Path(sess["excel_path"])
    raw_df = sess.get("raw_df")
    if raw_df is None:
        raw_df = pd.read_excel(raw_path)

    df["_idx"] = range(len(df))
    idx_map: Dict[int, str] = {}
    assignments: List[dict] = []

    logger.info("chat %s: finalizing build for %s types", chat_id, len(type_order))

    for t in type_order:
        block = df[df["_type"] == t].sort_values(by="_idx")
        requires = require_flags.get(t, True)
        kiz_list = kiz_by_type.get(t, [])
        j = 0
        for _, row in block.iterrows():
            oid = int(row["_orderId"])
            name = str(row["_itemName"])

            raw_idx_val = row.get("_raw_idx") if "_raw_idx" in row else None
            try:
                raw_idx = (
                    int(raw_idx_val)
                    if raw_idx_val == raw_idx_val
                    else None
                )
            except Exception:
                raw_idx = None

            if raw_idx is None or raw_idx in idx_map:
                candidates = raw_df.index[
                    (raw_df[sess["id_col"]] == oid)
                    & (raw_df[sess["name_col"]] == name)
                ].tolist()
                target = next(
                    (ci for ci in candidates if ci not in idx_map),
                    candidates[0] if candidates else None,
                )
                if target is None:
                    order_candidates = raw_df.index[
                        raw_df[sess["id_col"]] == oid
                    ].tolist()
                    target = next(
                        (ci for ci in order_candidates if ci not in idx_map),
                        order_candidates[0] if order_candidates else 0,
                    )
            else:
                target = raw_idx

            if requires:
                kz_full = strip_gs_separators(kiz_list[j])
                kz_human = human_readable_kiz(kz_full)
                j += 1
                idx_map[target] = kz_full
            else:
                kz_full = ""
                kz_human = ""
                idx_map[target] = ""

            assignments.append(
                {
                    "orderId": oid,
                    "itemName": name,
                    "type": t,
                    "КИЗ": kz_full,
                    "kiz_full": kz_full,
                    "kiz_human": kz_human,
                    "kiz_short": kz_human,
                }
            )

    assignments_sorted = sort_assignments_by_qty_then_name(assignments, df)

    outdir = config.WORKDIR / f"out_{chat_id}_{int(time.time())}"
    outdir.mkdir(parents=True, exist_ok=True)

    filled_path = outdir / "filled.xlsx"
    write_filled_excel(raw_path, filled_path, idx_map)

    texts: List[Dict[str, Any]] = []

    content_token = token or config.CONTENT_TOKEN
    try:
        enriched = gather_enriched_orders(
            config.API_BASE,
            token,
            content_token,
            config.ORDERS_LOOKBACK_DAYS,
            [a["orderId"] for a in assignments_sorted],
        )
    except Exception:
        traceback.print_exc()
        enriched = {}

    created_files: List[Path] = []

    raw_name = Path(sess["excel_path"]).stem
    m = re.search(r"(WB-GI-\d+)", raw_name, re.IGNORECASE)
    base_title_number = m.group(1) if m else raw_name
    from datetime import datetime
    dt_str = datetime.now().strftime("%d.%m.%Y")

    for t in type_order:
        assigns_t = [a for a in assignments_sorted if a["type"] == t]
        if not assigns_t:
            continue
        logger.info(
            "chat %s: building outputs for type %s (orders=%s)",
            chat_id,
            t,
            len(assigns_t),
        )

        rows_for_pdf: List[dict] = []
        pairs_for_labels: List[dict] = []

        for a in assigns_t:
            oid = a["orderId"]
            info = stickers_map.get(oid, {}) if stickers_map else {}
            e = enriched.get(oid, {})

            photo_bytes = e.get("photo_bytes")
            brand = e.get("brand") or ""
            name = e.get("title") or a["itemName"]
            size_val = e.get("size") or "ONE SIZE"
            color_val = e.get("color") or ""
            vendor = e.get("vendorCode") or ""
            part_a = str(info.get("partA") or e.get("partA") or "").strip()
            part_b = str(info.get("partB") or "").strip()
            sticker_code = (
                f"{part_a} {part_b}".strip()
                if (part_a or part_b)
                else (part_a or str(oid))
            )

            rows_for_pdf.append(
                {
                    "orderId": oid,
                    "photo_bytes": photo_bytes,
                    "brand": brand,
                    "name": name,
                    "size": size_val,
                    "color": color_val,
                    "vendor": vendor,
                    "sticker": sticker_code,
                }
            )

            pairs_for_labels.append(
                {
                    "orderId": oid,
                    "wb_png": info.get("png"),
                    "kiz_full": a.get("kiz_full", a["КИЗ"]),
                    "kiz_human": a.get("kiz_human", ""),
                }
            )

        if not rows_for_pdf:
            for a in assigns_t:
                oid = a["orderId"]
                info = stickers_map.get(oid, {}) if stickers_map else {}
                part_a = str(info.get("partA") or "").strip()
                part_b = str(info.get("partB") or "").strip()
                sticker_code = (
                    f"{part_a} {part_b}".strip()
                    if (part_a or part_b)
                    else str(oid)
                )
                rows_for_pdf.append(
                    {
                        "orderId": oid,
                        "photo_bytes": None,
                        "brand": "",
                        "name": a["itemName"],
                        "size": "ONE SIZE",
                        "color": "",
                        "vendor": "",
                        "sticker": sticker_code,
                    }
                )

        picking_pdf_path = outdir / f"picking_list_{t}.pdf"
        build_picking_pdf(
            rows_for_pdf,
            picking_pdf_path,
            title_number=f"{base_title_number} ({t})",
            dt_str=dt_str,
        )
        created_files.append(picking_pdf_path)

        with_kiz = bool(print_flags.get(t, False))
        labels_path = outdir / f"labels_{t}.pdf"
        build_labels_pdf(
            pairs_for_labels,
            labels_path,
            config.LABEL_SIZE,
            with_kiz=with_kiz,
        )
        created_files.append(labels_path)
        logger.info(
            "chat %s: type %s build complete (labels with_kiz=%s)",
            chat_id,
            t,
            with_kiz,
        )

    docs = []
    docs.append({"path": str(filled_path), "caption": "filled.xlsx — исходный Excel + колонка «КИЗ»"})
    for p in created_files:
        docs.append({"path": str(p), "caption": p.name})

    texts.append({"text": "Готово ✅ Можешь нажать «🔁 Рестарт», чтобы обработать ещё один файл.", "reply_markup": kb_main()})
    logger.info("chat %s: build complete, files=%s", chat_id, [p.name for p in created_files])

    return _payload(texts, docs, next_state=None)

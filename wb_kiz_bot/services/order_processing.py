import pandas as pd
from pathlib import Path
from typing import Dict, List, Tuple

from ..utils.helpers import norm_name
from ..wb_api.wildberries_client import wb_fetch_status_map


REQ_ID_COLS = ["№ задания","orderId","order_id","ID задания","Номер задания","id","Id"]
REQ_NAME_COLS = ["Наименование","name","Название","Товар","Предмет"]


def detect_excel_profile(df: pd.DataFrame) -> str:
    cols = {str(c).strip() for c in df.columns}
    has_id = any(c in cols for c in REQ_ID_COLS)
    has_name = any(c in cols for c in REQ_NAME_COLS)

    sgtin_markers = {
        "SGTIN","Sgtin","sgtin",
        "КИЗ",
        "Код маркировки","Код_маркировки",
        "GTIN","gtin",
    }
    looks_like_sgtin = any(c in cols for c in sgtin_markers)

    if has_id and has_name:
        return "WB_ORDERS"
    if looks_like_sgtin and not has_id:
        return "SGTIN_TEMPLATE"
    return "UNKNOWN"


def explain_required_excel(df: pd.DataFrame) -> str:
    have = ", ".join(map(str, df.columns.tolist()[:20]))
    return (
        "Этот файл не похож на выгрузку заказов из ЛК WB.\n"
        "Нужен Excel со столбцами:\n"
        "  • «№ задания» (или orderId)\n"
        "  • «Наименование»\n"
        "Где взять: ЛК WB → Заказы → Экспорт (Excel).\n"
        f"Сейчас в файле вижу колонки: {have}"
    )


def read_and_prepare_excel(path: Path) -> Tuple[pd.DataFrame, str, str]:
    raw_df = pd.read_excel(path)

    id_col, name_col = None, None
    for c in REQ_ID_COLS:
        if c in raw_df.columns:
            id_col = c
            break
    for c in REQ_NAME_COLS:
        if c in raw_df.columns:
            name_col = c
            break
    if not id_col or not name_col:
        raise ValueError("bad_columns")

    df = raw_df.copy()
    df["_raw_idx"] = df.index

    def to_int(x):
        try:
            return int(str(x).strip())
        except Exception:
            return None

    df["_orderId"] = df[id_col].apply(to_int)
    df["_itemName"] = df[name_col].astype(str)
    df["_name_key"] = df["_itemName"].apply(norm_name)

    return df, id_col, name_col


def filter_confirm_orders(api_base: str, token: str, df: pd.DataFrame) -> Tuple[pd.DataFrame, List[int], List[int]]:
    bad_rows = df[df["_orderId"].isna()]
    if not bad_rows.empty:
        raise ValueError("bad_order_ids")

    df = df.dropna(subset=["_orderId"]).reset_index(drop=True)
    df["_orderId"] = df["_orderId"].astype(int)
    if len(df) == 0:
        raise ValueError("empty_after_clean")

    order_ids_all = df["_orderId"].tolist()
    status_map = wb_fetch_status_map(api_base, token, order_ids_all)

    confirm_ids: List[int] = []
    not_confirm_ids: List[int] = []
    for oid in order_ids_all:
        st = status_map.get(int(oid))
        if st == "confirm":
            confirm_ids.append(int(oid))
        else:
            not_confirm_ids.append(int(oid))

    df_confirm = df[df["_orderId"].isin(confirm_ids)].copy()
    return df_confirm, confirm_ids, not_confirm_ids


def map_types(df_confirm: pd.DataFrame, name2type: Dict[str, str]) -> pd.DataFrame:
    df_confirm = df_confirm.copy()
    df_confirm["_type"] = df_confirm["_name_key"].map(name2type)
    return df_confirm

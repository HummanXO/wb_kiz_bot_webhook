import base64
import io
import json
import random
import re
import time
import traceback
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import requests
from PIL import Image
from urllib3.exceptions import ProtocolError
from requests.exceptions import ChunkedEncodingError

from .. import config
from ..utils.helpers import norm_name

_PHOTO_CACHE_URL: Dict[str, bytes] = {}
_PHOTO_CACHE_NMID: Dict[int, bytes] = {}


def _photo_debug(*parts):
    if config.PHOTO_DEBUG:
        try:
            msg = " ".join(str(p) for p in parts)
        except Exception:
            msg = " ".join(map(repr, parts))
        print(f"[PHOTO] {msg}")


def _parse_label(label: str) -> Tuple[int, int]:
    try:
        w, h = map(int, label.lower().split("x"))
        if w <= 0 or h <= 0:
            raise ValueError
        return w, h
    except Exception:
        raise ValueError(f"Неверный LABEL_SIZE: {label}. Ожидаю '58x40' или '40x30'.")


def check_wb_token(api_base: str, token: str) -> Tuple[bool, str]:
    url = f"{api_base}/api/v3/orders/stickers"
    try:
        r = config.HTTP.post(
            url,
            headers={"Authorization": token, "Content-Type": "application/json"},
            params={"type": "png", "width": 58, "height": 40},
            json={"orders": [0]},
            timeout=25,
        )
    except Exception as e:
        return False, f"Network error: {e}"

    if r.status_code in (401, 403):
        try:
            j = r.json()
            return (
                False,
                f"{r.status_code}: {j.get('message') or j.get('detail') or 'Access denied'}",
            )
        except Exception:
            return False, f"{r.status_code}: access denied"
    return True, ""


def wb_fetch_status_map(api_base: str, token: str, order_ids: Sequence[int]) -> Dict[int, str]:
    out: Dict[int, str] = {}
    ids = list(dict.fromkeys(int(x) for x in order_ids if x is not None))

    for i in range(0, len(ids), 1000):
        chunk = ids[i : i + 1000]
        r = config.HTTP.post(
            f"{api_base}/api/v3/orders/status",
            headers={"Authorization": token, "Content-Type": "application/json"},
            json={"orders": chunk},
            timeout=30,
        )
        if r.status_code != 200:
            raise RuntimeError(
                f"/api/v3/orders/status {r.status_code}: {r.text[:500]}"
            )
        body = r.json() or {}
        arr = body.get("orders") or []
        if isinstance(arr, list):
            for row in arr:
                oid = row.get("id")
                st = row.get("supplierStatus")
                if oid is None or st is None:
                    continue
                try:
                    out[int(oid)] = str(st)
                except Exception:
                    pass
    return out


def wb_fetch_stickers(api_base: str, token: str, order_ids: Sequence[int], label: str) -> Dict[int, dict]:
    width, height = _parse_label(label)
    url = f"{api_base}/api/v3/orders/stickers"
    got: Dict[int, dict] = {}
    ids = list(dict.fromkeys(int(x) for x in order_ids))

    for i in range(0, len(ids), 100):
        chunk = ids[i : i + 100]
        tries = 0
        while True:
            tries += 1
            try:
                r = config.HTTP.post(
                    url,
                    headers={
                        "Authorization": token,
                        "Content-Type": "application/json",
                    },
                    params={"type": "png", "width": width, "height": height},
                    json={"orders": chunk},
                    timeout=60,
                )
                if r.status_code != 200:
                    body = r.text
                    try:
                        body = json.dumps(r.json(), ensure_ascii=False, indent=2)
                    except Exception:
                        pass
                    raise RuntimeError(f"[WB] {url} -> {r.status_code}\n{body}")
                data = r.json()
                if not isinstance(data, dict) or "stickers" not in data:
                    raise RuntimeError(f"[WB] bad response: {data}")
                for st in data.get("stickers") or []:
                    oid = st.get("orderId") or st.get("orderID")
                    f64 = st.get("file")
                    if not (oid and f64):
                        continue
                    try:
                        png_bytes = base64.b64decode(f64)
                    except Exception:
                        png_bytes = b""
                    entry = got.setdefault(int(oid), {})
                    entry["png"] = png_bytes
                    entry["partA"] = (
                        st.get("partA")
                        or st.get("partNumber")
                        or st.get("part")
                        or ""
                        or entry.get("partA")
                        or ""
                    )
                    entry["partB"] = st.get("partB") or entry.get("partB") or ""
                    entry["barcode"] = (
                        st.get("barcode") or entry.get("barcode") or ""
                    )
                break
            except (ChunkedEncodingError, ProtocolError):
                if tries >= 5:
                    raise
                time.sleep(0.7 * tries + random.random() * 0.2)
    return got


def wb_fetch_orders_recent_full(api_base: str, token: str, lookback_days: int = 30, limit: int = 100) -> List[dict]:
    now = datetime.now(timezone.utc)
    date_to = int(now.timestamp())
    date_from = int((now - timedelta(days=lookback_days)).timestamp())

    out_orders: List[dict] = []
    next_cursor = 0
    last_cursor_seen = None

    while True:
        params = {
            "limit": limit,
            "next": next_cursor,
            "dateFrom": date_from,
            "dateTo": date_to,
        }

        r = config.HTTP.get(
            f"{api_base}/api/v3/orders",
            headers={"Authorization": token},
            params=params,
            timeout=30,
        )
        if r.status_code != 200:
            raise RuntimeError(f"/api/v3/orders HTTP {r.status_code}: {r.text[:500]}")

        body = r.json() or {}
        batch = body.get("orders") or []
        if not isinstance(batch, list):
            batch = []

        out_orders.extend(batch)

        nxt = body.get("next")
        if nxt is None or nxt == last_cursor_seen or not batch:
            break
        last_cursor_seen = next_cursor
        next_cursor = nxt
        time.sleep(0.2)

    return out_orders


def _content_first_photo(card: dict) -> Optional[str]:
    photos = card.get("photos") or []
    if not isinstance(photos, list):
        return None
    for ph in photos:
        if not isinstance(ph, dict):
            continue
        for key in ("big", "c516x688", "c246x328", "square", "small", "large", "url"):
            val = ph.get(key)
            if isinstance(val, str) and val.strip():
                v = val.strip()
                if v.startswith("//"):
                    v = "https:" + v
                if v.startswith("http://") or v.startswith("https://"):
                    return v
    return None


def _content_normalize_card_entry(raw: dict) -> Tuple[int, dict]:
    card = raw
    if isinstance(raw, dict) and isinstance(raw.get("card"), dict):
        card = raw["card"].copy()
        wrap_nm = raw.get("nmID") or raw.get("nmId")
        if wrap_nm is not None and "nmID" not in card and "nmId" not in card:
            card["nmID"] = wrap_nm
    nm_val = None
    if isinstance(card, dict):
        nm_val = card.get("nmID") or card.get("nmId")
    try:
        nm_int = int(nm_val)
    except Exception:
        nm_int = 0
    if not isinstance(card, dict):
        card = {}
    return nm_int, card


def content_fetch_cards_for_nmids(content_token: str,
                                  nm_ids: Set[int],
                                  page_limit: int = 100,
                                  max_pages: int = 200,
                                  throttle: float = 0.2) -> Dict[int, dict]:
    out: Dict[int, dict] = {}
    left = set(int(x) for x in nm_ids if x)
    if not left or not content_token:
        return out

    SCONTENT = config.build_content_session(content_token)

    cursor: Dict[str, Any] = {"limit": page_limit}
    last_cursor_marker: Optional[Tuple[str, int]] = None

    for _page_i in range(max_pages):
        payload = {
            "settings": {
                "cursor": cursor,
                "filter": {"withPhoto": -1}
            }
        }

        r = SCONTENT.post(
            "https://content-api.wildberries.ru/content/v2/get/cards/list",
            params={"locale": "ru"},
            json=payload,
            timeout=40,
        )
        if r.status_code != 200:
            break

        body = r.json() or {}
        raw_cards = body.get("cards") or body.get("data") or []
        if isinstance(raw_cards, dict):
            raw_cards = (
                raw_cards.get("cards")
                or raw_cards.get("data")
                or raw_cards.get("list")
                or []
            )
        if not isinstance(raw_cards, list):
            raw_cards = []

        if not raw_cards:
            break

        for raw_entry in raw_cards:
            nm_int, card = _content_normalize_card_entry(raw_entry)
            if not nm_int:
                continue
            if nm_int in out:
                continue

            foto = _content_first_photo(card)
            out[nm_int] = {
                "nmId": nm_int,
                "title": card.get("title") or "",
                "vendorCode": card.get("vendorCode")
                               or card.get("supplierVendorCode")
                               or "",
                "brand": card.get("brand") or card.get("brandName") or "",
                "photoUrl": foto,
                "sizes": card.get("sizes") or [],
                "characteristics": card.get("characteristics") or [],
            }
            left.discard(nm_int)

        if not left:
            break

        cur = body.get("cursor") or {}
        upd = cur.get("updatedAt")
        c_nmid = cur.get("nmID")
        if not (isinstance(upd, str) and c_nmid is not None):
            break

        marker_now = (upd, int(c_nmid) if isinstance(c_nmid, int) else c_nmid)
        if last_cursor_marker == marker_now:
            break
        last_cursor_marker = marker_now

        cursor = {
            "limit": page_limit,
            "updatedAt": upd,
            "nmID": c_nmid,
        }
        time.sleep(throttle)

    return out


def _extract_color_from_card(card: dict) -> str:
    colors_arr = card.get("colors")
    if isinstance(colors_arr, list) and colors_arr:
        first = colors_arr[0]
        if isinstance(first, dict):
            for key in ("name", "value", "text", "title"):
                val = first.get(key)
                if val:
                    return str(val)
        elif first:
            return str(first)

    for ch in card.get("characteristics") or []:
        name_raw = (
            ch.get("name")
            or ch.get("charcName")
            or ch.get("parameterName")
            or ""
        )
        name = str(name_raw).lower()
        if "цвет" in name:
            value = ch.get("value")
            if isinstance(value, list) and value:
                for item in value:
                    if isinstance(item, dict):
                        for key in ("name", "value", "text", "title"):
                            val = item.get(key)
                            if val:
                                return str(val)
                    elif item:
                        return str(item)
                if value:
                    return str(value[0])
            if isinstance(value, dict):
                for key in ("name","value","text","title"):
                    val = value.get(key)
                    if val:
                        return str(val)
            if value:
                return str(value)
    return ""


def _match_size_and_barcode(card: dict, order_skus: List[str]) -> Tuple[str, str]:
    def _label(sz: dict) -> str:
        for key in (
            "techSizeName",
            "techSize",
            "name",
            "techSizeAltName",
            "brandSize",
            "value",
        ):
            val = sz.get(key)
            if isinstance(val, str) and val.strip():
                return val
        return ""

    def _iter_skus(sz: dict):
        for sku in sz.get("skus") or []:
            if isinstance(sku, dict):
                for key in ("barcode", "value", "sku"):
                    val = sku.get(key)
                    if val:
                        yield str(val)
            elif sku:
                yield str(sku)

    order_skus_set = {str(s) for s in order_skus if s}

    for sz in card.get("sizes") or []:
        label = _label(sz)
        for sku in _iter_skus(sz):
            if sku in order_skus_set:
                return label, sku

    for sz in card.get("sizes") or []:
        label = _label(sz)
        first_sku = next(_iter_skus(sz), "")
        if first_sku:
            return label, first_sku

    fallback_sku = next((s for s in order_skus_set if s), "")
    return "", fallback_sku


def _download_bytes(url: str) -> Optional[bytes]:
    try:
        r = config.HTTP.get(url, timeout=15)
        if r.status_code == 200:
            return r.content
        _photo_debug(f"GET {url} -> {r.status_code}")
    except Exception as e:
        _photo_debug(f"GET {url} error: {e}")
    return None


def _public_photo_by_nmid(nm: int) -> Optional[bytes]:
    try:
        params = {
            "appType": config.WB_CARD_APPTYPE,
            "curr": config.WB_CARD_CURR,
            "dest": config.WB_CARD_DEST,
            "locale": config.WB_CARD_LOCALE,
            "nm": int(nm),
        }
        if config.WB_CARD_SPP:
            params["spp"] = config.WB_CARD_SPP

        url = f"{config.WB_CARD_HOST}/cards/v1/detail"
        headers = {
            "User-Agent": "Mozilla/5.0",
            "Accept": "application/json, text/plain, */*",
        }
        _photo_debug(f"card.wb.ru query nm={nm}")
        r = config.HTTP.get(url, params=params, headers=headers, timeout=15)
        if r.status_code != 200:
            _photo_debug(f"card.wb.ru {r.status_code} nm={nm}")
            return None

        data = r.json() or {}
        products = ((data.get("data") or {}).get("products") or [])
        if not products:
            _photo_debug(f"card.wb.ru no products nm={nm}")
            return None

        media = products[0].get("media") or {}
        images = media.get("images") or []

        for img in images:
            if isinstance(img, dict):
                for k in ("big", "large", "hq", "preview", "url"):
                    link = img.get(k)
                    if isinstance(link, str):
                        norm = link.strip()
                        if norm.startswith("//"):
                            norm = "https:" + norm
                        if not (norm.startswith("http://") or norm.startswith("https://")):
                            continue
                        _photo_debug(f"fallback {norm[:60]}")
                        resp = config.HTTP.get(norm, timeout=15)
                        if resp.status_code == 200:
                            return resp.content
                        _photo_debug(f"fallback {resp.status_code}")
            elif isinstance(img, str):
                norm = img.strip()
                if norm.startswith("//"):
                    norm = "https:" + norm
                if not (norm.startswith("http://") or norm.startswith("https://")):
                    continue
                resp = config.HTTP.get(norm, timeout=15)
                if resp.status_code == 200:
                    return resp.content
    except Exception as e:
        _photo_debug(f"card.wb.ru fallback err {nm}: {e}")
    return None


def _download_photo_bytes(nmid: Optional[int], card_info: dict) -> Optional[bytes]:
    url = card_info.get("photoUrl")
    if url:
        if url in _PHOTO_CACHE_URL:
            return _PHOTO_CACHE_URL[url]
        data = _download_bytes(url)
        if data:
            _PHOTO_CACHE_URL[url] = data
            return data

    if nmid:
        if nmid in _PHOTO_CACHE_NMID:
            return _PHOTO_CACHE_NMID[nmid]
        fb = _public_photo_by_nmid(nmid)
        if fb:
            _PHOTO_CACHE_NMID[nmid] = fb
            return fb
    return None


def gather_enriched_orders(api_base: str,
                           token: str,
                           content_token: str,
                           lookback_days: int,
                           only_order_ids: Sequence[int]) -> Dict[int, dict]:
    want_set = set(int(x) for x in only_order_ids if x)

    all_orders = wb_fetch_orders_recent_full(api_base, token, lookback_days)
    orders_filtered = [
        o for o in all_orders
        if int(o.get("id") or 0) in want_set
    ]

    nmids_needed: Set[int] = set()
    order_meta: Dict[int, dict] = {}
    for o in orders_filtered:
        oid = int(o.get("id") or 0)
        nm_val = o.get("nmId")
        chrt_val = o.get("chrtId")
        skus_list = o.get("skus") or []
        if not skus_list:
            if isinstance(o.get("barcode"), list):
                skus_list = o["barcode"]
            elif o.get("barcode"):
                skus_list = [o["barcode"]]

        try:
            nm_int = int(nm_val)
        except Exception:
            nm_int = 0

        order_meta[oid] = {
            "nmId": nm_int or None,
            "chrtId": int(chrt_val) if chrt_val is not None else None,
            "skus": skus_list,
            "partA": (
                o.get("partA")
                or o.get("partNumber")
                or o.get("part")
                or ""
            ),
        }
        if nm_int:
            nmids_needed.add(nm_int)

    cards_by_nm = content_fetch_cards_for_nmids(content_token, nmids_needed)

    enriched: Dict[int, dict] = {}
    for oid, meta in order_meta.items():
        nm_int = meta.get("nmId")
        skus_list = meta.get("skus") or []

        card_info = cards_by_nm.get(nm_int or -1, {}) if nm_int else {}

        title = card_info.get("title") or ""
        vendor_code = card_info.get("vendorCode") or ""
        brand_val = card_info.get("brand") or ""
        color_val = _extract_color_from_card(card_info)
        size_val, matched_barcode = _match_size_and_barcode(card_info, skus_list)

        photo_bytes = _download_photo_bytes(nm_int, card_info)

        enriched[oid] = {
            "orderId": oid,
            "nmId": nm_int,
            "skus": skus_list,
            "title": title,
            "brand": brand_val,
            "vendorCode": vendor_code,
            "color": color_val,
            "size": size_val or "ONE SIZE",
            "barcode_from_card": matched_barcode or "",
            "photo_bytes": photo_bytes,
            "partA": meta.get("partA") or "",
        }

    return enriched

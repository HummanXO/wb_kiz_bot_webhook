import io
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pdfplumber
import pandas as pd
from PIL import Image
from reportlab.lib.units import mm

from ..services.kiz_assigner import normalize_kiz, is_valid_kiz

try:
    from pylibdmtx.pylibdmtx import decode as dmtx_decode  # type: ignore
except Exception:  # pragma: no cover - optional dependency
    dmtx_decode = None


def norm_name(s: str) -> str:
    return " ".join(str(s).strip().lower().split())


def read_name2type_csv(path: Path) -> pd.DataFrame:
    with path.open("r", encoding="utf-8-sig", errors="ignore") as fh:
        sample = fh.read(4096)
    sep = ";"
    if ";" not in sample or sample.count(",") > sample.count(";"):
        sep = ","
    return pd.read_csv(path, sep=sep)


def _counts_by_namekey(df: pd.DataFrame) -> Dict[str, int]:
    return df["_name_key"].value_counts().to_dict()


def sort_assignments_by_qty_then_name(assignments: List[dict], df: pd.DataFrame) -> List[dict]:
    counts = _counts_by_namekey(df)

    def _key(a: dict):
        name_key = norm_name(a.get("itemName", ""))
        qty = counts.get(name_key, 1)
        return (-qty, name_key)

    return sorted(assignments, key=_key)


def detect_kiz_col(df: pd.DataFrame) -> str:
    for c in ["КИЗ", "kiz", "KIZ", "Sgtin", "sgtin", "SGTIN", "Код_маркировки", "Код маркировки"]:
        if c in df.columns:
            return c
    return "КИЗ"


def mm_to_pts(s: str) -> Tuple[float, float]:
    w, h = map(int, s.lower().split("x"))
    return (w * mm, h * mm)


def _extract_codes_from_text(text: str) -> List[str]:
    cleaned = re.sub(r"\s+", "", text or "").lower()
    codes = []
    for m in re.finditer(r"(01\d{14}21[0-9a-z]+)", cleaned):
        code = normalize_kiz(m.group(1))
        if is_valid_kiz(code):
            codes.append(code)
    return codes


def _decode_datamatrix_image(img: Image.Image) -> List[str]:
    if dmtx_decode is None:
        return []
    try:
        res = dmtx_decode(img.convert("RGB"), timeout=3000, max_count=32)
    except Exception:
        return []
    codes: List[str] = []
    for item in res or []:
        try:
            raw = (item.data or b"").decode("utf-8", errors="ignore")
        except Exception:
            continue
        code = normalize_kiz(raw)
        if is_valid_kiz(code):
            codes.append(code)
    return codes


def _decode_datamatrix_from_page(page: pdfplumber.page.Page, remaining: Optional[int]) -> List[str]:
    if dmtx_decode is None:
        return []

    collected: List[str] = []

    def _add_codes(new_codes: List[str]):
        nonlocal collected, remaining
        for code in new_codes:
            if code not in collected:
                collected.append(code)
            if remaining is not None and len(collected) >= remaining:
                break
        return collected

    # Try embedded images first (often faster than rasterising entire page)
    for img_meta in page.images:
        try:
            obj = page.pdf.extract_image(img_meta["object_id"])
        except KeyError:
            name = img_meta.get("name")
            if not name:
                continue
            try:
                obj = page.pdf.extract_image(name)
            except Exception:
                continue
        image_data = obj.get("image")
        if not image_data:
            continue
        try:
            pil_img = Image.open(io.BytesIO(image_data))
        except Exception:
            continue
        codes = _decode_datamatrix_image(pil_img)
        _add_codes(codes)
        if remaining is not None and len(collected) >= remaining:
            return collected[:remaining]

    # Fallback: rasterise whole page and decode
    try:
        page_img = page.to_image(resolution=350).original
    except Exception:
        page_img = None

    if page_img is not None:
        codes = _decode_datamatrix_image(page_img)
        _add_codes(codes)

    return collected[:remaining] if remaining is not None else collected


def parse_kiz_pdf(path: Path, limit: Optional[int] = None) -> List[str]:
    found: List[str] = []
    with pdfplumber.open(str(path)) as pdf:
        for page in pdf.pages:
            remaining = None if limit is None else max(limit - len(found), 0)
            if remaining == 0:
                break

            text_codes = _extract_codes_from_text(page.extract_text() or "")
            for code in text_codes:
                if code not in found:
                    found.append(code)
                    if limit is not None and len(found) >= limit:
                        break

            if limit is not None and len(found) >= limit:
                break

            remaining = None if limit is None else max(limit - len(found), 0)
            if remaining == 0:
                break

            decoded = _decode_datamatrix_from_page(page, remaining if remaining != 0 else None)
            for code in decoded:
                if code not in found:
                    found.append(code)
                    if limit is not None and len(found) >= limit:
                        break

            if limit is not None and len(found) >= limit:
                break

    if not found and dmtx_decode is None:
        raise RuntimeError(
            "Не удалось распознать КИЗ из PDF. Установи зависимость 'pylibdmtx' (pip install pylibdmtx)."
        )
    return found

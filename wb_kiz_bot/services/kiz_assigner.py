import re
from typing import Iterable, List, Set, Tuple


GS = "\x1d"
_GS_PLACEHOLDER_RE = re.compile(r"_x0*01d_", re.IGNORECASE)
_SUPPORTED_AI = {"01", "21"} | {f"{i:02d}" for i in range(91, 100)}


def normalize_kiz(s: str) -> str:
    """
    Return a whitespace-free string with GS placeholders normalised.
    Keeps GS characters so downstream parsing can detect original separators.
    """
    data = re.sub(r"\s+", "", str(s or ""))
    if not data:
        return ""
    # Excel / copy buffers sometimes encode GS as `_x001D_`
    data = _GS_PLACEHOLDER_RE.sub(GS, data)
    return data


def strip_gs_separators(s: str) -> str:
    """Produce a canonical KIZ string without GS separators."""
    segments = _split_gs1_segments(s)
    return "".join(ai + value for ai, value in segments)


def _advance_to_next_ai(data: str, pos: int) -> int:
    """
    Find the index of the next AI or GS starting from `pos`.
    Returns the index where the AI begins (or len(data) if none found).
    """
    length = len(data)
    j = pos
    while j < length:
        ch = data[j]
        if ch == GS:
            break
        nxt = data[j:j + 2]
        if len(nxt) == 2 and nxt.isdigit() and nxt in _SUPPORTED_AI:
            break
        j += 1
    return j


def _split_gs1_segments(kiz: str) -> List[Tuple[str, str]]:
    data = normalize_kiz(kiz)
    if GS not in data:
        if not data.startswith("01"):
            raise ValueError("KIZ must start with AI 01")
        if len(data) < 16:
            raise ValueError("AI 01 expects 14 numeric digits")
        gtin = data[2:16]
        if not gtin.isdigit():
            raise ValueError("AI 01 expects 14 numeric digits")
        rest = data[16:]
        if not rest.startswith("21"):
            raise ValueError("KIZ must contain AI 21")
        rest = rest[2:]
        segments = [("01", gtin)]

        crypto_key = ""
        crypto_tail = ""
        if len(rest) >= 52:
            serial_len = len(rest) - 52
            serial = rest[:serial_len]
            ai_91 = rest[serial_len:serial_len + 2]
            crypto_key = rest[serial_len + 2:serial_len + 6]
            ai_92 = rest[serial_len + 6:serial_len + 8]
            crypto_tail = rest[serial_len + 8:]
            if ai_91 != "91" or ai_92 != "92":
                raise ValueError("unsupported GS1 layout without separators")
        else:
            serial = rest

        if not serial:
            raise ValueError("AI 21 value is empty")
        if len(serial) > 20:
            raise ValueError("AI 21 value is too long")
        segments.append(("21", serial))

        if crypto_key or crypto_tail:
            if len(crypto_key) != 4 or len(crypto_tail) != 44:
                raise ValueError("AI 91/92 value is empty")
            segments.append(("91", crypto_key))
            segments.append(("92", crypto_tail))

        return segments
    segments: List[Tuple[str, str]] = []
    i = 0
    length = len(data)

    while i < length:
        if data[i] == GS:
            i += 1
            continue

        if i + 2 > length or not data[i:i + 2].isdigit():
            raise ValueError("invalid GS1 AI prefix")

        ai = data[i:i + 2]
        if ai not in _SUPPORTED_AI:
            raise ValueError("unsupported GS1 AI")
        i += 2

        if ai == "01":
            value = data[i:i + 14]
            if len(value) != 14 or not value.isdigit():
                raise ValueError("AI 01 expects 14 numeric digits")
            i += 14
        else:
            start = i
            next_idx = _advance_to_next_ai(data, start)
            value = data[start:next_idx]
            i = next_idx
            if i < length and data[i] == GS:
                i += 1

            if not value:
                raise ValueError(f"AI {ai} value is empty")

        segments.append((ai, value))

    return segments


def is_valid_kiz(s: str) -> bool:
    if not isinstance(s, str):
        return False
    try:
        segs = _split_gs1_segments(s)
    except ValueError:
        return False
    ais = {ai for ai, _ in segs}
    return "01" in ais and "21" in ais


def has_crypto_tail(kiz: str) -> bool:
    try:
        segs = _split_gs1_segments(kiz)
    except ValueError:
        return False
    return any(ai.startswith("9") and 91 <= int(ai) <= 99 for ai, _ in segs)


def human_readable_kiz(kiz: str) -> str:
    try:
        segments = _split_gs1_segments(kiz)
    except ValueError:
        return strip_gs_separators(kiz)
    gtin = next((value for ai, value in segments if ai == "01"), "")
    serial = next((value for ai, value in segments if ai == "21"), "")
    if gtin or serial:
        return f"01{gtin}21{serial}"
    return strip_gs_separators(kiz)


def sanitize_kiz_list(lines: Iterable[str]) -> List[str]:
    out: List[str] = []
    for s in lines:
        candidate = normalize_kiz(s)
        if is_valid_kiz(candidate):
            out.append(strip_gs_separators(candidate))
    return out


def assign_kiz_for_type(
    used_set: Set[str],
    t: str,
    prefill: List[str],
    new_codes: List[str],
    need: int,
) -> Tuple[List[str], List[str], Set[str]]:
    prefill_clean, uniq_new, dropped = prepare_kiz_pool(prefill, new_codes, used_set)
    combined = prefill_clean + uniq_new
    total = combined[:need]
    dropped.extend(combined[need:])

    if len(total) < need:
        raise ValueError(
            f"не хватает {need - len(total)} КИЗ (нужно {need}, уникальных {len(total)})"
        )
    if any(s in used_set for s in total):
        raise ValueError("обнаружены повторы КИЗ относительно ранее использованных")

    used_set.update(total)
    return total, dropped, used_set


def prepare_kiz_pool(
    prefill: Iterable[str],
    new_codes: Iterable[str],
    used_set: Set[str],
) -> Tuple[List[str], List[str], List[str]]:
    prefill_clean: List[str] = []
    seen = set()
    for code in sanitize_kiz_list(prefill):
        if code in used_set or code in seen:
            continue
        prefill_clean.append(code)
        seen.add(code)

    uniq_new: List[str] = []
    dropped: List[str] = []
    for code in sanitize_kiz_list(new_codes):
        if code in used_set or code in seen:
            dropped.append(code)
            continue
        uniq_new.append(code)
        seen.add(code)

    return prefill_clean, uniq_new, dropped

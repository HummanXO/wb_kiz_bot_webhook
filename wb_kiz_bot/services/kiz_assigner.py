import re
from typing import Iterable, List, Set, Tuple

from biip import ParseError as BiipParseError
from biip import parse as biip_parse


GS = "\x1d"
_GS_PLACEHOLDER_RE = re.compile(r"_x0*01d_", re.IGNORECASE)
_VISIBLE_GS = {"␝", "␟"}
_ESCAPED_GS = {"\\x1d", "\\u001d", "&#29;", "<GS>", "[GS]"}
_SUPPORTED_AI = {"01", "21"} | {f"{i:02d}" for i in range(91, 100)}


def normalize_kiz(s: str) -> str:
    """
    Return a whitespace-free string with GS placeholders normalised.
    Keeps GS characters so downstream parsing can detect original separators.
    """
    raw = str(s or "")
    if not raw:
        return ""
    data = raw.replace("\ufeff", "")
    for token in _VISIBLE_GS:
        data = data.replace(token, GS)
    for token in _ESCAPED_GS:
        data = data.replace(token, GS)
    data = _GS_PLACEHOLDER_RE.sub(GS, data)
    data = data.replace("\r\n", "\n").replace("\r", "")
    placeholder = "__GS__"
    data = data.replace(GS, placeholder)
    data = re.sub(r"\s+", "", data)
    data = data.replace(placeholder, GS)
    return data


def strip_gs_separators(s: str) -> str:
    """Produce a canonical KIZ string without GS separators."""
    segments = _split_gs1_segments(s)
    return "".join(ai + value for ai, value in segments)


def _split_gs1_segments(kiz: str) -> List[Tuple[str, str]]:
    data = normalize_kiz(kiz)
    if not data:
        raise ValueError("empty KIZ value")

    try:
        result = biip_parse(data, separator_chars=(GS,))
    except BiipParseError as exc:
        raise ValueError(str(exc)) from exc

    msg = result.gs1_message
    if msg is None:
        raise ValueError("not a GS1 message")

    segments: List[Tuple[str, str]] = []
    for elem in msg.element_strings:
        ai = elem.ai.ai
        value = elem.value or ""
        if ai not in _SUPPORTED_AI:
            raise ValueError("unsupported GS1 AI")
        if ai == "01":
            if len(value) != 14 or not value.isdigit():
                raise ValueError("AI 01 expects 14 numeric digits")
        elif ai == "21":
            if not value:
                raise ValueError("AI 21 value is empty")
            if len(value) > 20:
                raise ValueError("AI 21 value is too long")
        else:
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

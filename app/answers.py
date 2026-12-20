"""Turn what people type on WhatsApp into clean values. Plain rules, no model, so it is predictable."""

import re
from datetime import date, timedelta

EMIRATES = {
    "AUH": ("Abu Dhabi", ["abu dhabi", "abudhabi", "auh", "al ain", "mussafah", "musaffah", "أبوظبي", "أبو ظبي", "ابوظبي", "ابو ظبي", "العين"]),
    "DXB": ("Dubai", ["dubai", "dxb", "jebel ali", "دبي"]),
    "SHJ": ("Sharjah", ["sharjah", "shj", "الشارقة", "الشارقه"]),
    "AJM": ("Ajman", ["ajman", "ajm", "عجمان"]),
    "UAQ": ("Umm Al Quwain", ["umm al quwain", "umm al-quwain", "uaq", "أم القيوين", "ام القيوين"]),
    "RAK": ("Ras Al Khaimah", ["ras al khaimah", "ras al-khaimah", "rak", "رأس الخيمة", "راس الخيمة"]),
    "FUJ": ("Fujairah", ["fujairah", "fuj", "الفجيرة", "الفجيره"]),
}
CITIES = {"al ain": "Al Ain", "العين": "Al Ain"}

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def western(text: str) -> str:
    """Arabic and Urdu digits to 0-9."""
    return text.translate(_DIGITS)


def clean_trn(text: str | None) -> str | None:
    digits = re.sub(r"\D", "", western(text or ""))
    return digits or None


def is_trn(value: str | None) -> bool:
    """The e-invoicing rules want 15 digits, starting with 1 and ending with 03."""
    return bool(value and re.fullmatch(r"1\d{12}03", value))


def find_emirate(text: str | None) -> str | None:
    low = (text or "").lower()
    hits = []
    for code, (_, names) in EMIRATES.items():
        for name in names:
            match = re.search(rf"(?<!\w){re.escape(name)}(?!\w)", low)
            if match:
                hits.append((match.start(), code))
    # "Abu Dhabi Road, Dubai" is in Dubai, so the last one mentioned wins.
    return max(hits)[1] if hits else None


def find_city(text: str | None) -> str | None:
    low = (text or "").lower()
    for word, city in CITIES.items():
        if word in low:
            return city
    code = find_emirate(text)
    return EMIRATES[code][0] if code else None


def _make_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year + 2000 if year < 100 else year, month, day)
    except ValueError:
        return None


def parse_date(text: str | None, after: date | None = None) -> date | None:
    """Day comes first, like everywhere in the UAE. If the year is missing we take the next one after `after`."""
    low = western(text or "").lower().strip()
    if m := re.search(r"\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b", low):
        return _make_date(int(m[1]), int(m[2]), int(m[3]))
    if m := re.search(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})\b", low):
        return _make_date(int(m[3]), int(m[2]), int(m[1]))

    names = "|".join(MONTHS)
    day = month = year = None
    if m := re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?[\s\-/.]*(?:of\s+)?({names})[a-z]*[\s\-/.,]*(\d{{4}}|\d{{2}})?\b", low):
        day, month, year = int(m[1]), MONTHS[m[2]], m[3]
    elif m := re.search(rf"\b({names})[a-z]*[\s\-/.]*(\d{{1,2}})(?:st|nd|rd|th)?(?:[\s,]+(\d{{4}}))?\b", low):
        day, month, year = int(m[2]), MONTHS[m[1]], m[3]
    elif m := re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})", low):
        day, month = int(m[1]), int(m[2])
    if not day:
        return None
    if year:
        return _make_date(int(year), month, day)
    if not after:
        return None
    found = _make_date(after.year, month, day)
    if found and found < after:
        found = _make_date(after.year + 1, month, day)
    return found


def parse_due_date(text: str, issued: date | None) -> date | None:
    low = western(text).lower()
    if issued:
        if m := re.search(r"\b(?:net\s*)?(\d{1,3})\s*(?:days?|يوم|أيام|ايام)", low) or re.search(r"\bnet\s*(\d{1,3})\b", low):
            return issued + timedelta(days=int(m[1]))
        if re.search(r"on receipt|immediate|already paid|\bpaid\b|\bcash\b|same day|\bcod\b|فور|مدفوع|نقد", low):
            return issued
    found = parse_date(low, issued)
    if found and issued and found < issued:
        return None
    return found


def says_not_registered(text: str) -> bool:
    low = text.lower().replace("’", "'")
    return bool(re.search(
        r"not\s+(?:vat\s+|tax\s+)?regist|no\s+trn|no\s+vat|unregistered|(?:don'?t|doesn'?t|does not|do not)\s+have|"
        r"without trn|غير مسجل|ليس مسجل|لا يوجد|ما عند", low))


def says_private_person(text: str) -> bool:
    return bool(re.search(r"\bprivate\b|\bindividual\b|\bperson\b|\bconsumer\b|\bb2c\b|شخص|فرد", text.lower()))


def says_skip(text: str) -> bool:
    low = text.lower().replace("’", "'").strip(" .!؟?")
    return low in {"skip", "next", "idk", "no idea", "not sure", "later", "تخطي", "لا أعرف", "لا اعرف", "لا ادري"} or bool(
        re.search(r"don'?t know|do not know|not sure", low))

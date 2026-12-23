"""aura_dates.py - small, strict date reader for things people say ("exam on 5th jan", "submission next friday", "due in 3 days").

parse_date(text, today=None) -> (date, (start, end)) or None.   Day-first (Indian) order for numeric dates.
It refuses to guess: anything ambiguous returns None, so a wrong deadline is never stored.
"""
import datetime as dt
import re

_MONTHS = {"january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7, "august": 8, "september": 9,
           "october": 10, "november": 11, "december": 12, "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8,
           "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12}
_WD = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
       "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3, "fri": 4}
_MON = "|".join(sorted(_MONTHS, key=len, reverse=True))
_WDR = "|".join(sorted(_WD, key=len, reverse=True))
_ORD = r"(?:st|nd|rd|th)?"

_P_DMY_NAME = re.compile(r"\b(\d{1,2})%s\s*(?:of\s+)?(%s)\b(?:[ ,]+(\d{4}))?" % (_ORD, _MON), re.I)
_P_NAME_DMY = re.compile(r"\b(%s)\.?\s+(\d{1,2})%s\b(?!\s*(?:am|pm|:))(?:[ ,]+(\d{4}))?" % (_MON, _ORD), re.I)
_P_ISO = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
_P_NUM = re.compile(r"(?<![\d/.-])(\d{1,2})(?:/(\d{1,2})(?:/(\d{2,4}))?|[-.](\d{1,2})[-.](\d{4}))(?![\d/])")
_P_REL = re.compile(r"\b(day after tomorrow|tomorrow|tonight|today)\b", re.I)
_P_IN = re.compile(r"\bin\s+(\d{1,3}|a|one|two|three|four|five|six|seven|eight|nine|ten)\s+(day|days|week|weeks)\b", re.I)
_P_WD = re.compile(r"\b(?:(next|this|coming)\s+)?(%s)\b" % _WDR, re.I)
_NUMW = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}


def _mk(y, m, d):
    try:
        return dt.date(y, m, d)
    except ValueError:
        return None


def _year_for(m, d, today, year, lookback=0):
    if year:
        y = int(year)
        return y + 2000 if y < 100 else y
    cand = _mk(today.year, m, d)
    if cand is None:
        return today.year
    return today.year if cand >= today - dt.timedelta(days=lookback) else today.year + 1


def parse_date(text, today=None, lookback=0):
    """lookback: a month/day without a year that passed less than this many days ago stays in the PAST (so 'I had an exam on 1 dec' is not next year)."""
    t = text or ""
    today = today or dt.date.today()
    m = _P_ISO.search(t)
    if m:
        d = _mk(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return (d, m.span()) if d else None
    m = _P_DMY_NAME.search(t)
    if m:
        mo, day = _MONTHS[m.group(2).lower()], int(m.group(1))
        d = _mk(_year_for(mo, day, today, m.group(3), lookback), mo, day)
        return (d, m.span()) if d else None
    m = _P_NAME_DMY.search(t)
    if m:
        mo, day = _MONTHS[m.group(1).lower()], int(m.group(2))
        d = _mk(_year_for(mo, day, today, m.group(3), lookback), mo, day)
        return (d, m.span()) if d else None
    m = _P_NUM.search(t)
    if m:
        day, mo = int(m.group(1)), int(m.group(2) or m.group(4))
        if 1 <= mo <= 12 and 1 <= day <= 31:
            d = _mk(_year_for(mo, day, today, m.group(3) or m.group(5), lookback), mo, day)
            return (d, m.span()) if d else None
    m = _P_REL.search(t)
    if m:
        w = m.group(1).lower()
        add = {"today": 0, "tonight": 0, "tomorrow": 1, "day after tomorrow": 2}[w]
        return today + dt.timedelta(days=add), m.span()
    m = _P_IN.search(t)
    if m:
        n = int(m.group(1)) if m.group(1).isdigit() else _NUMW[m.group(1).lower()]
        n *= 7 if m.group(2).lower().startswith("week") else 1
        return today + dt.timedelta(days=n), m.span()
    m = _P_WD.search(t)
    if m:
        wd = _WD[m.group(2).lower()]
        ahead = (wd - today.weekday()) % 7
        if ahead == 0:
            ahead = 7                                   # "on monday" said on a monday means next week
        return today + dt.timedelta(days=ahead), m.span()
    return None


def nice(d, today=None):
    today = today or dt.date.today()
    n = (d - today).days
    if n == 0:
        return "today"
    if n == 1:
        return "tomorrow"
    if 1 < n < 7:
        return d.strftime("%A")
    return d.strftime("%a %d %b").replace(" 0", " ")

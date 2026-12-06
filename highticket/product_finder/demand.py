"""Read keyword exports and turn monthly searches into demand, trend and seasonality.

Works with:
  * Google Keyword Planner "Download keyword ideas" CSV (UTF-16, tab-separated,
    two title lines, 'Avg. monthly searches' and 'Searches: Mon YYYY' columns).
    Without active ad spend Google shows ranges ('10K – 100K'); those are kept as
    a range and judged conservatively.
  * Semrush keyword exports ('Keyword', 'Volume', 'Trend' as 12 relative values).
  * Any CSV with a keyword column and a volume column, plus optional month columns.
Columns are matched by name, so column order does not matter.
"""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path

KEYWORD_COLS = ("keyword", "keywords", "search term", "query")
VOLUME_COLS = ("avg. monthly searches", "avg monthly searches", "volume", "search volume",
               "monthly_volume", "monthly volume", "monthly searches")
CPC_COLS = ("top of page bid (high range)", "cpc (usd)", "cpc", "cpc_high")
COMPETITION_COLS = ("competition", "competitive density", "keyword difficulty")
MONTH_COL = re.compile(r"^searches:\s*([a-z]{3})\w*\s+(\d{4})$", re.I)
MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}


def _decode(raw: bytes) -> str:
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def number(text) -> float | None:
    """'12,100' -> 12100, '1.2K' -> 1200, '10K – 100K' -> None (use number_range)."""
    if text is None:
        return None
    t = str(text).strip().replace(",", "").replace("$", "")
    if not t or t in ("-", "--", "n/a"):
        return None
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([kKmM]?)", t)
    if not m:
        return None
    mult = {"k": 1e3, "m": 1e6}.get(m.group(2).lower(), 1)
    return float(m.group(1)) * mult


def number_range(text) -> tuple[float | None, float | None]:
    """'10K – 100K' -> (10000, 100000); '12,100' -> (12100, 12100)."""
    single = number(text)
    if single is not None:
        return single, single
    parts = re.split(r"\s*[–—-]\s*", str(text or "").strip())
    if len(parts) == 2:
        lo, hi = number(parts[0]), number(parts[1])
        if lo is not None and hi is not None:
            return lo, hi
    return None, None


def read_rows(path: Path) -> list[dict]:
    """Rows of a keyword export, from the first line that looks like the header."""
    text = _decode(Path(path).read_bytes())
    lines = text.splitlines()
    def is_header(line: str) -> bool:
        low = line.lower()
        return (re.match(r'^\W*(keyword|search term|query)\b', low) is not None
                and ("\t" in line or "," in line) and any(v in low for v in VOLUME_COLS))

    start = next((i for i, l in enumerate(lines) if is_header(l)), 0)
    body = "\n".join(lines[start:])
    delimiter = "\t" if body.split("\n", 1)[0].count("\t") > body.split("\n", 1)[0].count(",") else ","
    return list(csv.DictReader(io.StringIO(body), delimiter=delimiter))


def _col(row_keys, names) -> str | None:
    lower = {k.strip().lower(): k for k in row_keys if k}
    return next((lower[n] for n in names if n in lower), None)


def parse_export(path: Path) -> list[dict]:
    """-> [{keyword, monthly_volume, volume_low, volume_high, series, months, cpc_high,
    competition}]. series is oldest month first; months are 'YYYY-MM'."""
    rows = read_rows(path)
    if not rows:
        return []
    keys = list(rows[0].keys())
    k_col, v_col = _col(keys, KEYWORD_COLS), _col(keys, VOLUME_COLS)
    if not k_col or not v_col:
        raise ValueError(f"{path}: needs a keyword column and a volume column; found {keys}")
    cpc_col, comp_col = _col(keys, CPC_COLS), _col(keys, COMPETITION_COLS)
    trend_col = _col(keys, ("trend",))
    month_cols = []
    for k in keys:
        m = MONTH_COL.match((k or "").strip())
        if m and m.group(1).lower()[:3] in MONTHS:
            month_cols.append((f"{m.group(2)}-{MONTHS[m.group(1).lower()[:3]]:02d}", k))
    month_cols.sort()

    out = []
    for r in rows:
        kw = (r.get(k_col) or "").strip()
        if not kw:
            continue
        lo, hi = number_range(r.get(v_col))
        series = [number(r.get(k)) for _, k in month_cols]
        months = [m for m, _ in month_cols]
        if not month_cols and trend_col and r.get(trend_col):
            # Semrush: 12 relative values (0-1) for the last 12 months, oldest first.
            rel = [number(x) for x in str(r[trend_col]).split(",")]
            if lo is not None and lo == hi and rel and all(x is not None for x in rel):
                peak = max(rel) or 1
                avg = sum(rel) / len(rel) or 1
                series = [lo * x / avg for x in rel] if peak else []
                months = []
        if series and any(x is None for x in series):
            series = []
        out.append({
            "keyword": kw,
            "monthly_volume": lo if lo == hi else None,
            "volume_low": lo, "volume_high": hi,
            "series": series, "months": months,
            "cpc_high": number(r.get(cpc_col)) if cpc_col else None,
            "competition": (r.get(comp_col) or "").strip() if comp_col else None,
        })
    return out


def trend_pct(series: list[float]) -> float | None:
    """% change: last 3 months vs the same 3 months a year earlier when 15+ months
    exist, else second half vs first half. None when it cannot be measured."""
    s = [x for x in series if x is not None]
    if len(s) >= 15:
        recent, year_ago = sum(s[-3:]), sum(s[-15:-12])
    elif len(s) >= 6:
        half = len(s) // 2
        recent, year_ago = sum(s[-half:]) / half, sum(s[:half]) / half
    else:
        return None
    if not year_ago:
        return None
    return round((recent - year_ago) / year_ago * 100, 1)


def seasonality(series: list[float], months: list[str], ratio: float) -> tuple[bool | None, list[str]]:
    """(seasonal?, peak months). Seasonal = the peak month is more than `ratio` x the
    trough month over the last 12 months."""
    s, m = series[-12:], months[-12:]
    if len(s) < 12 or min(s) <= 0:
        return (None, []) if len(s) < 12 else (True, [])
    peak = max(s)
    names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    peaks = [names[int(mm[5:]) - 1] for mm, v in zip(m, s) if v >= 0.85 * peak] if m else []
    return peak / min(s) > ratio, peaks

"""Upcoming-hotels list (data/queue.csv) so you can add your own a.r10.to short links.

Each line:  hotelNo,hotel_name,source,hotel_page,short_link
Paste your short link after the last comma. Lines without one still get posted,
using the normal long affiliate link.

Hand-picked hotels: a line with only a short link (and source "you") is fine. The bot
follows the link to find the hotel and fills in the rest. Hand-picked hotels go first
and skip the review-score rule.

    python -m bot.upcoming       # top the list up to `queue_size` hotels
"""
from __future__ import annotations

import csv
import io
import re
import sys
from pathlib import Path
from urllib.parse import unquote

import requests
import yaml

ROOT = Path(__file__).resolve().parent.parent
QUEUE = ROOT / "data" / "queue.csv"
FIELDS = ["hotelNo", "hotel_name", "hotel_page", "short_link", "source"]
SHORT_LINK = re.compile(r"^https?://\S+$")


def hotel_page(hotel_no: int | str) -> str:
    """Plain Rakuten Travel page — what you paste into Rakuten's link tool."""
    return f"https://travel.rakuten.co.jp/HOTEL/{hotel_no}/{hotel_no}.html"


def load(path: Path | None = None) -> list[dict]:
    path = path or QUEUE
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8-sig")
    header = text.split("\n", 1)[0]
    # Accept commas or tabs (copying from a spreadsheet/preview turns commas into tabs).
    delim = "\t" if header.count("\t") > header.count(",") else ","
    rows = []
    for row in csv.DictReader(io.StringIO(text), delimiter=delim):
        r = {k: (row.get(k) or "").strip() for k in FIELDS}
        if not r["hotelNo"].isdigit():
            if not short_link(r):
                continue
            r["hotelNo"] = ""  # hand-picked: hotel not looked up yet
        rows.append(r)
    return rows


def save(rows: list[dict], path: Path | None = None) -> None:
    path = path or QUEUE
    buf = io.StringIO()
    # short_link is the LAST column, so you just paste after the final comma.
    cols = ["hotelNo", "hotel_name", "source", "hotel_page", "short_link"]
    w = csv.DictWriter(buf, fieldnames=cols, lineterminator="\n", extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow({**r, "hotel_name": r["hotel_name"].replace(",", "、")})
    path.parent.mkdir(exist_ok=True)
    path.write_text(buf.getvalue(), encoding="utf-8")


HANDPICKED = "you"
_HOTEL = [re.compile(r"travel\.rakuten\.co\.jp/HOTEL/(\d+)", re.I),
          re.compile(r"[?&](?:f_no|f_hotel_no|hotel_no|hotelNo)=(\d+)", re.I)]


def hotel_no_from_link(url: str, http=None) -> int | None:
    """Follow a short link (a.r10.to/...) and find the Rakuten Travel hotel number."""
    http = http or requests
    try:
        r = http.get(url, allow_redirects=True, timeout=20,
                     headers={"User-Agent": "Mozilla/5.0 (rakuten-threads-bot)"})
    except Exception as e:
        print(f"  couldn't open {url}: {e}")
        return None
    seen = [getattr(x, "url", "") for x in getattr(r, "history", [])] + [getattr(r, "url", "")]
    text = " ".join(seen) + " " + (getattr(r, "text", "") or "")[:50000]
    for t in (text, unquote(text), unquote(unquote(text))):
        for pat in _HOTEL:
            m = pat.search(t)
            if m:
                return int(m.group(1))
    return None


def resolve(rows: list[dict], client, http=None) -> list[dict]:
    """Fill in hotel number, name and page for hand-picked lines that only have a link."""
    for r in [r for r in rows if not r["hotelNo"]]:
        no = hotel_no_from_link(r["short_link"], http)
        found = client.details([no]) if no else []
        if not found:
            r["hotel_name"] = "(リンク先の宿が見つかりません — check this link)"
            print(f"  couldn't find a hotel for {r['short_link']}")
            continue
        r.update(hotelNo=str(no), hotel_name=found[0].get("hotelName", ""), hotel_page=hotel_page(no),
                 source=r.get("source") or HANDPICKED)
        print(f"  {r['short_link']} -> {r['hotel_name']} ({no})")
    # lines with a hotel number but no name yet (e.g. added from a normal hotel link)
    for r in [r for r in rows if r["hotelNo"] and not r["hotel_name"]]:
        found = client.details([int(r["hotelNo"])])
        if found:
            r["hotel_name"] = found[0].get("hotelName", "")
            r["hotel_page"] = r["hotel_page"] or hotel_page(r["hotelNo"])
    # if you hand-picked a hotel the bot had already queued, keep only your line
    mine = {r["hotelNo"] for r in rows if r.get("source") == HANDPICKED and r["hotelNo"]}
    return [r for r in rows if r.get("source") == HANDPICKED or r["hotelNo"] not in mine]


def short_link(row: dict) -> str | None:
    link = row.get("short_link", "").strip()
    return link if SHORT_LINK.match(link) else None


def next_up(rows: list[dict]) -> list[dict]:
    """Posting order: hotels you've added a short link to first, then the rest."""
    return [r for r in rows if short_link(r)] + [r for r in rows if not short_link(r)]


def remove(rows: list[dict], hotel_no: int | str) -> list[dict]:
    return [r for r in rows if r["hotelNo"] != str(hotel_no)]


def fill(client, cfg: dict, exclude: set[int], rows: list[dict]) -> list[dict]:
    from .rakuten import pick_hotel

    target = int(cfg.get("queue_size", 35))
    taken = exclude | {int(r["hotelNo"]) for r in rows}
    misses = 0
    while len(rows) < target and misses < 5:
        h = pick_hotel(client, cfg, taken)
        if not h:
            misses += 1
            continue
        no = int(h["hotelNo"])
        taken.add(no)
        rows.append({"hotelNo": str(no), "hotel_name": h["hotelName"], "source": h.get("_source", ""),
                     "hotel_page": hotel_page(no), "short_link": ""})
        print(f"  queued {h['hotelName']} ({no})")
    return rows


def main() -> int:
    from .main import load_history, recently_posted
    from .rakuten import RakutenClient

    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    client = RakutenClient()
    rows = resolve(load(), client)
    before = len(rows)
    rows = fill(client, cfg, recently_posted(load_history(), cfg["repost_after_days"]), rows)
    save(rows)
    print(f"Queue: {before} -> {len(rows)} hotels "
          f"({sum(1 for r in rows if short_link(r))} with short links)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

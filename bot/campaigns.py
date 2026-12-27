"""One post a day about a running Rakuten Travel campaign (sale, coupon drop).

Campaigns live in data/campaigns.csv. Each row is written by hand (or by Claude):
  id          short name, e.g. supersale-2612
  ends        last moment it can be posted, JST, e.g. 2026-12-28 09:00
  days        optional: only post on these days of the month, e.g. 5,10,15,20,25,30
  hooks       the main post; several options separated by  ||  (rotated)
  details     the reply text above the link (\\n for a new line)
  short_link  your a.r10.to link for the campaign page — rows without one are skipped

The post is text only. The reply ends with the link, and Threads shows the
campaign banner as a link card under it (same layout as the big campaign accounts).
"""
from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta, timezone
from pathlib import Path

JST = timezone(timedelta(hours=9))
CAMPAIGNS = Path(__file__).resolve().parent.parent / "data" / "campaigns.csv"
FIELDS = ["id", "ends", "days", "hooks", "details", "short_link"]


def load(path: Path | None = None) -> list[dict]:
    path = path or CAMPAIGNS
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8-sig")
    rows = csv.DictReader(io.StringIO(text), delimiter="\t" if "\t" in text.splitlines()[0] else ",")
    return [{k: (r.get(k) or "").strip() for k in FIELDS} for r in rows if (r.get("id") or "").strip()]


def _ends(r: dict) -> datetime:
    return datetime.fromisoformat(r["ends"]).replace(tzinfo=JST)


def active(rows: list[dict], now: datetime) -> list[dict]:
    """Rows that can go out right now: have a short link, haven't ended, right day."""
    out = []
    for r in rows:
        if not r["short_link"] or not r["hooks"]:
            continue
        try:
            if now >= _ends(r):
                continue
        except ValueError:
            continue
        if r["days"] and str(now.day) not in {d.strip() for d in r["days"].split(",")}:
            continue
        out.append(r)
    return out


def due_today(history: list[dict], cfg: dict, now: datetime) -> bool:
    """True for the first post at/after campaigns.time, once every `every_days` days."""
    cc = cfg.get("campaigns") or {}
    if not cc.get("enabled"):
        return False
    hh, mm = (int(x) for x in str(cc.get("time", "20:00")).split(":"))
    if (now.hour, now.minute) < (hh, mm):
        return False
    every = int(cc.get("every_days", 1))  # e.g. 3 -> a campaign post every 3rd day
    last = max((datetime.fromisoformat(h["posted_at"]).astimezone(JST).date()
                for h in history if h.get("kind") == "campaign"), default=None)
    return last is None or (now.date() - last).days >= every


def pick(rows: list[dict], history: list[dict], cfg: dict, now: datetime) -> dict | None:
    """Soonest-ending campaign that wasn't posted in the last `repeat_after_days`."""
    gap = timedelta(days=float((cfg.get("campaigns") or {}).get("repeat_after_days", 2)))
    last = {}
    for h in history:
        if h.get("kind") == "campaign":
            last[h.get("campaign")] = datetime.fromisoformat(h["posted_at"])
    ok = [r for r in active(rows, now) if r["id"] not in last or now - last[r["id"]] >= gap - timedelta(hours=3)]
    return min(ok, key=_ends) if ok else None


def hook_for(row: dict, history: list[dict]) -> str:
    hooks = [x.strip().replace("\\n", "\n") for x in row["hooks"].split("||") if x.strip()]
    used = sum(1 for h in history if h.get("campaign") == row["id"])
    return hooks[used % len(hooks)]


def reply_for(row: dict) -> str:
    details = row["details"].replace("\\n", "\n").strip()
    return f"{details}\n\n👇 お得なプランはこちら\n楽天PR {row['short_link']}"

"""One run = find one hotel, write it up, post it to Threads, reply with details + PR link.

    python -m bot.main            # post for real
    DRY_RUN=1 python -m bot.main  # preview only (still uses Rakuten + Claude, never posts)
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from . import campaigns, images, reposts, upcoming
from .rakuten import RakutenClient, good_enough, pick_hotel
from .threads import ThreadsClient, ThreadsError
from .writer import compose_reply, shorten, write_post

ROOT = Path(__file__).resolve().parent.parent
HISTORY = ROOT / "data" / "posted.json"
JST = timezone(timedelta(hours=9))


def load_history() -> list[dict]:
    return json.loads(HISTORY.read_text()) if HISTORY.exists() else []


def recently_posted(history: list[dict], days: int) -> set[int]:
    cutoff = datetime.now(JST) - timedelta(days=days)
    return {int(h["hotelNo"]) for h in history
            if h.get("hotelNo") and datetime.fromisoformat(h["posted_at"]) >= cutoff}


def next_from_queue(client: RakutenClient, cfg: dict, queue: list[dict]) -> dict | None:
    """Take the next hotel from data/queue.csv (short-linked ones first). Drops dead entries.
    Hand-picked lines (only a short link) are looked up here if the weekly job hasn't yet."""
    dry = os.environ.get("DRY_RUN", "").lower() in ("1", "true", "yes")
    for row in upcoming.next_up(queue):
        if not row["hotelNo"]:
            no = upcoming.hotel_no_from_link(row["short_link"])
            if not no:
                print(f"  couldn't find the hotel for {row['short_link']}; leaving it in the list")
                continue
            row["hotelNo"] = str(no)
            if not dry:  # remember the hotel number so it's removed once posted
                rows = upcoming.load()
                for r in rows:
                    if r["short_link"] == row["short_link"] and not r["hotelNo"]:
                        r.update(hotelNo=str(no), hotel_page=upcoming.hotel_page(no))
                upcoming.save(rows)
        found = client.details([int(row["hotelNo"])])
        handpicked = row.get("source") == upcoming.HANDPICKED
        h = found[0] if found else None
        if h and (good_enough(h, cfg) if not handpicked
                  else bool(h.get("hotelImageUrl") and h.get("hotelInformationUrl"))):
            h["_source"] = row.get("source") or "queue"
            h["_link"] = upcoming.short_link(row)
            if h["_link"]:  # make sure the short link really goes to this hotel
                real = upcoming.hotel_no_from_link(h["_link"])
                if real and real != int(row["hotelNo"]):
                    print(f"  ⚠ {h['_link']} goes to hotel {real}, not {row['hotelNo']}; "
                          "using the long link for this post")
                    h["_link"] = ""
            return h
        print(f"  {row['hotel_name'] or row['short_link']} ({row['hotelNo']}) "
              f"{'not found on Rakuten' if not h else 'no longer qualifies'}; removing from list")
        if not dry:
            upcoming.save(upcoming.remove(upcoming.load(), row["hotelNo"]))
    return None


def try_repost(cfg: dict, history: list[dict], tier: int, dry: bool) -> bool:
    try:
        entry = reposts.repost(ThreadsClient(), cfg, history, tier, dry=dry)
    except ThreadsError as e:
        print(f"Re-post skipped: {e}")
        return False
    if not entry:
        return False
    head = (f"### {'[DRY RUN] ' if dry else ''}Re-post of a {tier:,}+ views post\n\n"
            f"**Post:** {entry['hook']}\n\n**Photos:** {len(entry.pop('photos'))}\n\n"
            f"**Reply:**\n```\n{entry.pop('reply_text')}\n```\n\nOriginal: {entry['repost_of']}\n")
    if dry:
        summary(head)
        return True
    entry["posted_at"] = datetime.now(JST).isoformat()
    entry["trigger"] = os.environ.get("TRIGGER", "manual")
    history.append(entry)
    HISTORY.write_text(json.dumps(history, ensure_ascii=False, indent=1))
    summary(head + f"\nPosted: {entry.get('permalink', '')}")
    return True


def try_campaign(cfg: dict, history: list[dict], dry: bool) -> bool:
    now = datetime.now(JST)
    row = campaigns.pick(campaigns.load(), history, cfg, now)
    if not row:
        return False
    hook, reply_text = campaigns.hook_for(row, history), campaigns.reply_for(row)
    head = (f"### {'[DRY RUN] ' if dry else ''}Campaign post: {row['id']}\n\n"
            f"**Post:**\n```\n{hook}\n```\n\n**Reply:**\n```\n{reply_text}\n```\n")
    if dry:
        summary(head)
        return True
    th = ThreadsClient()
    try:
        post_id = th.post_text(hook)
    except ThreadsError as e:
        print(f"Campaign post failed: {e}")
        return False
    try:
        reply_id = th.reply(post_id, reply_text)
    except ThreadsError as e:
        reply_id = None
        head += f"\n**⚠ The reply with the link failed ({e}) — add it by hand.**\n"
    history.append({"kind": "campaign", "campaign": row["id"], "hook": hook, "hook_kind": "campaign",
                    "post_id": post_id, "reply_id": reply_id, "permalink": th.permalink(post_id),
                    "posted_at": datetime.now(JST).isoformat(),
                    "trigger": os.environ.get("TRIGGER", "manual")})
    HISTORY.write_text(json.dumps(history, ensure_ascii=False, indent=1))
    summary(head + f"\nPosted: {history[-1]['permalink']}")
    return True


def summary(md: str) -> None:
    print(md)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(md + "\n")


def skip_reason(history: list[dict], cfg: dict, trigger: str, now: datetime) -> str | None:
    """Why a timed run should NOT post now (None = go ahead). Manual runs are never held back."""
    if trigger not in ("github", "external"):
        return None
    pc = cfg.get("posting") or {}
    start, end = pc.get("quiet_hours", [0, 7])
    if start <= now.hour < end:
        return f"quiet hours ({start}:00–{end}:00 JST); GitHub started this run late"
    if trigger == "github":
        recent = now - timedelta(hours=26)
        if any(h.get("trigger") == "external" and datetime.fromisoformat(h["posted_at"]) >= recent
               for h in history):
            return "the punctual outside timer is active, so GitHub's own timer stands down"
    today = [h for h in history
             if datetime.fromisoformat(h["posted_at"]).astimezone(JST).date() == now.date()]
    if len(today) >= int(pc.get("max_per_day", 5)):
        return f"already {len(today)} posts today"
    if history:
        gap = (now - datetime.fromisoformat(history[-1]["posted_at"])).total_seconds() / 60
        if gap < int(pc.get("min_gap_minutes", 60)):
            return f"last post was only {gap:.0f} minutes ago"
    return None


def run() -> int:
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    dry = os.environ.get("DRY_RUN", "").lower() in ("1", "true", "yes")
    history = load_history()
    trigger = os.environ.get("TRIGGER", "manual")
    why = skip_reason(history, cfg, trigger, datetime.now(JST))
    if why:
        summary(f"Skipped this run: {why}.")
        return 0

    # Some slots each day re-post a proven post (see `reposts` in config.yaml).
    tier = reposts.tier_for_today(history, cfg)
    if tier:
        if try_repost(cfg, history, tier, dry):
            return 0
        print("No re-post possible this time; making a normal post instead.")
    if campaigns.due_today(history, cfg, datetime.now(JST)):
        if try_campaign(cfg, history, dry):
            return 0
        print("No campaign with a short link to post today; making a normal post instead.")

    client = RakutenClient()
    queue = upcoming.load()
    hotel = next_from_queue(client, cfg, queue)
    if not hotel:  # list empty -> find one live, like before
        skip = recently_posted(history, cfg["repost_after_days"]) | {int(r["hotelNo"]) for r in queue}
        hotel = pick_hotel(client, cfg, skip)
    if not hotel:
        summary("No suitable hotel found this run (try adding keywords in config.yaml).")
        return 1
    print(f"Picked {hotel['hotelName']} ({hotel['hotelNo']}) via {hotel['_source']}"
          f" — link: {'your short link' if hotel.get('_link') else 'long affiliate link'}")

    written = write_post(hotel, cfg, [h.get("hook", "") for h in history],
                         post_number=len(history),
                         recent_kinds=[h.get("hook_kind", "") for h in history])
    reply_text = compose_reply(hotel, written)
    photos = images.prepare(hotel, dry_run=dry)
    if not photos:
        summary(f"No usable photos for {hotel['hotelName']}; skipped.")
        return 1

    preview = (f"### {'[DRY RUN] ' if dry else ''}{hotel['hotelName']}\n\n"
               f"**Post:** {written['hook']}\n\n**Photos:** " + " ".join(photos) +
               f"\n\n**Reply:**\n```\n{reply_text}\n```\n")
    if dry:
        summary(preview)
        return 0

    th = ThreadsClient()
    alts = [f"{hotel['hotelName']}の写真"] * len(photos)
    try:
        post_id = th.post_images(written["hook"], photos, alts)
    except ThreadsError as e:
        print(f"Post with Rakuten photo URLs failed ({e}); retrying with re-hosted copies")
        photos = images.prepare(hotel, force_rehost=True)
        post_id = th.post_images(written["hook"], photos, alts)

    reply_id, body = None, written["body"]
    for _ in range(4):
        try:
            reply_id = th.reply(post_id, compose_reply(hotel, written, body))
            break
        except ThreadsError as e:
            print(f"Reply failed ({e}); shortening and retrying")
            body = shorten(body)
    if not reply_id:
        summary(preview + "\n**⚠ Main post went up but the reply with the link failed — add it by hand.**")

    history.append({
        "hotelNo": int(hotel["hotelNo"]), "hotelName": hotel["hotelName"],
        "hook": written["hook"], "hook_kind": written.get("hook_kind", ""), "post_id": post_id, "reply_id": reply_id,
        "permalink": th.permalink(post_id), "posted_at": datetime.now(JST).isoformat(),
        "trigger": os.environ.get("TRIGGER", "manual"),
    })
    HISTORY.write_text(json.dumps(history, ensure_ascii=False, indent=1))
    upcoming.save(upcoming.remove(upcoming.load(), hotel["hotelNo"]))
    summary(preview + f"\nPosted: {history[-1]['permalink']}")
    return 0 if reply_id else 2


if __name__ == "__main__":
    sys.exit(run())

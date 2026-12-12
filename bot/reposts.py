"""Re-post your proven posts: same caption, same photos, same reply with your link.

Which posts qualify comes from data/insights.csv (the "Views report" job, which runs
every morning, so new posts that reach the view count join automatically). Each day,
the first post at or after `reposts.time` (12:00 JST) re-posts a post with at least
`reposts.min_views` views.
Within each group the bot takes the post it re-posted longest ago, so it cycles
through all of them before repeating any.

Needs the token to include `threads_read_replies` (to copy your link reply).
"""
from __future__ import annotations

import csv
import io
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from .threads import GRAPH, ThreadsClient, ThreadsError

ROOT = Path(__file__).resolve().parent.parent
INSIGHTS = ROOT / "data" / "insights.csv"
JST = timezone(timedelta(hours=9))
LINK = re.compile(r"https?://\S+")


def tier_for_today(history: list[dict], cfg: dict, now: datetime | None = None) -> int | None:
    """Minimum views for this run's re-post (e.g. 5000), or None for a normal post.
    The first post at or after `reposts.time` (JST) each day is the re-post."""
    rc = cfg.get("reposts") or {}
    if not rc.get("enabled"):
        return None
    now = (now or datetime.now(JST)).astimezone(JST)
    today = [h for h in history
             if datetime.fromisoformat(h["posted_at"]).astimezone(JST).date() == now.date()]
    if any(h.get("repost_of") for h in today):
        return None  # today's re-post is done
    hh, mm = (int(x) for x in str(rc.get("time", "12:00")).split(":"))
    if (now.hour, now.minute) < (hh, mm):
        return None
    return int(rc.get("min_views", 5000))


def candidates(min_views: int, cfg: dict, path: Path | None = None,
               history: list[dict] | None = None) -> list[dict]:
    """Original posts (not the bot's own re-post copies) in this view band, best first.
    One band (e.g. only 5000) = every post with at least that many views."""
    path = path or INSIGHTS
    if not path.exists():
        return []
    upper = 10 ** 12
    skip = (cfg.get("reposts") or {}).get("exclude_words") or []
    copies = {(h.get("permalink") or "").rstrip("/") for h in (history or []) if h.get("repost_of")}
    out = []
    for r in csv.DictReader(io.StringIO(path.read_text(encoding="utf-8"))):
        v = int(r.get("views") or 0)
        text = r.get("text") or ""
        if (not (min_views <= v < upper) or not text.strip() or any(w in text for w in skip)
                or (r.get("permalink") or "").rstrip("/") in copies):
            continue
        out.append({**r, "views": v})
    return sorted(out, key=lambda r: -r["views"])


def pick(cands: list[dict], history: list[dict]) -> list[dict]:
    """Order to try: never re-posted first (most views first), then re-posted longest ago."""
    last: dict[str, str] = {}
    for h in history:
        orig = (h.get("repost_of") or "").rstrip("/")
        if orig:
            last[orig] = max(last.get(orig, ""), h["posted_at"])
    return sorted(cands, key=lambda r: (last.get(r["permalink"].rstrip("/"), ""), -r["views"]))


class Source:
    """Reads an existing post (caption, photos, your link reply) from Threads."""

    def __init__(self, th: ThreadsClient):
        self.th, self.http, self.tok = th, th.http, th.token
        self._ids: dict[str, str] | None = None
        self._me: str | None = None

    def _get(self, path: str, **params) -> dict:
        params["access_token"] = self.tok
        r = self.http.get(path if path.startswith("http") else f"{GRAPH}/{path}",
                          params=params, timeout=30)
        d = r.json() if r.content else {}
        if r.status_code >= 400 or "error" in d:
            raise ThreadsError(f"{path} -> {r.status_code}: {d.get('error', d)}")
        return d

    def media_id(self, permalink: str) -> str | None:
        if self._ids is None:
            self._ids, url, params = {}, f"{self.th.user_id}/threads", {"fields": "id,permalink", "limit": 100}
            while url:
                d = self._get(url, **params)
                for p in d.get("data", []):
                    self._ids[p.get("permalink", "").rstrip("/")] = p["id"]
                url, params = d.get("paging", {}).get("next"), {}
        return self._ids.get(permalink.rstrip("/"))

    def post(self, media_id: str) -> tuple[str, list[str]]:
        """The post's full caption and its photo links."""
        d = self._get(media_id, fields="text,media_type,media_url,children")
        text = d.get("text") or ""
        if d.get("media_type") == "CAROUSEL_ALBUM":
            out = []
            for c in (d.get("children") or {}).get("data", []):
                cd = self._get(c["id"], fields="media_type,media_url")
                if cd.get("media_type") == "IMAGE" and cd.get("media_url"):
                    out.append(cd["media_url"])
            return text, out
        return text, ([d["media_url"]] if d.get("media_type") == "IMAGE" and d.get("media_url") else [])

    def my_reply(self, media_id: str) -> str | None:
        """Your own reply under the post that has the link (the details + #PR)."""
        if self._me is None:
            self._me = self._get("me", fields="username").get("username", "")
        try:
            d = self._get(f"{media_id}/replies", fields="id,text,username")
        except ThreadsError as e:
            if "permission" in str(e).lower() or "(#10)" in str(e) or "(#200)" in str(e):
                raise ThreadsError("Can't read replies: add the threads_read_replies permission in "
                                   "the Meta app, generate a new token and update "
                                   "THREADS_ACCESS_TOKEN.") from e
            raise
        for r in d.get("data", []):
            if r.get("username") == self._me and LINK.search(r.get("text") or ""):
                return r["text"]
        return None


def _rehost(urls: list[str], tag: str) -> list[str]:
    """Copy photos into the repo so Threads can fetch them (if the original links expired)."""
    from .images import MEDIA, _git_push, _media_base_url, _normalize
    from PIL import Image

    base = _media_base_url()
    if not base:
        return []
    MEDIA.mkdir(exist_ok=True)
    paths, out = [], []
    for i, u in enumerate(urls):
        try:
            img = Image.open(io.BytesIO(requests.get(u, timeout=30).content))
        except Exception as e:
            print(f"  couldn't download photo {i + 1}: {e}")
            continue
        p = MEDIA / f"repost_{tag}_{i}.jpg"
        _normalize(img).save(p, "JPEG", quality=90)
        paths.append(p)
        out.append(f"{base}/{p.name}")
    if paths:
        _git_push(paths)
    return out


def repost(th: ThreadsClient, cfg: dict, history: list[dict], min_views: int,
           dry: bool = False) -> dict | None:
    """Re-post the next proven post in this band. Returns a history entry, or None."""
    src = Source(th)
    for c in pick(candidates(min_views, cfg, history=history), history):
        try:
            mid = src.media_id(c["permalink"])
            if not mid:
                print(f"  {c['text'][:30]}: not on your account anymore (deleted?); skipping")
                continue
            (text, photos), reply_text = src.post(mid), src.my_reply(mid)
            text = text or c["text"]
        except ThreadsError as e:
            if "threads_read_replies" in str(e):
                raise
            print(f"  {c['text'][:30]}: couldn't read it ({e}); skipping")
            continue
        if not photos or not reply_text:
            print(f"  {c['text'][:30]}: no {'photos' if not photos else 'link reply'} to copy; skipping")
            continue
        print(f"Re-posting ({c['views']:,} views on {c['date']}): {text}")
        entry = {"hotelNo": None, "hotelName": "", "hook": text,
                 "hook_kind": f"repost:{min_views}", "repost_of": c["permalink"],
                 "reply_text": reply_text, "photos": photos}
        if dry:
            return entry
        try:
            post_id = th.post_images(text, photos)
        except ThreadsError as e:
            print(f"  posting with the original photo links failed ({e}); re-hosting copies")
            rehosted = _rehost(photos, mid)
            if not rehosted:
                continue
            post_id = th.post_images(text, rehosted)
        entry.update(post_id=post_id, reply_id=th.reply(post_id, reply_text),
                     permalink=th.permalink(post_id))
        return entry
    return None

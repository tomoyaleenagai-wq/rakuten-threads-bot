"""Views report for every post on the account (bot posts and ones you made by hand).

    MIN_VIEWS=10000 python -m bot.insights

Needs the token to include the `threads_manage_insights` permission.
Writes data/insights.csv (all posts) and a table of posts over MIN_VIEWS to the run summary.
"""
from __future__ import annotations

import csv
import io
import os
import sys
import time
from pathlib import Path

import requests

GRAPH = "https://graph.threads.net/v1.0"
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "insights.csv"
METRICS = ["views", "likes", "replies", "reposts", "quotes"]


class InsightsError(RuntimeError):
    pass


def _get(http, url: str, params: dict) -> dict:
    for attempt in range(3):
        r = http.get(url, params=params, timeout=30)
        data = r.json() if r.content else {}
        if r.status_code == 429 or (r.status_code >= 500 and attempt < 2):
            time.sleep(5 * (attempt + 1))
            continue
        if r.status_code >= 400 or "error" in data:
            raise InsightsError(f"{r.status_code}: {data.get('error', data)}")
        return data
    return {}


def all_posts(http, token: str, user_id: str) -> list[dict]:
    """Every top-level post on the account, newest first."""
    url = f"{GRAPH}/{user_id}/threads"
    params = {"fields": "id,text,timestamp,permalink,media_type", "limit": 100, "access_token": token}
    posts = []
    while url:
        data = _get(http, url, params)
        posts += data.get("data", [])
        url, params = data.get("paging", {}).get("next"), {}  # "next" already has the params
    return posts


def post_metrics(http, token: str, media_id: str) -> dict:
    data = _get(http, f"{GRAPH}/{media_id}/insights",
                {"metric": ",".join(METRICS), "access_token": token})
    out = {}
    for m in data.get("data", []):
        vals = m.get("values") or [{}]
        out[m["name"]] = int(vals[0].get("value", 0) or m.get("total_value", {}).get("value", 0) or 0)
    return out


def report(http, token: str, user_id: str, min_views: int) -> tuple[list[dict], str]:
    rows = []
    for p in all_posts(http, token, user_id):
        try:
            m = post_metrics(http, token, p["id"])
        except InsightsError as e:
            if "permission" in str(e).lower() or "(#10)" in str(e) or "(#200)" in str(e):
                raise InsightsError(
                    "Your token can't read insights. Add the threads_manage_insights permission "
                    "in the Meta app, generate a new token and update THREADS_ACCESS_TOKEN.") from e
            print(f"  skipped {p.get('permalink')}: {e}")
            continue
        rows.append({"date": (p.get("timestamp") or "")[:10],
                     "text": (p.get("text") or "").replace("\n", " ")[:60],
                     **{k: m.get(k, 0) for k in METRICS},
                     "permalink": p.get("permalink", "")})
    rows.sort(key=lambda r: r["views"], reverse=True)
    top = [r for r in rows if r["views"] >= min_views]
    md = [f"### Posts with {min_views:,}+ views: {len(top)} of {len(rows)}\n",
          "| # | Views | Likes | Replies | Date | Post |", "|---|---:|---:|---:|---|---|"]
    for i, r in enumerate(top, 1):
        md.append(f"| {i} | {r['views']:,} | {r['likes']:,} | {r['replies']:,} | {r['date']} | "
                  f"[{r['text'] or '(photo)'}]({r['permalink']}) |")
    if not top:
        md.append("| – | – | – | – | – | none yet |")
    return rows, "\n".join(md)


def save_csv(rows: list[dict], path: Path = OUT) -> None:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=["date", "views", "likes", "replies", "reposts", "quotes",
                                        "text", "permalink"], lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    path.parent.mkdir(exist_ok=True)
    path.write_text(buf.getvalue(), encoding="utf-8")


def main() -> int:
    token = os.environ["THREADS_ACCESS_TOKEN"].strip()
    user_id = (os.environ.get("THREADS_USER_ID") or "me").strip()
    min_views = int(os.environ.get("MIN_VIEWS") or 10000)
    try:
        rows, md = report(requests.Session(), token, user_id, min_views)
    except InsightsError as e:
        print(f"ERROR: {e}")
        return 1
    save_csv(rows)
    print(md)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(md + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

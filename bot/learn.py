"""Learn which caption styles get views, and post the winners more often.

Runs daily after the views report. For every caption in config.yaml's
viral_hooks it finds the posts (yours and the bot's, not repost copies) that
used it, takes their median views, and saves a weight per caption to
data/hook_weights.json. The writer then picks captions in proportion to those
weights, while every caption keeps a small share so new or unlucky ones still
get tested.

Captions are matched by their text, so editing or reordering viral_hooks is safe.
"""
from __future__ import annotations

import csv
import json
import os
import re
import statistics
from datetime import date, timedelta
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
WEIGHTS = ROOT / "data" / "hook_weights.json"

MIN_AGE_DAYS = 3        # views are still climbing before this
LOOKBACK_DAYS = 120
PRIOR_POSTS = 8         # captions with few posts are pulled toward the overall median
EXPLORE = 0.15          # share of picks spread evenly over all captions
MAX_SHARE = 0.4         # no caption gets more than this


def _variants(cap) -> list[str]:
    if isinstance(cap, dict):
        cap = cap.get("text")
    return cap if isinstance(cap, list) else [cap]


def _pattern(template: str) -> re.Pattern:
    out = ""
    for part in re.split(r"(\{dest\}|\{feature\})", template):
        if part == "{dest}":
            out += r".{1,15}?"
        elif part == "{feature}":
            out += r".{0,25}?"
        else:
            core = part.rstrip("、。！？?!🔥 ")  # endings vary (、、 vs 、、、)
            out += re.escape(core)
    return re.compile("^" + out)


def matchers(cfg: dict) -> list[list[re.Pattern]]:
    return [[_pattern(v) for v in _variants(c)] for c in cfg.get("viral_hooks") or []]


def caption_of(text: str, pats: list[list[re.Pattern]]) -> int | None:
    t = re.sub(r"\s+", "", text or "")
    for i, ps in enumerate(pats):
        if any(p.search(t) for p in ps):
            return i
    return None


def learn(cfg: dict, insights: list[dict], history: list[dict], today: date) -> dict:
    pats = matchers(cfg)
    copies = {h.get("permalink") for h in history if h.get("repost_of") or h.get("kind") == "campaign"}
    newest = (today - timedelta(days=MIN_AGE_DAYS)).isoformat()
    oldest = (today - timedelta(days=LOOKBACK_DAYS)).isoformat()
    views: dict[int, list[int]] = {i: [] for i in range(len(pats))}
    for r in insights:
        if r["permalink"] in copies or not (oldest <= r["date"] <= newest):
            continue
        i = caption_of(r["text"], pats)
        if i is not None:
            views[i].append(int(r["views"] or 0))
    every = [v for vs in views.values() for v in vs]
    overall = statistics.median(every) if every else 1
    score = {i: ((len(vs) * statistics.median(vs) if vs else 0) + PRIOR_POSTS * overall)
                / (len(vs) + PRIOR_POSTS) for i, vs in views.items()}
    total = sum(score.values()) or 1
    n = len(score) or 1
    w = {i: EXPLORE / n + (1 - EXPLORE) * s / total for i, s in score.items()}
    for _ in range(5):  # cap the top caption and share the rest out
        over = {i: x - MAX_SHARE for i, x in w.items() if x > MAX_SHARE}
        if not over:
            break
        spare = sum(over.values())
        under = [i for i in w if i not in over]
        for i in over:
            w[i] = MAX_SHARE
        base = sum(w[i] for i in under) or 1
        for i in under:
            w[i] += spare * w[i] / base
    return {
        "updated": today.isoformat(),
        "weights": {str(i): round(x, 4) for i, x in w.items()},
        "stats": {str(i): {"posts": len(vs), "median_views": int(statistics.median(vs)) if vs else None}
                  for i, vs in views.items()},
    }


def load_weights(path: Path | None = None) -> dict[int, float]:
    try:
        return {int(k): float(v) for k, v in json.loads((path or WEIGHTS).read_text())["weights"].items()}
    except (OSError, ValueError, KeyError):
        return {}


def main() -> None:
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    insights = list(csv.DictReader(open(ROOT / "data" / "insights.csv", encoding="utf-8")))
    history = json.loads((ROOT / "data" / "posted.json").read_text())
    out = learn(cfg, insights, history, date.today())
    WEIGHTS.write_text(json.dumps(out, ensure_ascii=False, indent=1))
    lines = ["### Caption styles: what's working", "",
             "| caption | posts | median views | share of picks |", "|---|---|---|---|"]
    for i, cap in enumerate(cfg.get("viral_hooks") or []):
        s = out["stats"][str(i)]
        lines.append(f"| {_variants(cap)[0]} | {s['posts']} | {s['median_views'] or '–'} | "
                     f"{out['weights'][str(i)]:.0%} |")
    md = "\n".join(lines) + "\n"
    print(md)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(md)


if __name__ == "__main__":
    main()

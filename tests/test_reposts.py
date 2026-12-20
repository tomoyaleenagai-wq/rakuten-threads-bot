import json
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from bot import reposts
from bot.threads import ThreadsClient

JST = timezone(timedelta(hours=9))
REAL = yaml.safe_load(Path("config.yaml").read_text())
# the older ordering tests run with the time gaps switched off
CFG = dict(REAL, reposts=dict(REAL["reposts"], min_age_days=0, repeat_after_days=0, same_caption_days=0))
NOW = datetime(2026, 12, 6, 13, 0, tzinfo=JST)


def h(day, hour, hook="x", **kw):
    return {"posted_at": datetime(2026, 12, day, hour, 0, tzinfo=JST).isoformat(), "hook": hook, **kw}


def test_repost_is_first_post_at_or_after_noon():
    at = lambda hh, mm: datetime(2026, 12, 6, hh, mm, tzinfo=JST)
    yesterday = [h(5, 12, repost_of="https://t/p/X")]
    assert reposts.tier_for_today(yesterday, CFG, at(7, 40)) is None              # morning: queue
    assert reposts.tier_for_today(yesterday + [h(6, 7)], CFG, at(12, 35)) == 5000  # first after 12:00
    done = yesterday + [h(6, 7), h(6, 12, repost_of="https://t/p/Y")]
    assert reposts.tier_for_today(done, CFG, at(17, 50)) is None                  # already done today
    # GitHub ran late and the 12:10 slot came at 14:20 -> still the re-post
    assert reposts.tier_for_today(yesterday + [h(6, 7)], CFG, at(14, 20)) == 5000
    assert reposts.tier_for_today([], dict(CFG, reposts={"enabled": False}), at(13, 0)) is None


def write_csv(tmp_path):
    p = tmp_path / "insights.csv"
    p.write_text("date,views,likes,replies,reposts,quotes,text,permalink\n"
                 "2026-08-24,121587,1,1,0,0,伊勢志摩に行くなら、ここは絶対泊まらないで、、,https://t/p/A\n"
                 "2026-11-15,89702,1,1,0,0,秩父のこのやどは流石にエモすぎて滅、、、、,https://t/p/B\n"
                 "2026-08-31,79251,1,1,0,0,宮城行くならここしかなくね？？,https://t/p/C\n"
                 "2026-12-01,12000,1,1,0,0,宮城行くならここしかなくね？？,https://t/p/C2\n"
                 "2026-09-07,9343,1,1,0,0,奈良に行くならここしかないっしょ,https://t/p/D\n"
                 "2026-11-14,8448,1,1,0,0,鹿児島に行くなら海見ながら露天に入れるここ、、,https://t/p/E\n"
                 "2026-09-01,400,1,1,0,0,low,https://t/p/F\n", encoding="utf-8")
    return p


def test_bands_exclusions_and_cycle(tmp_path):
    p = write_csv(tmp_path)
    copy = {"posted_at": "2026-12-02T12:00:00+09:00", "repost_of": "https://t/p/C",
            "permalink": "https://t/p/C2"}  # C2 is the bot's own re-post of C
    every = reposts.candidates(5000, CFG, p, history=[copy])  # one band: all 5,000+ originals
    assert [c["permalink"] for c in every] == ["https://t/p/A", "https://t/p/B", "https://t/p/C",
                                               "https://t/p/D", "https://t/p/E"]  # copy and 400 left out
    assert "https://t/p/C2" in [c["permalink"] for c in reposts.candidates(5000, CFG, p)]
    excl = dict(CFG, reposts=dict(CFG["reposts"], exclude_words=["泊まらないで"]))
    assert "https://t/p/A" not in [c["permalink"] for c in reposts.candidates(5000, excl, p)]
    top = [c for c in every if c["permalink"] != "https://t/p/A"][:2]
    # cycle: never re-posted first, then the one re-posted longest ago
    hist = [h(3, 12, repost_of="https://t/p/B")]
    assert reposts.pick(top, hist, CFG)[0]["permalink"] == "https://t/p/C"
    hist.append(h(4, 12, repost_of="https://t/p/C"))
    assert reposts.pick(top, hist, CFG)[0]["permalink"] == "https://t/p/B"
    # a NEW post that happens to use the same caption doesn't count as re-posting B
    hist.append(h(5, 12, "秩父のこのやどは流石にエモすぎて滅、、、、"))
    assert reposts.pick(top, hist, CFG)[0]["permalink"] == "https://t/p/B"


class R:
    def __init__(self, d, code=200):
        self._d, self.status_code, self.content = d, code, json.dumps(d).encode()

    def json(self):
        return self._d


def fake_threads(replies_ok=True):
    posted = []

    def get(url, params, timeout):
        u = url.replace("https://graph.threads.net/v1.0/", "")
        if u == "42/threads":
            return R({"data": [{"id": "111", "permalink": "https://t/p/B"}], "paging": {"next": "PAGE2"}})
        if u == "PAGE2":
            return R({"data": [{"id": "222", "permalink": "https://t/p/C"}]})
        if u == "me":
            return R({"username": "otokutabihanta"})
        if u == "111":
            return R({"text": "秩父のこのやどは流石にエモすぎて滅、、、、", "media_type": "CAROUSEL_ALBUM",
                      "children": {"data": [{"id": "c1"}, {"id": "c2"}]}})
        if u in ("c1", "c2"):
            return R({"media_type": "IMAGE", "media_url": f"https://cdn/{u}.jpg"})
        if u == "111/replies":
            if not replies_ok:
                return R({"error": {"message": "(#10) Application does not have permission"}}, 403)
            return R({"data": [{"id": "r0", "username": "someone", "text": "行きたい https://x"},
                               {"id": "r1", "username": "otokutabihanta",
                                "text": "宿(埼玉・秩父)\n説明。\nhttps://a.r10.to/hXyZ #PR"}]})
        if u == "222":
            return R({"text": "宮城行くならここしかなくね？？", "media_type": "IMAGE", "media_url": "https://cdn/m.jpg"})
        if u == "222/replies":
            return R({"data": []})
        return R({"status": "FINISHED", "permalink": "https://t/p/NEW"})

    def post(url, data, timeout):
        posted.append((url.rsplit("/", 1)[-1], dict(data)))
        return R({"id": f"n{len(posted)}"})
    return ThreadsClient("tok", "42", session=types.SimpleNamespace(get=get, post=post), wait=0), posted


def test_repost_rewrites_tomaranaide_caption(tmp_path, monkeypatch):
    monkeypatch.setattr(reposts, "INSIGHTS", write_csv(tmp_path))
    monkeypatch.setattr("time.sleep", lambda s: None)
    th, posted = fake_threads()
    real_get = th.http.get
    th.http.get = lambda url, params, timeout: (R({"text": "秩父に行くなら、ここは絶対泊まらないで、、",
        "media_type": "IMAGE", "media_url": "https://cdn/x.jpg"}) if url.endswith("/111") else real_get(url, params, timeout))
    entry = reposts.repost(th, CFG, [h(1, 9, repost_of="https://t/p/A")], 5000)
    assert entry["hook"] == "秩父に行くならここしかないって、、"
    assert [d for p, d in posted if d.get("media_type") == "IMAGE"][0]["text"] == "秩父に行くならここしかないって、、"


def test_repost_copies_caption_photos_and_link_reply(tmp_path, monkeypatch):
    monkeypatch.setattr(reposts, "INSIGHTS", write_csv(tmp_path))
    monkeypatch.setattr("time.sleep", lambda s: None)
    th, posted = fake_threads()
    entry = reposts.repost(th, CFG, [h(1, 9, repost_of="https://t/p/A")], 5000)
    assert entry["hook"] == "秩父のこのやどは流石にエモすぎて滅、、、、" and entry["repost_of"] == "https://t/p/B"
    imgs = [d["image_url"] for p, d in posted if d.get("media_type") == "IMAGE"]
    assert imgs == ["https://cdn/c1.jpg", "https://cdn/c2.jpg"]
    assert [d for p, d in posted if d.get("media_type") == "CAROUSEL"][0]["text"] == entry["hook"]
    reply = [d for p, d in posted if d.get("media_type") == "TEXT"][0]
    assert reply["text"].endswith("https://a.r10.to/hXyZ #PR") and "someone" not in reply["text"]
    assert entry["permalink"] == "https://t/p/NEW"


def test_post_without_link_reply_is_skipped_and_permission_error_explained(tmp_path, monkeypatch):
    monkeypatch.setattr(reposts, "INSIGHTS", write_csv(tmp_path))
    hist = [h(1, 9, repost_of="https://t/p/A"),   # A re-posted earliest
            h(5, 12, repost_of="https://t/p/B")]  # B re-posted recently -> C, then A, then B
    th, _ = fake_threads()
    entry = reposts.repost(th, CFG, hist, 5000, dry=True)
    assert entry["repost_of"] == "https://t/p/B"  # C: no link reply, A: not on account -> B
    th, _ = fake_threads(replies_ok=False)
    try:
        reposts.repost(th, CFG, [h(1, 9, repost_of="https://t/p/A")], 5000, dry=True)
        assert False
    except Exception as e:
        assert "threads_read_replies" in str(e)


def test_main_reposts_on_slot_and_falls_back(monkeypatch, tmp_path):
    from bot import main
    monkeypatch.setattr(main, "HISTORY", tmp_path / "posted.json")
    monkeypatch.setattr(main.reposts, "tier_for_today", lambda hist, cfg: 5000 if not any(
        x.get("repost_of") for x in hist) else None)
    today = datetime.now(JST)
    (tmp_path / "posted.json").write_text(json.dumps([{"posted_at": today.isoformat(), "hook": "a", "hotelNo": 5}]))
    monkeypatch.setattr(main, "ThreadsClient", lambda: None)
    monkeypatch.setattr(main.reposts, "repost", lambda th, cfg, hist, tier, dry=False: {
        "hotelNo": None, "hook": "宮城行くならここしかなくね？？", "hook_kind": f"repost:{tier}",
        "repost_of": "https://t/p/C", "reply_text": "r https://a.r10.to/x #PR", "photos": ["u"],
        "post_id": "P", "reply_id": "R", "permalink": "https://t/p/NEW"})
    monkeypatch.setattr(main, "RakutenClient", lambda: (_ for _ in ()).throw(AssertionError("no normal post")))
    monkeypatch.delenv("DRY_RUN", raising=False)
    assert main.run() == 0
    hist = json.loads((tmp_path / "posted.json").read_text())
    assert hist[-1]["hook_kind"] == "repost:5000" and "photos" not in hist[-1]
    assert hist[-1]["trigger"] == "manual"
    assert main.recently_posted(hist, 120) == {5}  # re-post entries have no hotel
    # with a re-post failing on the re-post slot, it falls back to a normal post
    monkeypatch.setattr(main.reposts, "repost", lambda *a, **k: None)
    hist = [x for x in hist if not x.get("repost_of")]
    (tmp_path / "posted.json").write_text(json.dumps(hist))
    called = []
    monkeypatch.setattr(main, "RakutenClient", lambda: called.append(1) or (_ for _ in ()).throw(RuntimeError("stop")))
    try:
        main.run()
    except RuntimeError:
        pass
    assert called  # went on to a normal queue post


def test_timed_runs_are_held_back_but_manual_runs_never():
    from bot import main
    at = lambda d, hh, mm: datetime(2026, 12, d, hh, mm, tzinfo=JST)
    hist = [h(5, 22, trigger="github")]
    assert "quiet hours" in main.skip_reason(hist, CFG, "github", at(6, 3, 6))
    assert main.skip_reason(hist, CFG, "manual", at(6, 3, 6)) is None          # you ran it yourself
    assert main.skip_reason(hist, CFG, "external", at(6, 7, 35)) is None
    five = [h(6, x) for x in (7, 9, 12, 17, 20)]
    assert "already 5" in main.skip_reason(five, CFG, "external", at(6, 22, 35))
    assert "minutes ago" in main.skip_reason([h(6, 12)], CFG, "external", at(6, 12, 45))
    # outside timer active in the last day -> GitHub's late runs stand down
    ext = [h(6, 12, trigger="external")]
    assert "outside timer" in main.skip_reason(ext, CFG, "github", at(6, 17, 50))
    assert main.skip_reason(ext, CFG, "external", at(6, 17, 35)) is None
    # outside timer silent for over a day -> GitHub takes over again
    assert main.skip_reason([h(4, 12, trigger="external"), h(5, 22, trigger="github")],
                            CFG, "github", at(6, 7, 45)) is None


def test_time_gaps_keep_recent_viral_posts_back():
    now = datetime(2026, 12, 15, 12, 30, tzinfo=JST)
    c = lambda p, d, text="x": {"permalink": p, "date": d, "views": 9000, "text": text}
    # the real 12/13 case: the bot posted 宮古島 on 12/11, it hit 54k, and was re-posted 2 days later
    miyako = c("https://t/p/M", "2026-12-11", "宮古島に行くなら、ここは絶対に泊まるな、、")
    hist = [{"posted_at": "2026-12-11T15:59:00+09:00", "hook": miyako["text"], "hotelNo": 197781,
             "permalink": "https://t/p/M"}]
    assert "waits 21 days" in reposts.too_soon(miyako, hist, REAL, datetime(2026, 12, 13, 12, 30, tzinfo=JST))
    assert reposts.too_soon(miyako, hist, REAL, datetime(2027, 1, 2, 12, 30, tzinfo=JST)) is None  # 22 days on
    # re-posted 10 days ago -> waits until 30 days have passed
    old = c("https://t/p/O", "2026-09-01")
    again = [{"posted_at": "2026-12-05T12:30:00+09:00", "hook": "x", "repost_of": "https://t/p/O"}]
    assert "waits 30 days" in reposts.too_soon(old, again, REAL, now)
    assert reposts.too_soon(old, again, REAL, datetime(2027, 1, 5, 12, 30, tzinfo=JST)) is None
    # same hotel posted as a NEW post last week -> wait
    viral = c("https://t/p/V", "2026-10-01")
    hotel = [{"posted_at": "2026-10-01T12:00:00+09:00", "hook": "a", "hotelNo": 42, "permalink": "https://t/p/V"},
             {"posted_at": "2026-12-10T08:00:00+09:00", "hook": "b", "hotelNo": 42, "permalink": "https://t/p/N"}]
    assert "that hotel was posted" in reposts.too_soon(viral, hotel, REAL, now)
    # identical caption went out 3 days ago (different hotel) -> wait
    cap = c("https://t/p/C", "2026-09-01", "埼玉行くならここしかなくね？？")
    same = [{"posted_at": "2026-12-12T17:30:00+09:00", "hook": "埼玉行くならここしかなくね？？", "hotelNo": 7}]
    assert "same caption" in reposts.too_soon(cap, same, REAL, now)
    # pick() leaves the too-soon ones out and keeps the rest
    assert [x["permalink"] for x in reposts.pick([miyako, old], hist, REAL, now)] == ["https://t/p/O"]

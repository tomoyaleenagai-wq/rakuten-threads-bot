import json
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from bot import reposts
from bot.threads import ThreadsClient

JST = timezone(timedelta(hours=9))
CFG = yaml.safe_load(Path("config.yaml").read_text())
NOW = datetime(2026, 12, 6, 13, 0, tzinfo=JST)


def h(day, hour, hook="x", **kw):
    return {"posted_at": datetime(2026, 12, day, hour, 0, tzinfo=JST).isoformat(), "hook": hook, **kw}


def test_which_slot_is_a_repost():
    yesterday = [h(5, 8), h(5, 12), h(5, 18), h(5, 20), h(5, 22)]
    assert reposts.tier_for_today(yesterday, CFG, NOW) is None                  # 1st post today
    assert reposts.tier_for_today(yesterday + [h(6, 8)], CFG, NOW) == 5000      # 2nd: the re-post
    for n in (2, 3, 4):                                                         # 3rd-5th: queue
        assert reposts.tier_for_today(yesterday + [h(6, 8)] * n, CFG, NOW) is None
    assert reposts.tier_for_today([h(6, 8)], dict(CFG, reposts={"enabled": False}), NOW) is None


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
    assert reposts.pick(top, hist)[0]["permalink"] == "https://t/p/C"
    hist.append(h(4, 12, repost_of="https://t/p/C"))
    assert reposts.pick(top, hist)[0]["permalink"] == "https://t/p/B"
    # a NEW post that happens to use the same caption doesn't count as re-posting B
    hist.append(h(5, 12, "秩父のこのやどは流石にエモすぎて滅、、、、"))
    assert reposts.pick(top, hist)[0]["permalink"] == "https://t/p/B"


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
    assert main.recently_posted(hist, 120) == {5}  # re-post entries have no hotel
    # 3rd post today is a normal post; with repost failing on a repost slot, it also falls back
    monkeypatch.setattr(main.reposts, "repost", lambda *a, **k: None)
    hist.append({"posted_at": today.isoformat(), "hook": "b", "hotelNo": 6})
    (tmp_path / "posted.json").write_text(json.dumps(hist))
    called = []
    monkeypatch.setattr(main, "RakutenClient", lambda: called.append(1) or (_ for _ in ()).throw(RuntimeError("stop")))
    try:
        main.run()
    except RuntimeError:
        pass
    assert called  # went on to a normal queue post

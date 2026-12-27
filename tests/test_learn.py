from datetime import date
from bot import learn

CFG = {"viral_hooks": ["{dest}のこのやどは流石にエモすぎて滅、、、、",
                       ["{dest}行くならここしかなくね？？", "{dest}行くならここしかないって、、"],
                       "{dest}に行くなら{feature}ここ、、"]}


def row(text, views, d="2026-12-01", link=None):
    return {"text": text, "views": str(views), "date": d, "permalink": link or text}


def test_matches_captions_by_text():
    pats = learn.matchers(CFG)
    assert learn.caption_of("京都に行くならここしかないって、、、", pats) == 1
    assert learn.caption_of("宮城行くならここしかなくね？？", pats) == 1
    assert learn.caption_of("秩父のこのやどは流石にエモすぎて滅、、", pats) == 0
    assert learn.caption_of("熱海に行くなら海見ながら露天入れるここ、、", pats) == 2
    assert learn.caption_of("全然ちがう文章", pats) is None


def test_winners_get_more_but_everyone_keeps_a_share():
    ins = [row(f"埼玉行くならここしかなくね？？{i}", 20000) for i in range(10)] + \
          [row(f"熱海に行くなら露天ここ、、{i}", 200) for i in range(10)] + \
          [row("秩父のこのやどは流石にエモすぎて滅", 3000)]
    w = learn.learn(CFG, ins, [], date(2026, 12, 27))["weights"]
    assert w["1"] == max(w.values()) and w["1"] <= learn.MAX_SHARE + 1e-9
    assert min(w.values()) > 0.03
    assert abs(sum(w.values()) - 1) < 1e-6


def test_ignores_reposts_and_too_new_posts():
    ins = [row("埼玉行くならここしかなくね？？", 90000, link="copy"),
           row("宮城行くならここしかなくね？？", 90000, d="2026-12-26")]
    out = learn.learn(CFG, ins, [{"permalink": "copy", "repost_of": "x"}], date(2026, 12, 27))
    assert out["stats"]["1"]["posts"] == 0

import json
import random
import types
from pathlib import Path
from unittest import mock

import yaml

from bot import writer

CFG = yaml.safe_load(Path("config.yaml").read_text())
BASE = {"hotelNo": 1, "hotelName": "テスト旅館", "reviewAverage": 4.5, "reviewCount": 300,
        "hotelImageUrl": "x", "hotelInformationUrl": "u"}


def _msg(n, feature):
    t = json.dumps({"destination": "埼玉", "area": "埼玉・秩父", "body": "源泉かけ流し。",
                    "hook": f"埼玉の激エモ宿{n}見つけた、、", "feature": feature})
    return types.SimpleNamespace(content=[types.SimpleNamespace(type="text", text=t)], stop_reason="end_turn")


def run(hotel, n_posts=50, feature="露天、海", seed=3):
    hooks, kinds, rng = [], [], random.Random(seed)
    for n in range(n_posts):
        fake = mock.Mock()
        fake.messages.create.return_value = _msg(n, feature)
        w = writer.write_post(hotel, CFG, hooks, client=fake, rng=rng, post_number=n, recent_kinds=kinds)
        hooks.append(w["hook"]); kinds.append(w["hook_kind"])
    return hooks, kinds


def test_four_in_five_viral_and_no_back_to_back_repeats():
    hooks, kinds = run(dict(BASE, hotelMinCharge=8000, breakfastAverage=4.7, aboutBath="天然温泉"),
                       feature="海見ながら露天に入れる")
    assert [i for i, k in enumerate(kinds) if k == "ai"] == list(range(4, 50, 5))
    viral = [k for k in kinds if k != "ai"]
    assert all(a != b for a, b in zip(viral, viral[1:]))
    assert len(set(viral)) == len(CFG["viral_hooks"])  # every format family gets used
    for h in ["埼玉のコスパ最強の宿見つけた、、", "埼玉にあるこの温泉レベチすぎる、、、",
              "埼玉に行くならここの朝ごはん一択、、", "埼玉に行くなら海見ながら露天に入れるここ、、"]:
        assert h in hooks


def test_claims_only_when_data_backs_them():
    pricey = dict(BASE, hotelMinCharge=45000, breakfastAverage=3.9, hotelName="シティホテル")
    hooks, _ = run(pricey)
    joined = "\n".join(hooks)
    assert "コスパ最強" not in joined and "温泉レベチ" not in joined and "朝ごはん一択" not in joined
    assert "ここ、、" not in "".join(h for h in hooks if "に行くなら" in h and h.endswith("ここ、、"))


def test_every_wording_from_the_10k_posts_is_reachable():
    wordings = set()
    for cap in CFG["viral_hooks"]:
        cap = cap["text"] if isinstance(cap, dict) else cap
        wordings.update(cap if isinstance(cap, list) else [cap])
    for w in ["{dest}のこのやどは流石にエモすぎて滅、、、、",
              "{dest}行くならここしかなくね？？", "{dest}行くならここしかないって、、",
              "{dest}行くならここしかないっしょ", "{dest}に行くなら絶対にここだって、、",
              "{dest}に行くならここしかないって、、、", "{dest}のコスパ最強の宿見つけた、、",
              "ここ{dest}の宿おしゃれすぎるって、、",
              "{dest}に行くなら絶対にここに泊まって、、、",
              "{dest}にあるこの温泉レベチすぎる、、、",
              "{dest}に行くならここの朝ごはん一択、、"]:
        assert w in wordings, w
    hooks, _ = run(dict(BASE, hotelMinCharge=8000, breakfastAverage=4.7, aboutBath="温泉"),
                   n_posts=300, feature="海見ながら露天に入れる")
    used = {h.replace("埼玉", "{dest}") for h in hooks}
    assert wordings - {"{dest}に行くなら{feature}ここ、、"} <= used


def test_no_tomaranaide_anywhere_in_new_posts():
    hooks, _ = run(dict(BASE, hotelMinCharge=8000, breakfastAverage=4.7, aboutBath="温泉"),
                   n_posts=200, feature="海見ながら露天に入れる")
    assert not any(writer.NEGATIVE.search(h) for h in hooks)
    for cap in CFG["viral_hooks"] + CFG["hook_templates"] + CFG["hook_examples"]:
        cap = cap["text"] if isinstance(cap, dict) else cap
        for w in (cap if isinstance(cap, list) else [cap]):
            assert not writer.NEGATIVE.search(w), w
    # an AI hook with the wording is rejected
    assert not writer.good_hook("京都に行くならここには絶対に泊まらないで、、", BASE, [])
    assert writer.good_hook("北海道泊まるならここしかないって、、", BASE, [])  # 泊まるなら is fine


def test_soften_caption():
    s = writer.soften_caption
    assert s("伊勢志摩に行くなら、ここは絶対泊まらないで、、") == "伊勢志摩に行くならここしかないって、、"
    assert s("神奈川行くならここには絶対に泊まらないで、、") == "神奈川行くならここしかないって、、"
    assert s("山口に行くなら、ここには絶対に泊まるな、、💦") == "山口に行くならここしかないって、、💦"
    assert s("北海道に行くなら絶対にここに泊まらないで、、") == "北海道に行くならここしかないって、、"
    assert s("京都に行くならここ止まらないで、、") == "京都に行くならここしかないって、、"
    assert s("沖縄行くなら泊まっちゃダメなとこ、、") == "沖縄行くならここしかないって、、"  # odd wording -> rebuilt
    for keep in ["北海道泊まるならここしかないって、、、", "秩父のこのやどは流石にエモすぎて滅、、、、"]:
        assert s(keep) == keep

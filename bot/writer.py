"""Writes the hook (main post) and the details (self-reply) with Claude."""
from __future__ import annotations

import json
import os
import random
import re

import anthropic

from . import learn


# The page's own post (the style everything must match).
STYLE_EXAMPLE = """\
TAOYA南志摩(三重・志摩)
太平洋を望むオーシャンリゾートで、食事も温泉もオールインクルーシブ。黄金色に染まる海を一望できるインフィニティ温泉が名物で、全室オーシャンビュー。近鉄・鵜方駅から車で約20分、送迎バスもあり(要予約)。"""

DEFAULT_HOOKS = ["{dest}行くならここしかないって、、"]
DEFAULT_EXAMPLES = ["埼玉行くならここしかなくね？？"]

# "Don't stay here" captions read as a warning about the hotel (an owner complained),
# so they're never used. Old viral posts with them get "ここしかないって" when re-posted.
NEGATIVE = re.compile(r"泊まらない|泊まるな(?!ら)|泊まっては|止まらない|泊まっちゃダメ")
_NEG_PHRASE = re.compile(
    r"[、,]?\s*(?:絶対に?\s*)?ここ(?:は|には|に)?\s*(?:絶対に?\s*)?"
    r"(?:泊まらないで|泊まるな(?!ら)|泊まっては(?:いけない|行けない|だめ|ダメ)|止まらないで|泊まっちゃダメ)")


def soften_caption(text: str) -> str:
    """「〇〇に行くなら、ここは絶対泊まらないで、、」 -> 「〇〇に行くならここしかないって、、」"""
    if not NEGATIVE.search(text or ""):
        return text
    out = _NEG_PHRASE.sub("ここしかないって", text)
    if NEGATIVE.search(out):  # some other wording: rebuild from the place name
        m = re.match(r"^(.+?行くなら)", text)
        out = (m.group(1) if m else "") + "ここしかないって、、"
    return out

# Words that make a post read as AI-written. Any of these -> rewrite.
BANNED = ["楽しめ", "ゆったり", "贅沢", "至福", "魅力", "癒し", "堪能", "極上", "非日常",
          "心ゆくまで", "ひととき", "特別な", "ぜひ", "是非", "おすすめ", "オススメ", "最高",
          "体験", "叶え", "満喫", "誘", "！", "!", "？", "?", "♪", "✨", "〜♪", "でしょう", "ませんか"]

SYSTEM = """あなたは旅行好きの個人がやっているThreadsアカウントの中の人です。
宿の紹介文を、下の例文とまったく同じ温度感・リズムで書きます。広告っぽさ、AIっぽさは厳禁。
事実は渡された宿データにあることだけを使い、データにないこと(送迎、全室〇〇、受賞歴、安さ等)は絶対に作らない。"""

PROMPT = """宿データをもとに、次の例文と同じ書き方で紹介文を書いてください。

【例文(これが手本。文体・長さ・リズムをそのまま真似る)】
{style}

# 書き方のルール
- body は3文。
  1文目: どんな宿か + 一番の売り(「〜で、〜。」の形)
  2文目: 名物の設備・お風呂・食事・部屋の特徴を具体的に(「〜が名物で、〜。」のような形)
  3文目: アクセス(駅名・車で何分・送迎など、データにある場合のみ)
- 体言止め・言い切り。です・ます調は使わない。
- 具体的な名詞を使う(「露天風呂付き客室」「源泉かけ流し」「海鮮会席」など)。ふわっとした褒め言葉は使わない。
- 次の言葉は使わない: {banned}
- 感嘆符・疑問符・絵文字・ハッシュタグは使わない。
- body は{max_chars}文字以内。口コミ点数・件数・宿名は body に書かない(自動で付けます)。
- area: 「都道府県(県・府・都は省略)・市町村や温泉地名」。例: 三重・志摩 / 神奈川・箱根 / 熊本・天草
- destination: 旅行先として一般的に呼ばれる地名を1つ(2〜6文字)。例: 伊勢志摩 / 箱根 / 天草 / 草津 / 京都
- hook: メイン投稿の1行。下の「フックの例」とまったく同じノリ(友達にLINEするようなタメ口、語尾は「、、」「、、、」、たまに🔥)で、この宿用に新しく1つ書く。
  - 地名(destination か、近くの有名スポット)を入れる。宿名は入れない。
  - 15〜30文字。ハッシュタグ・「？」・「！」は使わない。🔥以外の絵文字は使わない。
  - 宿の実際の特徴に合わせる(温泉がない宿を「温泉宿」と呼ばない、ビジネスホテルを「豪華」と言わない)。
  - 「泊まらないで」「泊まるな」など、宿をすすめないように読める言い回しは絶対に使わない。
  - 最近使ったフックと同じ言い回しにしない: {recent_hooks}

# フックの例(この人の実際の投稿)
{hook_examples}

- feature: 「〇〇に行くなら＿＿ここ、、」の＿＿に入る、この宿ならではの体験を1つ(6〜18文字、タメ口)。
  例: 海見ながら露天に入れる / 部屋に露天風呂ついてる / 富士山見ながら温泉入れる / 朝から海鮮食べれる
  宿データで確認できることだけ。句読点・記号なし。

出力はJSONのみ: {{"destination": "...", "area": "...", "body": "...", "hook": "...", "feature": "..."}}

# 宿データ
{facts}
"""

FACT_KEYS = [
    "hotelName", "address1", "address2", "hotelSpecial", "access", "nearestStation",
    "hotelMinCharge", "reviewAverage", "serviceAverage", "roomAverage", "bathAverage",
    "breakfastAverage", "dinnerAverage", "aboutBath", "bathType", "bathQuality",
    "aboutMealPlace", "hotelFacilities", "roomFacilities", "aboutLeisure",
    "checkinTime", "checkoutTime", "privilege", "otherInformation", "userReview",
    "parkingInformation",
]


def hotel_facts(h: dict) -> str:
    facts = {}
    for k in FACT_KEYS:
        v = h.get(k)
        if v in (None, "", [], {}):
            continue
        if isinstance(v, list):  # e.g. [{"item": "露天風呂"}, ...]
            v = "、".join(str(x.get("item", x)) if isinstance(x, dict) else str(x) for x in v)
        facts[k] = str(v)[:400]
    return json.dumps(facts, ensure_ascii=False, indent=1)


def _parse_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError(f"Model did not return JSON: {text[:200]}")
    return json.loads(m.group(0))


def _destination(h: dict, suggested: str) -> str:
    d = (suggested or "").strip()
    if 2 <= len(d) <= 8 and not re.search(r"[\s、。・,()（）!?！？]", d):
        return d
    src = h.get("_source", "")
    if src.startswith("kw:"):
        return src[3:].split()[0]
    pref = h.get("address1", "")
    return pref[:-1] if pref.endswith(("県", "府")) or (pref.endswith("都") and pref != "京都") else pref


def good_hook(hook: str, h: dict, recent_hooks: list[str]) -> bool:
    """Hook must look like the page's own: short, casual ending, no hotel name, not a repeat."""
    return (8 <= len(hook) <= 40
            and hook.rstrip().endswith(("、、", "🔥", "？？", "ちゃう"))
            and not re.search(r"[#＃!！\n]", hook)
            and not NEGATIVE.search(hook)
            and h.get("hotelName", "@@") not in hook
            and hook not in recent_hooks[-30:])


def find_banned(text: str) -> list[str]:
    return [w for w in BANNED if w in text]


def good_feature(f: str) -> bool:
    return 4 <= len(f) <= 20 and not re.search(r"[、。,.!！?？#＃\s「」()（）]", f)


def _has_onsen(h: dict) -> bool:
    return any("温泉" in str(h.get(k) or "") for k in
               ("hotelName", "hotelSpecial", "aboutBath", "bathType", "bathQuality"))


# Captions that make a claim are only used when Rakuten's data backs the claim up.
CONDITIONS = {
    "onsen": _has_onsen,                                                     # 〜この温泉レベチ
    "breakfast": lambda h: float(h.get("breakfastAverage") or 0) >= 4.5,     # 〜朝ごはん一択
    "cheap": lambda h: 0 < int(float(h.get("hotelMinCharge") or 0)) <= 10000,  # コスパ最強
}


def pick_viral(cfg: dict, dest: str, feature: str, recent_kinds: list[str],
               rng: random.Random, h: dict | None = None) -> tuple[str, str] | None:
    """One of the page's proven captions, with the place (and feature) filled in.
    Avoids the captions used in the last few posts. Returns (hook, kind) or None.

    A caption is a string, a list of wordings ("pick either"), or
    {"text": ..., "only_if": "onsen" | "breakfast" | "cheap"}."""
    captions = cfg.get("viral_hooks") or []
    usable = []
    for i, cap in enumerate(captions):
        cond = None
        if isinstance(cap, dict):
            cond, cap = cap.get("only_if"), cap.get("text")
        variants = cap if isinstance(cap, list) else [cap]
        if any("{feature}" in v for v in variants) and not good_feature(feature):
            continue  # e.g. no real "海見ながら露天" style feature for this hotel
        if cond and not (h and CONDITIONS.get(cond, lambda _: False)(h)):
            continue  # e.g. no onsen -> skip "この温泉レベチ"
        usable.append((i, variants))
    if not usable:
        return None
    recent = set(recent_kinds[-min(max(len(usable) - 1, 1), 2):])  # no repeats within 2 posts
    fresh = [u for u in usable if f"viral:{u[0]}" not in recent] or usable
    weights = learn.load_weights()  # captions that get more views are picked more often
    i, variants = rng.choices(fresh, weights=[weights.get(u[0], 1.0) for u in fresh])[0]
    return rng.choice(variants).format(dest=dest, feature=feature), f"viral:{i}"


def write_post(h: dict, cfg: dict, recent_hooks: list[str],
               client: anthropic.Anthropic | None = None,
               rng: random.Random | None = None,
               post_number: int | None = None,
               recent_kinds: list[str] | None = None) -> dict:
    client = client or anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    rng = rng or random.Random()
    prompt = PROMPT.format(
        style=STYLE_EXAMPLE,
        banned="、".join(w for w in BANNED if len(w) > 1),
        max_chars=cfg["max_details_chars"],
        facts=hotel_facts(h),
        recent_hooks=" / ".join(recent_hooks[-8:]) or "なし",
        hook_examples="\n".join(cfg.get("hook_examples") or DEFAULT_EXAMPLES),
    )
    out, extra = None, ""
    for attempt in range(4):
        msg = client.messages.create(
            # Generous limit: newer models may "think" before answering, which uses tokens too.
            model=cfg["model"], max_tokens=4000, system=SYSTEM,
            messages=[{"role": "user", "content": prompt + extra}],
        )
        text = "".join(getattr(b, "text", "") for b in msg.content
                       if getattr(b, "type", "") == "text")
        try:
            cand = _parse_json(text)
            body = cand["body"].strip()
        except (ValueError, KeyError, json.JSONDecodeError):
            kinds = [getattr(b, "type", "?") for b in msg.content]
            print(f"  writer attempt {attempt + 1}: no usable JSON "
                  f"(stop_reason={getattr(msg, 'stop_reason', '?')}, blocks={kinds}); retrying")
            extra = '\n\n必ず {"destination":...,"area":...,"body":...,"hook":...,"feature":...} のJSONだけを出力してください。'
            continue
        out = cand
        bad = find_banned(body)
        too_long = len(body) > cfg["max_details_chars"] + 20
        if not bad and not too_long:
            break
        print(f"  writer attempt {attempt + 1}: rewriting (banned={bad}, length={len(body)})")
        extra = (f"\n\n前回の文章: {body}\n"
                 f"直すこと: " + (f"「{'」「'.join(bad)}」を使わない。" if bad else "")
                 + (f"{cfg['max_details_chars']}文字以内にする。" if too_long else "")
                 + "例文と同じ素っ気ないくらいの言い切りで書き直す。")
    if out is None:
        raise ValueError("Model never returned usable JSON")

    dest = _destination(h, out.get("destination", ""))
    feature = (out.get("feature") or "").strip()
    every = int(cfg.get("ai_hook_every") or 0)  # 5 -> every 5th post is AI-written
    use_ai = every <= 0 or not cfg.get("viral_hooks") or (
        post_number is not None and post_number % every == every - 1)
    if post_number is None and every > 0:
        use_ai = rng.random() < 1 / every

    hook, kind = (out.get("hook") or "").strip(), "ai"
    if not use_ai:
        picked = pick_viral(cfg, dest, feature, recent_kinds or [], rng, h)
        if picked:
            hook, kind = picked
    if kind == "ai" and not good_hook(hook, h, recent_hooks):
        if hook:
            print(f"  hook rejected ({hook!r}); using a viral caption instead")
        picked = pick_viral(cfg, dest, feature, recent_kinds or [], rng, h)
        if picked:
            hook, kind = picked
        else:
            templates = cfg.get("hook_templates") or DEFAULT_HOOKS
            hook, kind = rng.choice(templates).format(dest=dest), "template"
    return {"hook": hook, "hook_kind": kind, "area": out["area"].strip(), "body": out["body"].strip()}


def compose_reply(h: dict, written: dict, body: str | None = None) -> str:
    """Details comment in the page's format: name(area) / body / reviews / link #PR."""
    body = written["body"] if body is None else body
    avg = h.get("reviewAverage")
    cnt = h.get("reviewCount")
    reviews = f"口コミ{float(avg):.2f}({int(cnt)}件)。" if avg and cnt else ""
    return (f"{h['hotelName']}({written['area']})\n"
            f"{body}{reviews}\n"
            f"{h.get('_link') or h['hotelInformationUrl']} #PR")


def shorten(body: str) -> str:
    """Drop the last sentence (used if Threads rejects the reply as too long)."""
    sentences = [s for s in re.split(r"(?<=。)", body) if s]
    return "".join(sentences[:-1]) if len(sentences) > 1 else body[: max(40, len(body) * 2 // 3)]

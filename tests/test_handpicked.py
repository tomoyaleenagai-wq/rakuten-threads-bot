import types
from pathlib import Path

import yaml

from bot import main, upcoming

CFG = yaml.safe_load(Path("config.yaml").read_text())


def resp(final, history=(), text=""):
    return types.SimpleNamespace(url=final, history=[types.SimpleNamespace(url=u) for u in history], text=text)


LINKS = {
    # straight redirect to the hotel page
    "https://a.r10.to/AAA": resp("https://travel.rakuten.co.jp/HOTEL/19894/19894.html?scid=af"),
    # via Rakuten's affiliate redirect with the hotel page URL-encoded in pc=
    "https://a.r10.to/BBB": resp("https://travel.rakuten.co.jp/",
                                 ["https://hb.afl.rakuten.co.jp/hgc/58e8.x/?pc=https%3A%2F%2Ftravel.rakuten.co.jp"
                                  "%2FHOTEL%2F141327%2F141327.html&m=x"]),
    # hotel number as a query parameter, double-encoded
    "https://a.r10.to/CCC": resp("https://hotel.travel.rakuten.co.jp/hinfo/?f_no%253D30888"),
    # page that redirects with JavaScript
    "https://a.r10.to/DDD": resp("https://a.r10.to/DDD", text='location.href="https://travel.rakuten.co.jp/HOTEL/7666/7666.html"'),
    "https://a.r10.to/BAD": resp("https://www.rakuten.co.jp/"),
}
fake_http = types.SimpleNamespace(get=lambda url, **k: LINKS[url])


def test_short_links_resolve_to_hotel_numbers():
    got = {u: upcoming.hotel_no_from_link(u, fake_http) for u in LINKS}
    assert got == {"https://a.r10.to/AAA": 19894, "https://a.r10.to/BBB": 141327,
                   "https://a.r10.to/CCC": 30888, "https://a.r10.to/DDD": 7666, "https://a.r10.to/BAD": None}


class FakeRakuten:
    def details(self, nos):
        return [{"hotelNo": n, "hotelName": f"宿{n}", "reviewAverage": 3.6, "reviewCount": 12,
                 "hotelImageUrl": "img", "hotelInformationUrl": "u"} for n in nos]


def test_linkonly_lines_load_resolve_and_dedupe(tmp_path):
    p = tmp_path / "queue.csv"
    p.write_text("hotelNo,hotel_name,source,hotel_page,short_link\n"
                 ",,you,,https://a.r10.to/AAA\n"
                 ",,you,,https://a.r10.to/BAD\n"
                 "19894,宿19894,kw:x,https://travel.rakuten.co.jp/HOTEL/19894/19894.html,\n"
                 "5,宿5,kw:x,p,\n", encoding="utf-8")
    rows = upcoming.load(p)
    assert len(rows) == 4 and rows[0]["hotelNo"] == "" and rows[0]["short_link"] == "https://a.r10.to/AAA"
    rows = upcoming.resolve(rows, FakeRakuten(), fake_http)
    assert [(r["hotelNo"], r["hotel_name"][:6]) for r in rows] == [
        ("19894", "宿19894"), ("", "(リンク先の"), ("5", "宿5")]  # bot's duplicate of 19894 dropped
    assert rows[0]["hotel_page"].endswith("/HOTEL/19894/19894.html")
    upcoming.save(rows, p)
    assert len(upcoming.load(p)) == 3  # the unrecognised link stays so you can see it


def test_handpicked_first_and_skips_rating_rule(monkeypatch, tmp_path):
    monkeypatch.setattr(upcoming, "QUEUE", tmp_path / "queue.csv")
    upcoming.save([
        {"hotelNo": "5", "hotel_name": "bot pick", "source": "kw:x", "hotel_page": "", "short_link": ""},
        {"hotelNo": "", "hotel_name": "", "source": "you", "hotel_page": "", "short_link": "https://a.r10.to/BBB"},
    ])
    monkeypatch.setattr(upcoming, "hotel_no_from_link", lambda url, http=None: 141327)
    monkeypatch.delenv("DRY_RUN", raising=False)
    h = main.next_from_queue(FakeRakuten(), CFG, upcoming.load())
    assert h["hotelNo"] == 141327 and h["_link"] == "https://a.r10.to/BBB"  # 3.6★ but you chose it
    assert [r["hotelNo"] for r in upcoming.load()] == ["5", "141327"]      # number saved for removal
    # a bot-picked 3.6★ hotel is still dropped by the rating rule
    upcoming.save([{"hotelNo": "5", "hotel_name": "bot pick", "source": "kw:x", "hotel_page": "", "short_link": "https://a.r10.to/x"}])
    assert main.next_from_queue(FakeRakuten(), CFG, upcoming.load()) is None


def test_lines_with_number_but_no_name_get_their_name():
    rows = [{"hotelNo": "40245", "hotel_name": "", "source": "you", "hotel_page": "", "short_link": "https://a.r10.to/x"}]
    rows = upcoming.resolve(rows, FakeRakuten(), fake_http)
    assert rows[0]["hotel_name"] == "宿40245" and rows[0]["hotel_page"].endswith("/HOTEL/40245/40245.html")

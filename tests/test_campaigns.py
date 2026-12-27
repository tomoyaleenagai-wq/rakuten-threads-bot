from datetime import datetime, timedelta, timezone

from bot import campaigns, reposts

JST = timezone(timedelta(hours=9))
CFG = {"campaigns": {"enabled": True, "time": "20:00", "repeat_after_days": 2}}


def row(id, ends, link="https://a.r10.to/x", days="", hooks="A||B"):
    return {"id": id, "ends": ends, "days": days, "hooks": hooks, "details": "d", "short_link": link}


def at(d, h, m=0):
    return datetime(2026, 12, d, h, m, tzinfo=JST)


def test_only_rows_with_links_that_have_not_ended():
    rows = [row("a", "2026-12-28T09:00"), row("b", "2026-12-28T09:00", link=""),
            row("c", "2026-12-20T09:00"), row("d", "2027-01-01T23:00", days="25,26")]
    assert [r["id"] for r in campaigns.active(rows, at(22, 20))] == ["a"]
    assert [r["id"] for r in campaigns.active(rows, at(25, 20))] == ["a", "d"]
    assert campaigns.active(rows, at(28, 10)) == []


def test_one_campaign_post_a_day_in_the_evening():
    assert not campaigns.due_today([], CFG, at(22, 12, 50))
    assert campaigns.due_today([], CFG, at(22, 20, 40))
    done = [{"kind": "campaign", "campaign": "a", "posted_at": at(22, 20, 40).isoformat()}]
    assert not campaigns.due_today(done, CFG, at(22, 22, 40))
    assert campaigns.due_today(done, CFG, at(23, 20, 30))


def test_soonest_ending_first_and_not_two_days_running():
    rows = [row("late", "2027-01-04T09:00"), row("soon", "2026-12-28T09:00")]
    assert campaigns.pick(rows, [], CFG, at(22, 20))["id"] == "soon"
    hist = [{"kind": "campaign", "campaign": "soon", "posted_at": at(22, 20, 40).isoformat()}]
    assert campaigns.pick(rows, hist, CFG, at(23, 20, 30))["id"] == "late"
    assert campaigns.pick(rows, hist, CFG, at(24, 20, 30))["id"] == "soon"


def test_hooks_rotate_and_reply_ends_with_link():
    r = row("a", "2026-12-28T09:00")
    assert campaigns.hook_for(r, []) == "A"
    assert campaigns.hook_for(r, [{"campaign": "a"}]) == "B"
    assert campaigns.reply_for(r).endswith("楽天PR https://a.r10.to/x")


def test_campaign_posts_never_get_reposted(tmp_path):
    p = tmp_path / "insights.csv"
    p.write_text("date,views,likes,replies,reposts,quotes,text,permalink\n"
                 "2026-12-01,9000,0,0,0,0,sale,https://t/1\n2026-12-01,9000,0,0,0,0,hotel,https://t/2\n")
    hist = [{"kind": "campaign", "permalink": "https://t/1"}]
    assert [c["permalink"] for c in reposts.candidates(5000, {}, p, hist)] == ["https://t/2"]


def test_shipped_campaigns_fit_threads_limits():
    for r in campaigns.load():
        assert r["hooks"] and r["details"]
        assert len(campaigns.reply_for({**r, "short_link": "https://a.r10.to/abcdef"})) <= 500


def test_only_every_third_day():
    cfg = {"campaigns": {**CFG["campaigns"], "every_days": 3}}
    hist = [{"kind": "campaign", "campaign": "a", "posted_at": at(22, 20, 40).isoformat()}]
    assert not campaigns.due_today(hist, cfg, at(23, 20, 30))
    assert not campaigns.due_today(hist, cfg, at(24, 20, 30))
    assert campaigns.due_today(hist, cfg, at(25, 20, 30))

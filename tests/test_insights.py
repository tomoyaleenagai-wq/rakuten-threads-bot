import json
import types

import pytest

from bot import insights


class R:
    def __init__(self, d, code=200):
        self._d, self.status_code, self.content = d, code, json.dumps(d).encode()

    def json(self):
        return self._d


def session(views, perm_error=False):
    posts = [{"id": str(i), "text": f"post {i}\nline2", "timestamp": f"2026-11-{i:02d}T10:00:00+0000",
              "permalink": f"https://www.threads.com/@x/post/{i}"} for i in range(1, 6)]

    def get(url, params, timeout):
        if url.endswith("/threads"):
            return R({"data": posts[:3], "paging": {"next": "https://graph/next-page"}})
        if url == "https://graph/next-page":
            return R({"data": posts[3:]})
        mid = url.split("/")[-2]
        if perm_error:
            return R({"error": {"message": "(#10) Application does not have permission"}}, 403)
        v = views[mid]
        # Threads uses either "values" or "total_value"; cover both
        views_entry = ({"name": "views", "values": [{"value": v}]} if int(mid) % 2
                       else {"name": "views", "total_value": {"value": v}})
        return R({"data": [views_entry, {"name": "likes", "values": [{"value": v // 100}]},
                           {"name": "replies", "values": [{"value": 3}]}]})
    return types.SimpleNamespace(get=get)


def test_report_lists_posts_over_threshold_sorted():
    views = {"1": 52000, "2": 900, "3": 10000, "4": 15000, "5": 9999}
    rows, md = insights.report(session(views), "tok", "me", 10000)
    assert len(rows) == 5  # both pages read
    assert [r["views"] for r in rows] == [52000, 15000, 10000, 9999, 900]
    assert "10,000+ views: 3 of 5" in md
    lines = [l for l in md.splitlines() if l.startswith("| 1 ") or l.startswith("| 3 ")]
    assert "52,000" in lines[0] and "post 1 line2" in lines[0] and "/post/1)" in lines[0]
    assert "| 4 |" not in md  # 9,999 not included


def test_permission_error_is_explained():
    with pytest.raises(insights.InsightsError, match="threads_manage_insights"):
        insights.report(session({}, perm_error=True), "tok", "me", 10000)

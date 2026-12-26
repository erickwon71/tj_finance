"""2026-12-26: the daily selectors never pick an inactive (delisted) corp, so purged data does not come back."""
import re

from app.data import collect


class _Session:
    def __init__(self, seen):
        self.seen = seen

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=None):
        self.seen.append(str(sql))
        return self

    def fetchall(self):
        return []


def test_every_selector_excludes_inactive_corps(monkeypatch):
    seen = []
    monkeypatch.setattr(collect, "get_session", lambda: _Session(seen))
    collect.post_stage_pending()
    collect.needs_standardize_corps()
    collect.needs_xbrl_instance_corps()
    n = [len(re.findall(r"c\.is_active = FALSE", q)) for q in seen]
    assert n == [1, 1, 2]                                           # the xbrl selector is a UNION of two

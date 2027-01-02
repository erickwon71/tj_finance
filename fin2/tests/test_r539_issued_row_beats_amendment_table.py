"""R539: an amendment's comparison table without Ⅳ must not win over the full share table below it."""
from fin2.extract.shares import extract_share_counts

_HEAD = "<P>주식의 총수 등</P>"


def _table(*rows):
    return "<TABLE>" + "".join("<TR>" + "".join(f"<TD>{c}</TD>" for c in r) + "</TR>" for r in rows) + "</TABLE>"


_BEFORE = _table(("Ⅱ. 현재까지 발행한 주식의 총수", "48,828,379", "-"))
_FULL = _table(("Ⅱ. 현재까지 발행한 주식의 총수", "53,552,788", "-"), ("Ⅳ. 발행주식의 총수 (Ⅱ-Ⅲ)", "22,258,402", "-"),
               ("Ⅴ. 자기주식수", "543,172", "-"), ("Ⅵ. 유통주식수 (Ⅳ-Ⅴ)", "21,715,230", "-"))


def _extract(tmp_path, body):
    p = tmp_path / "r.xml"
    p.write_text(body, encoding="utf-8")
    return extract_share_counts(p)


def test_full_table_wins(tmp_path):
    found = _extract(tmp_path, _HEAD + _BEFORE + _HEAD + _FULL)
    assert (found["issued"], found["treasury"], found["float"]) == (22_258_402, 543_172, 21_715_230)


def test_fallback_kept_when_no_issued_row(tmp_path):
    found = _extract(tmp_path, _HEAD + _BEFORE)
    assert found["issued"] == 48_828_379 and found["issued_label"] == "현재까지 발행한 주식의 총수"


def test_first_full_table_is_kept(tmp_path):
    later = _table(("Ⅳ. 발행주식의 총수 (Ⅱ-Ⅲ)", "39,044,958", "-"))
    assert _extract(tmp_path, _HEAD + _FULL + later)["issued"] == 22_258_402

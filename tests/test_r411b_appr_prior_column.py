from types import SimpleNamespace

from fin2.extract.report_lines import _is_loadable


def _line(statement, col_index):
    return SimpleNamespace(statement=statement, col_index=col_index)


def test_appr_keeps_current_period_column_only():
    assert _is_loadable(_line("APPR", 0))
    assert _is_loadable(_line("APPR", None))
    assert not _is_loadable(_line("APPR", 1))
    assert not _is_loadable(_line("APPR", 2))


def test_sce_keeps_every_column():
    assert _is_loadable(_line("SCE", 5))

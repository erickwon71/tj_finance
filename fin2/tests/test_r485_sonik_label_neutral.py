"""R485 - a '…손익(손실)' label is sign-neutral: its printed value is not negated."""
import pytest

from fin2.layer3 import combine


@pytest.mark.parametrize("label", ["당기순손익(손실)", "법인세비용차감전순손익(손실)", "반기순 손 익 (손실)"])
def test_sonik_label_keeps_the_printed_sign(label):
    assert combine._loss_signed("is.net_income", label, 100) == 100
    assert combine._loss_signed("is.net_income", label, -100) == -100


def test_loss_only_label_is_still_negated():
    assert combine._loss_signed("is.net_income", "당기순손실", 100) == -100


def test_switch_off(monkeypatch):
    monkeypatch.setattr(combine, "_R485_SONIK_NEUTRAL", False)
    assert combine._loss_signed("is.net_income", "당기순손익(손실)", 100) == -100

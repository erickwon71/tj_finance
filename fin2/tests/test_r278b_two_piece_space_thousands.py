"""R278-b: two-piece space-grouped thousands ('8 620') read as one number, FY2014+ only, identical pieces excluded."""
import parser.common.amount_normalizer as an


def test_r278b_off_outside_scope():
    assert an.parse_amount("8 620") is None


def test_r278b_reads_two_pieces_in_fy2014_plus():
    with an.r278b_scope(2014):
        assert an.parse_amount("8 620") == 8620
        assert an.parse_amount("148 666") == 148666
        assert an.parse_amount("300 000") == 300000
    assert an.parse_amount("8 620") is None   # scope restored


def test_r278b_not_before_fy2014():
    with an.r278b_scope(2013):
        assert an.parse_amount("8 620") is None


def test_r278b_identical_pieces_are_two_values():
    with an.r278b_scope(2020):
        assert an.parse_amount("137 137") == 137   # R1 reads the repeated value once, as before
        assert an.parse_amount("480 480") == 480


def test_r278b_unchanged_shapes():
    with an.r278b_scope(2020):
        assert an.parse_amount("1 000") == 1000          # 1 + 000: pieces differ, 3-digit tail
        assert an.parse_amount("0 000") is None          # leading zero is not a thousands group
        assert an.parse_amount("12 34") is None          # tail not 3 digits
        assert an.parse_amount("860 400 551") == 860400551   # R278 three pieces still works
        assert an.parse_amount("723,570,750 723,570,750") == 723570750   # R1 unchanged


def test_r278b_switch_off():
    an._R278B_TWO_PIECE_SPACE_THOUSANDS = False
    try:
        with an.r278b_scope(2020):
            assert an.parse_amount("8 620") is None
    finally:
        an._R278B_TWO_PIECE_SPACE_THOUSANDS = True


def test_r278b_scope_restores_on_error():
    try:
        with an.r278b_scope(2020):
            raise RuntimeError("x")
    except RuntimeError:
        pass
    assert an.parse_amount("8 620") is None

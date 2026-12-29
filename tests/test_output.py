"""Text for the terminal: numbers, control characters, tables and listings."""

from decimal import Decimal

import pytest

from inventree_cli import output
from inventree_cli.output import kv, no_change, plain, printable, quantity, table


@pytest.mark.parametrize("value, text", [
    (10.0, "10"), (0.3, "0.3"), (2.5, "2.5"), (7, "7"), (0, "0"), (0.0, "0"),
    (1234567.0, "1234567"), (1000000.0, "1000000"), (12345.678, "12345.678"),
    (100000.5, "100000.5"), (999999.5, "999999.5"), (0.00001, "0.00001"),
    (1234567890.12345, "1234567890.12345"), (1e20, "100000000000000000000"),
    (-3.25, "-3.25"),
    ("5.00000", "5"), ("12.50000", "12.5"), (Decimal("1E+3"), "1000"),
])
def test_a_quantity_is_shown_in_full_with_no_exponent_and_no_trailing_zeros(value, text):
    assert quantity(value) == text


@pytest.mark.parametrize("value, text", [
    (0.1 + 0.2, "0.3"), (1.1 * 3, "3.3"), (1 / 3, "0.33333"), (2 / 3, "0.66667"),
    (0.000004, "0"), (0.000006, "0.00001"), (-0.000004, "0"), (-0.0, "0"),
    # A tie goes to the even digit, as the server's own rounding does.
    (Decimal("0.000015"), "0.00002"), (Decimal("0.000025"), "0.00002"),
])
def test_a_quantity_is_rounded_to_the_five_decimal_places_the_server_holds(value, text):
    assert quantity(value) == text


@pytest.mark.parametrize("value, text", [
    (10.0, "10"), (0.3, "0.3"), (7, "7"), (0, "0"), (-0.0, "0"), (-3.25, "-3.25"),
    (1234567.0, "1234567"), (12345.678, "12345.678"), (999999.5, "999999.5"),
    (123456.78, "123456.78"), (0.001234, "0.001234"), (0.000001, "0.000001"),
    (1234567890123.123456, "1234567890123.1235"), (1e16, "10000000000000000"),
    (1.5e-7, "0.00000015"), (10 ** 20, "100000000000000000000"),
    ("1.500000", "1.5"), ("100", "100"), (Decimal("12.345678"), "12.345678"),
    (Decimal("1E+3"), "1000"),
])
def test_a_plain_number_is_neither_rounded_nor_given_an_exponent(value, text):
    assert plain(value) == text


def test_a_plain_number_keeps_what_a_quantity_would_round_away():
    assert (plain(0.001234), quantity(0.001234)) == ("0.001234", "0.00123")
    assert (plain(0.1 + 0.2), quantity(0.1 + 0.2)) == ("0.30000000000000004", "0.3")


@pytest.mark.parametrize("render", [quantity, plain])
@pytest.mark.parametrize("value, error, message", [
    (None, TypeError, "not a number: None"),
    ([1], TypeError, "not a number: [1]"),
    ("ten", ValueError, "not a number: 'ten'"),
    ("", ValueError, "not a number: ''"),
])
def test_what_is_not_a_number_is_not_rendered_as_one(render, value, error, message):
    with pytest.raises(error) as e:
        render(value)
    assert str(e.value) == message


@pytest.mark.parametrize("render", [quantity, plain])
def test_a_float_that_is_no_quantity_is_still_shown(render):
    """`--quantity nan` parses; the line that reports it must not be a traceback."""
    assert [render(float(x)) for x in ("nan", "inf", "-inf")] == ["nan", "inf", "-inf"]


@pytest.mark.parametrize("text, shown", [
    ("Widget, 10 mm", "Widget, 10 mm"),
    ("first line\nsecond\tcolumn", "first line\nsecond\tcolumn"),
    ("Größe 5 µm ±1 … 測試", "Größe 5 µm ±1 … 測試"),
    ("C:\\parts\\x1b", "C:\\parts\\x1b"),
    ("", ""),
    ("red \x1b[31malert\x1b[0m", "red \\x1b[31malert\\x1b[0m"),
    ("gone\r\x1b[2Kapplied: pk 12", "gone\\r\\x1b[2Kapplied: pk 12"),
    ("a\x00b\x07c\x08d\x0be\x0cf\x1fg", "a\\x00b\\x07c\\x08d\\x0be\\x0cf\\x1fg"),
    ("del\x7f nel\x85 csi\x9b end\x9f", "del\\x7f nel\\x85 csi\\x9b end\\x9f"),
    ("one\u2028two\u2029three", "one\\u2028two\\u2029three"),
    ("\xa0 is a space, \xad a hyphen", "\xa0 is a space, \xad a hyphen"),
])
def test_control_characters_are_shown_as_escapes(text, shown):
    assert printable(text) == shown


def test_text_made_printable_once_is_unchanged_by_a_second_pass():
    once = printable("a\x1bb\rc\u2028d")
    assert (once, printable(once)) == ("a\\x1bb\\rc\\u2028d", "a\\x1bb\\rc\\u2028d")


def test_no_change_is_reported_in_one_wording(capsys):
    no_change("SO-0009 already reads as given")
    assert capsys.readouterr().out == "no change: SO-0009 already reads as given\n"


def test_no_change_shows_a_control_character_in_a_record_name_as_an_escape(capsys):
    no_change("Widget\x1b[2K is already on hold")
    assert capsys.readouterr().out == "no change: Widget\\x1b[2K is already on hold\n"


ROWS = [{"pk": 1, "name": "Wire", "quantity": 1234567.0, "price": 0.001234, "active": True},
        {"pk": 22, "name": "Cable, 3 core", "quantity": 12345.678, "price": 123456.78,
         "active": False},
        {"pk": 333, "name": None, "quantity": 2.0, "price": None, "active": None}]
COLUMNS = [("pk", "pk", 6), ("name", "name", 10), ("qty", "quantity"), ("price", "price"),
           ("active", "active")]


def test_a_table_shows_each_number_in_full(capsys):
    table(ROWS, COLUMNS)
    assert capsys.readouterr().out == ("pk   name        qty        price      active\n"
                                       "1    Wire        1234567    0.001234   yes\n"
                                       "22   Cable, 3 …  12345.678  123456.78  no\n"
                                       "333              2\n")


def test_a_wide_table_cuts_nothing(capsys):
    table(ROWS[1:2], COLUMNS, wide=True)
    assert capsys.readouterr().out == ("pk  name           qty        price      active\n"
                                       "22  Cable, 3 core  12345.678  123456.78  no\n")


def test_no_line_of_a_table_ends_in_blanks(capsys):
    table([{"pk": 1, "note": "ok"}, {"pk": 2, "note": None}],
          [("pk", "pk"), ("a longer heading", "note")])
    assert capsys.readouterr().out == ("pk  a longer heading\n"
                                       "1   ok\n"
                                       "2\n")
    table([{"pk": 1, "note": "a note longer than its heading"}],
          [("pk", "pk"), ("note", "note")])
    assert capsys.readouterr().out == ("pk  note\n"
                                       "1   a note longer than its heading\n")


def test_an_empty_table_says_so(capsys):
    table([], COLUMNS)
    assert capsys.readouterr().out == "(none)\n"


def test_a_cell_stays_on_its_line_and_shows_control_characters_as_escapes(capsys):
    table([{"pk": 1, "name": "Widget\napplied: pk 12"},
           {"pk": 2, "name": "gone\r\x1b[2Kok\u2028next"}],
          [("pk", "pk"), ("name", "name")], wide=True)
    assert capsys.readouterr().out == ("pk  name\n"
                                       "1   Widget applied: pk 12\n"
                                       "2   gone\\r\\x1b[2Kok\\u2028next\n")


def test_a_listing_shows_numbers_in_full_and_control_characters_as_escapes(capsys):
    kv({"pk": 1, "quantity": 1234567.0, "price": 0.001234, "name": "Wire\x1b[1A\nsecond",
        "active": True, "batch": None},
       [("pk", "pk"), ("quantity", "quantity"), ("unit price", "price"), ("name", "name"),
        ("active", "active"), ("batch", "batch"),
        ("doubled", lambda r: r["quantity"] * 2)])
    assert capsys.readouterr().out == ("pk          1\n"
                                       "quantity    1234567\n"
                                       "unit price  0.001234\n"
                                       "name        Wire\\x1b[1A second\n"
                                       "active      yes\n"
                                       "batch       \n"
                                       "doubled     2469134\n")


def test_a_change_is_shown_field_by_field_as_old_and_new(capsys):
    output.changes({"description": "old", "priority": 0, "target_date": None},
                   {"description": "new", "priority": 2, "target_date": "2003-07-02",
                    "link": "https://inventree.example/x"})
    assert capsys.readouterr().out == (
        "description: 'old' -> 'new'\n"
        "priority: 0 -> 2\n"
        "target_date: None -> '2003-07-02'\n"
        "link: None -> 'https://inventree.example/x'\n")


def test_a_change_shows_a_control_character_as_an_escape(capsys):
    output.changes({"title": "old\x1b[2J"}, {"title": "new\u2028line"})
    assert capsys.readouterr().out == "title: 'old\\x1b[2J' -> 'new\\u2028line'\n"


# -- stdout under --json ------------------------------------------------------

def test_what_a_command_prints_is_held_until_it_is_known_to_write(monkeypatch, capsys):
    held = output.Held()
    monkeypatch.setattr("sys.stdout", held)
    print("description: 'x' -> 'y'")
    assert capsys.readouterr() == ("", "")
    output.writing()
    assert capsys.readouterr() == ("", "description: 'x' -> 'y'\n")
    print("request: PATCH part/401/")
    assert capsys.readouterr() == ("", "request: PATCH part/401/\n")
    assert held.taken() == ""


def test_what_a_read_prints_stays_held(monkeypatch, capsys):
    held = output.Held()
    monkeypatch.setattr("sys.stdout", held)
    output.emit_json({"pk": 401})
    assert (held.json, held.writes) == (True, False)
    assert held.taken() == '{\n  "pk": 401\n}\n'
    assert held.taken() == ""
    assert capsys.readouterr() == ("", "")


def test_no_change_marks_the_command_as_one_that_writes(monkeypatch, capsys):
    held = output.Held()
    monkeypatch.setattr("sys.stdout", held)
    no_change("part 401 already reads as given")
    assert (held.writes, held.unchanged, held.json) == (True, True, False)
    assert capsys.readouterr() == ("", "no change: part 401 already reads as given\n")


def test_without_json_text_goes_to_stdout_at_once(capsys):
    output.writing()
    no_change("part 401 already reads as given")
    assert capsys.readouterr() == ("no change: part 401 already reads as given\n", "")


def test_a_message_about_a_request_that_has_gone_outlives_its_reader(monkeypatch, capsys):
    output.tell("warning: the server stored batch as 'B\x1b[2J', not 'B7'")
    assert capsys.readouterr() == (
        "", "warning: the server stored batch as 'B\\x1b[2J', not 'B7'\n")

    class Gone:
        def write(self, text):
            raise BrokenPipeError(32, "Broken pipe")
    monkeypatch.setattr("sys.stderr", Gone())
    output.tell("interrupted")
    monkeypatch.setattr("sys.stderr", None)
    output.tell("interrupted")
    assert capsys.readouterr() == ("", "")

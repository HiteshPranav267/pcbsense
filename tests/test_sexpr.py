import pytest

from pcbsense.parser.sexpr import Quoted, SExprError, child, number, parse, value


def test_nested_lists():
    assert parse('(a (b 1.5) (c "x y"))') == ["a", ["b", "1.5"], ["c", "x y"]]


def test_quotes_are_remembered():
    node = parse('(net 1 "1")')
    assert not isinstance(node[1], Quoted)
    assert isinstance(node[2], Quoted)


def test_escapes_and_brackets_inside_quotes():
    assert parse(r'(t "a \"b\" (c) \\ \n")')[1] == 'a "b" (c) \\ \n'


def test_deep_nesting_does_not_hit_the_recursion_limit():
    assert parse("(a " * 5000 + ")" * 5000)[0] == "a"


@pytest.mark.parametrize("text", ["", "   ", "hello", "(a (b)", "(a))", "(a) (b)", '(a "open)'])
def test_broken_text_is_an_error(text):
    with pytest.raises(SExprError):
        parse(text)


def test_lookups():
    node = parse("(via (size 0.8) (drill oval) (net))")
    assert number(node, "size") == 0.8
    assert number(node, "drill") is None
    assert value(node, "net") is None
    assert child(node, "missing") is None

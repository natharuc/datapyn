"""Tests for the delimiter of the shared parameters."""

import pytest

from src.core.parameter_settings import (
    get_shared_parameter_delimiter,
    get_shared_parameter_delimiter_tokens,
    parse_delimiter_template,
    use_shared_parameter_delimiter,
)


VARIABLE = "DATAPYN_SHARED_PARAMETER_DELIMITER"


def test_default_is_double_brace(monkeypatch):
    monkeypatch.delenv(VARIABLE, raising=False)
    assert get_shared_parameter_delimiter() == "{{name}}"
    assert get_shared_parameter_delimiter_tokens() == ("{{", "}}")


@pytest.mark.parametrize(
    ("stored", "template", "tokens"),
    [
        ("::name::", "::name::", ("::", "::")),
        ("{name}", "{name}", ("{", "}")),
        ("$name$", "$name$", ("$", "$")),
        # The old version kept the name of a preset.
        ("double_colon", "::name::", ("::", "::")),
        ("bogus", "bogus", ("{{", "}}")),
        ("", "{{name}}", ("{{", "}}")),
    ],
)


def test_delimiter_of_the_process(monkeypatch, stored, template, tokens):
    monkeypatch.setenv(VARIABLE, stored)
    assert get_shared_parameter_delimiter() == template
    assert get_shared_parameter_delimiter_tokens() == tokens


def test_a_request_chooses_its_own_delimiter(monkeypatch):
    monkeypatch.setenv(VARIABLE, "{{name}}")
    with use_shared_parameter_delimiter("single_brace"):
        assert get_shared_parameter_delimiter_tokens() == ("{", "}")
    assert get_shared_parameter_delimiter_tokens() == ("{{", "}}")
    with pytest.raises(ValueError), use_shared_parameter_delimiter("bogus"):
        pass


def test_parse_delimiter_template():
    assert parse_delimiter_template("{{name}}") == ("{{", "}}")
    assert parse_delimiter_template("{name}") == ("{", "}")
    assert parse_delimiter_template("::name::") == ("::", "::")
    assert parse_delimiter_template("name") is None
    assert parse_delimiter_template("{{name") is None
    assert parse_delimiter_template("{{name}}{{name}}") is None

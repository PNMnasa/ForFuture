from dova.shared.json_utils import (
    as_bool,
    as_dict,
    as_int,
    as_list,
    as_str,
    load_object,
    loads_list,
    loads_object,
)


def test_as_dict_keeps_objects_and_drops_everything_else() -> None:
    assert as_dict({"k": 1}) == {"k": 1}
    assert as_dict([1, 2]) == {}
    assert as_dict("obj") == {}
    assert as_dict(None) == {}
    assert as_dict(3) == {}


def test_as_list_keeps_arrays_and_drops_everything_else() -> None:
    assert as_list([1, "a"]) == [1, "a"]
    assert as_list([]) == []
    assert as_list({"k": 1}) == []
    assert as_list("text") == []
    assert as_list(None) == []


def test_as_str_coerces_with_default_for_none() -> None:
    assert as_str("v") == "v"
    assert as_str(None) == ""
    assert as_str(None, default="fallback") == "fallback"
    assert as_str(7) == "7"
    assert as_str(1.5) == "1.5"


def test_as_int_rejects_bools_and_non_numerics() -> None:
    assert as_int(3) == 3
    assert as_int(-2) == -2
    assert as_int(3.9) == 3
    assert as_int(True, default=5) == 5
    assert as_int(False, default=5) == 5
    assert as_int("12", default=2) == 2
    assert as_int(None) == 0
    assert as_int(None, default=9) == 9


def test_as_bool_passes_bools_through_and_coerces_otherwise() -> None:
    assert as_bool(True) is True
    assert as_bool(False) is False
    assert as_bool(None) is False
    assert as_bool(None, default=True) is True
    assert as_bool(0) is False
    assert as_bool(1) is True
    assert as_bool("x") is True
    assert as_bool("") is False


def test_loads_object_parses_documents_and_rejects_non_objects() -> None:
    assert loads_object('{"k": 1, "nested": {"a": 2}}') == {"k": 1, "nested": {"a": 2}}
    assert loads_object(b'{"k": 1}') == {"k": 1}
    assert loads_object("[1, 2]") == {}
    assert loads_object('"text"') == {}
    assert loads_object("3") == {}


def test_loads_list_parses_arrays_and_rejects_non_arrays() -> None:
    assert loads_list('[1, "a", null]') == [1, "a", None]
    assert loads_list(b"[]") == []
    assert loads_list('{"k": 1}') == []
    assert loads_list("3") == []


class _FakeJsonFile:
    """Structural match for json.load's file argument (read() with loose args)."""

    def __init__(self, payload: str | bytes) -> None:
        self._payload = payload

    def read(self, *_args: object, **_kwargs: object) -> str | bytes:
        return self._payload


def test_load_object_reads_file_objects() -> None:
    assert load_object(_FakeJsonFile('{"k": "v"}')) == {"k": "v"}
    assert load_object(_FakeJsonFile("[1, 2]")) == {}
    assert load_object(_FakeJsonFile(b'{"k": 2}')) == {"k": 2}

from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field
import pytest

from nonebot.compat import LegacyUnionField
from nonebot.config import DOTENV_TYPE, BaseSettings, SettingsConfig, SettingsError


class Simple(BaseModel):
    a: int = 0
    b: int = 0
    c: dict = {}
    complex: list = []


class Example(BaseSettings):
    if TYPE_CHECKING:
        _env_file: DOTENV_TYPE | None = ".env", ".env.example"
        _env_nested_delimiter: str | None = "__"

    model_config = SettingsConfig(
        env_file=(".env", ".env.example"), env_nested_delimiter="__"
    )

    simple: str = ""
    int_str: int | str = LegacyUnionField(default="")
    complex: list[int] = Field(default=[1])
    complex_none: list[int] | None = None
    complex_union: int | list[int] = 1
    nested: Simple = Simple()
    nested_inner: Simple = Simple()
    aliased_simple: str = Field(default="", alias="alias_simple")


class ExampleWithoutDelimiter(Example):
    model_config = SettingsConfig(env_nested_delimiter=None)


def test_config_no_env():
    config = Example(_env_file=None)
    assert config.simple == ""
    with pytest.raises(AttributeError):
        config.common_config


def test_config_with_env():
    config = Example(_env_file=(".env", ".env.example"))
    assert config.simple == "simple"

    assert config.int_str == 123

    assert config.complex == [1, 2, 3]

    assert config.complex_none is None

    assert config.complex_union == [1, 2, 3]

    assert config.nested.a == 1
    assert config.nested.b == 2
    assert config.nested.c == {"c": "3"}
    assert config.nested.complex == [1, 2, 3]
    with pytest.raises(AttributeError):
        config.nested__b
    with pytest.raises(AttributeError):
        config.nested__c__c
    with pytest.raises(AttributeError):
        config.nested__complex

    assert config.nested_inner.a == 1
    assert config.nested_inner.b == 2
    with pytest.raises(AttributeError):
        config.nested_inner__a
    with pytest.raises(AttributeError):
        config.nested_inner__b

    assert config.aliased_simple == "aliased_simple"

    assert config.common_config == "common"

    assert config.other_simple == "simple"

    assert config.other_nested == {"a": 1, "b": 2}
    with pytest.raises(AttributeError):
        config.other_nested__b

    assert config.other_nested_inner == {"a": 1, "b": 2}
    with pytest.raises(AttributeError):
        config.other_nested_inner__a
    with pytest.raises(AttributeError):
        config.other_nested_inner__b


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ('CUSTOM={"a": 1, "b": 1}\nCUSTOM__B=2\nCUSTOM__C__D=3\n', None),
        ('CUSTOM__B=2\nCUSTOM={"a": 1, "b": 1}\nCUSTOM__C__D=3\n', None),
        ('CUSTOM__B=2\nCUSTOM__C__D=3\nCUSTOM={"a": 1, "b": 1}\n', None),
        ("CUSTOM=text\nCUSTOM__B=2\n", "text"),
        ("CUSTOM__B=2\nCUSTOM=text\n", "text"),
    ],
)
def test_config_custom_nested_order(tmp_path: Path, content: str, expected: str | None):
    env_file = tmp_path / ".env"
    env_file.write_text(content, encoding="utf-8")

    config = Example(_env_file=env_file)
    assert config.custom == (expected or {"a": 1, "b": 2, "c": {"d": 3}})


def test_config_error_env():
    with pytest.MonkeyPatch().context() as m:
        m.setenv("COMPLEX", "not json")

        with pytest.raises(SettingsError):
            Example(_env_file=(".env", ".env.example"))


def test_config_without_delimiter():
    config = ExampleWithoutDelimiter()
    assert config.nested.a == 1
    assert config.nested.b == 0
    assert config.nested__b == 2
    assert config.nested.c == {}
    assert config.nested__c__c == 3
    assert config.nested.complex == []
    assert config.nested__complex == [1, 2, 3]

    assert config.nested_inner.a == 0
    assert config.nested_inner.b == 0

    assert config.other_nested == {"a": 1}
    assert config.other_nested__b == 2

    with pytest.raises(AttributeError):
        config.other_nested_inner
    assert config.other_nested_inner__a == 1
    assert config.other_nested_inner__b == 2

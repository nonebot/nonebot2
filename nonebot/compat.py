"""本模块提供 NoneBot 的 Pydantic 辅助函数与类型。

保留原版本兼容层的公开接口，供插件和适配器使用。

FrontMatter:
    mdx:
        format: md
    sidebar_position: 16
    description: nonebot.compat 模块
"""

from collections.abc import Callable, Generator
from dataclasses import dataclass, is_dataclass
from functools import cached_property, wraps
from typing import (
    TYPE_CHECKING,
    Annotated,
    Any,
    ParamSpec,
    Protocol,
    Self,
    TypeAlias,
    TypeVar,
    cast,
    get_args,
    get_origin,
)
from typing_extensions import is_typeddict

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    GetCoreSchemaHandler,
    TypeAdapter,
    field_validator,
    model_validator,
)
from pydantic._internal._repr import display_as_type
from pydantic.fields import FieldInfo as BaseFieldInfo
from pydantic_core import (
    CoreSchema,
    PydanticUndefined,
    PydanticUndefinedType,
    core_schema,
)

from nonebot.typing import origin_is_annotated

T = TypeVar("T")
P = ParamSpec("P")

PYDANTIC_V2 = True
"""Pydantic v2 is required. Retained for downstream compatibility."""

if TYPE_CHECKING:

    class _CustomValidationClass(Protocol):
        @classmethod
        def __get_validators__(cls) -> Generator[Callable[..., Any], None, None]: ...

    CVC = TypeVar("CVC", bound=_CustomValidationClass)


ModelDumpIncEx: TypeAlias = (
    set[int]
    | set[str]
    | dict[int, "ModelDumpIncEx"]
    | dict[str, "ModelDumpIncEx"]
    | None
)
"""Include/exclude specification for model serialization."""


__all__ = (
    "DEFAULT_CONFIG",
    "PYDANTIC_V2",
    "ConfigDict",
    "FieldInfo",
    "LegacyUnionField",
    "ModelField",
    "PydanticUndefined",
    "PydanticUndefinedType",
    "Required",
    "TypeAdapter",
    "custom_validation",
    "field_validator",
    "model_config",
    "model_dump",
    "model_fields",
    "model_validator",
    "type_validate_json",
    "type_validate_python",
)

__autodoc__ = {
    "PydanticUndefined": "Pydantic Undefined object",
    "PydanticUndefinedType": "Pydantic Undefined type",
}


Required = Ellipsis
"""Marker for a required field."""

DEFAULT_CONFIG = ConfigDict(extra="allow", arbitrary_types_allowed=True)
"""Default config for validations"""


def _get_legacy_union_field(func: Callable[P, T]) -> Callable[P, T]:
    @wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> T:
        kwargs["union_mode"] = "left_to_right"
        return func(*args, **kwargs)

    return wrapper


LegacyUnionField = _get_legacy_union_field(Field)
LegacyUnionField.__doc__ = "Mark field to use legacy left to right union mode"


class FieldInfo(BaseFieldInfo):  # pyright: ignore[reportGeneralTypeIssues]
    """Field metadata with support for NoneBot's dependency parameters."""

    # make default can be positional argument
    def __init__(self, default: Any = PydanticUndefined, **kwargs: Any) -> None:
        super().__init__(default=default, **kwargs)

    @property
    def extra(self) -> dict[str, Any]:
        """Extra data that is not part of the standard pydantic fields."""
        # extract extra data from attributes set except used slots
        # we need to call super in advance due to
        # comprehension not inlined in cpython < 3.12
        # https://peps.python.org/pep-0709/
        slots = super().__slots__
        return {k: v for k, v in self._attributes_set.items() if k not in slots}

    @classmethod
    def _inherit_construct(
        cls, field_info: BaseFieldInfo | None = None, **kwargs: Any
    ) -> Self:
        init_kwargs = {}
        if field_info:
            init_kwargs.update(field_info._attributes_set)
        init_kwargs.update(kwargs)

        instance = cls(**init_kwargs)
        if field_info:
            instance.metadata = field_info.metadata
        return instance


@dataclass
class ModelField:
    """A field and its validator for dependency injection and configuration."""

    name: str
    """The name of the field."""
    annotation: Any
    """The annotation of the field."""
    field_info: FieldInfo
    """The FieldInfo of the field."""

    @classmethod
    def construct(
        cls, name: str, annotation: Any, field_info: FieldInfo | None = None
    ) -> Self:
        """Construct a ModelField from given infos."""
        return cls(name, annotation, field_info or FieldInfo())

    def __hash__(self) -> int:
        # Each ModelField is unique for our purposes,
        # to allow store them in a set.
        return id(self)

    @cached_property
    def type_adapter(self) -> TypeAdapter:
        """TypeAdapter of the field.

        Cache the TypeAdapter to avoid creating it multiple times.
        Pydantic v2 uses too much cpu time to create TypeAdapter.

        See: https://github.com/pydantic/pydantic/issues/9834
        """
        # The annotation is only known at runtime, so `Annotated[...]` here is
        # a runtime type form rather than a static type expression.
        annotated_type: Any = Annotated[self.annotation, self.field_info]
        return TypeAdapter(
            annotated_type,
            config=None if self._annotation_has_config() else DEFAULT_CONFIG,
        )

    def _annotation_has_config(self) -> bool:
        """Check if the annotation has config.

        TypeAdapter raise error when annotation has config
        and given config is not None.
        """
        type_is_annotated = origin_is_annotated(get_origin(self.annotation))
        inner_type = (
            get_args(self.annotation)[0] if type_is_annotated else self.annotation
        )
        try:
            return (
                issubclass(inner_type, BaseModel)
                or is_dataclass(inner_type)
                or is_typeddict(inner_type)
            )
        except TypeError:
            return False

    def get_default(self) -> Any:
        """Get the default value of the field."""
        return self.field_info.get_default(call_default_factory=True)

    def _type_display(self):
        """Get the display of the type of the field."""
        return display_as_type(self.annotation)

    def validate_value(self, value: Any) -> Any:
        """Validate the value pass to the field."""
        return self.type_adapter.validate_python(value)


def model_fields(model: type[BaseModel]) -> list[ModelField]:
    """Get field list of a model."""

    return [
        ModelField(
            name=name,
            annotation=field_info.rebuild_annotation(),
            field_info=FieldInfo._inherit_construct(field_info),
        )
        for name, field_info in model.model_fields.items()
    ]


def model_config(model: type[BaseModel]) -> Any:
    """Get config of a model."""
    return model.model_config


def model_dump(
    model: BaseModel,
    include: ModelDumpIncEx = None,
    exclude: ModelDumpIncEx = None,
    by_alias: bool = False,
    exclude_unset: bool = False,
    exclude_defaults: bool = False,
    exclude_none: bool = False,
) -> dict[str, Any]:
    return model.model_dump(
        # Nested types cannot be inferred correctly
        include=cast(Any, include),
        exclude=cast(Any, exclude),
        by_alias=by_alias,
        exclude_unset=exclude_unset,
        exclude_defaults=exclude_defaults,
        exclude_none=exclude_none,
    )


def type_validate_python(type_: type[T], data: Any) -> T:
    """Validate data with given type."""
    return TypeAdapter(type_).validate_python(data)


def type_validate_json(type_: type[T], data: str | bytes) -> T:
    """Validate JSON with given type."""
    return TypeAdapter(type_).validate_json(data)


def __get_pydantic_core_schema__(
    cls: type["_CustomValidationClass"],
    source_type: Any,
    handler: GetCoreSchemaHandler,
) -> CoreSchema:
    validators = list(cls.__get_validators__())
    if len(validators) == 1:
        return core_schema.no_info_plain_validator_function(validators[0])
    return core_schema.chain_schema(
        [core_schema.no_info_plain_validator_function(func) for func in validators]
    )


def custom_validation(class_: type["CVC"]) -> type["CVC"]:
    """Adapt a ``__get_validators__`` generator to Pydantic's core schema."""

    setattr(
        class_,
        "__get_pydantic_core_schema__",
        classmethod(__get_pydantic_core_schema__),
    )
    return class_

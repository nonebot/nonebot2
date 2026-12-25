---
mdx:
    format: md
sidebar_position: 16
description: nonebot.compat 模块
---

# nonebot.compat

本模块提供 NoneBot 的 Pydantic 辅助函数与类型。

保留原版本兼容层的公开接口，供插件和适配器使用。

## _library-attr_ `PydanticUndefined` {#PydanticUndefined}

- **说明:** Pydantic Undefined object

## _library-attr_ `PydanticUndefinedType` {#PydanticUndefinedType}

- **说明:** Pydantic Undefined type

## _var_ `PYDANTIC_V2` {#PYDANTIC-V2}

- **类型:** untyped

- **说明:** Pydantic v2 is required. Retained for downstream compatibility.

## _var_ `ModelDumpIncEx` {#ModelDumpIncEx}

- **类型:** set[int] | set[str] | dict[int, [ModelDumpIncEx](#ModelDumpIncEx)] | dict[str, [ModelDumpIncEx](#ModelDumpIncEx)] | None

- **说明:** Include/exclude specification for model serialization.

## _var_ `Required` {#Required}

- **类型:** untyped

- **说明:** Marker for a required field.

## _var_ `DEFAULT_CONFIG` {#DEFAULT-CONFIG}

- **类型:** untyped

- **说明:** Default config for validations

## _def_ `LegacyUnionField(<auto>)` {#LegacyUnionField}

- **说明:** Mark field to use legacy left to right union mode

- **参数**

  auto

- **返回**

  - untyped

## _class_ `FieldInfo(default=PydanticUndefined, **kwargs)` {#FieldInfo}

- **说明:** Field metadata with support for NoneBot's dependency parameters.

- **参数**

  - `default` (Any)

  - `**kwargs` (Any)

### _property_ `extra` {#FieldInfo-extra}

- **类型:** dict[str, Any]

- **说明:** Extra data that is not part of the standard pydantic fields.

## _class_ `ModelField(name, annotation, field_info)` {#ModelField}

- **说明:** A field and its validator for dependency injection and configuration.

- **参数**

  - `name` (str)

  - `annotation` (Any)

  - `field_info` (FieldInfo)

### _instance-var_ `name` {#ModelField-name}

- **类型:** str

- **说明:** The name of the field.

### _instance-var_ `annotation` {#ModelField-annotation}

- **类型:** Any

- **说明:** The annotation of the field.

### _instance-var_ `field_info` {#ModelField-field-info}

- **类型:** FieldInfo

- **说明:** The FieldInfo of the field.

### _classmethod_ `construct(name, annotation, field_info=None)` {#ModelField-construct}

- **说明:** Construct a ModelField from given infos.

- **参数**

  - `name` (str)

  - `annotation` (Any)

  - `field_info` (FieldInfo | None)

- **返回**

  - Self

### _method_ `get_default()` {#ModelField-get-default}

- **说明:** Get the default value of the field.

- **参数**

  empty

- **返回**

  - Any

### _method_ `validate_value(value)` {#ModelField-validate-value}

- **说明:** Validate the value pass to the field.

- **参数**

  - `value` (Any)

- **返回**

  - Any

## _def_ `model_fields(model)` {#model-fields}

- **说明:** Get field list of a model.

- **参数**

  - `model` (type[BaseModel])

- **返回**

  - list[ModelField]

## _def_ `model_config(model)` {#model-config}

- **说明:** Get config of a model.

- **参数**

  - `model` (type[BaseModel])

- **返回**

  - Any

## _def_ `model_dump(model, include=None, exclude=None, by_alias=False, exclude_unset=False, exclude_defaults=False, exclude_none=False)` {#model-dump}



- **参数**

  - `model` (BaseModel)

  - `include` ([ModelDumpIncEx](#ModelDumpIncEx))

  - `exclude` ([ModelDumpIncEx](#ModelDumpIncEx))

  - `by_alias` (bool)

  - `exclude_unset` (bool)

  - `exclude_defaults` (bool)

  - `exclude_none` (bool)

- **返回**

  - dict[str, Any]

## _def_ `type_validate_python(type_, data)` {#type-validate-python}

- **说明:** Validate data with given type.

- **参数**

  - `type_` (type[T])

  - `data` (Any)

- **返回**

  - T

## _def_ `type_validate_json(type_, data)` {#type-validate-json}

- **说明:** Validate JSON with given type.

- **参数**

  - `type_` (type[T])

  - `data` (str | bytes)

- **返回**

  - T

## _def_ `custom_validation(class_)` {#custom-validation}

- **说明:** Adapt a ``__get_validators__`` generator to Pydantic's core schema.

- **参数**

  - `class_` (type[CVC])

- **返回**

  - type[CVC]

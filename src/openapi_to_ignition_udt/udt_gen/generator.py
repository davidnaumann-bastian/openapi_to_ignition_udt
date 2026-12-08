from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..errors import ConversionError


IGNITION_TYPES = {
    ("string", None): "String",
    ("string", "date"): "String",
    ("string", "date-time"): "DateTime",
    ("string", "binary"): "String",
    ("string", "byte"): "String",
    ("integer", "int8"): "Int1",
    ("integer", "int16"): "Int2",
    ("integer", None): "Int4",
    ("integer", "int32"): "Int4",
    ("integer", "int64"): "Int8",
    ("number", None): "Float8",
    ("number", "float"): "Float4",
    ("number", "double"): "Float8",
    ("boolean", None): "Boolean",
}


def _get_ref_name(ref: str) -> str:
    if not ref.startswith("#/"):
        raise ConversionError(f"Only local JSON references are supported: {ref}")
    name = ref.rsplit("/", 1)[-1]
    if not name:
        raise ConversionError(f"Invalid JSON reference: {ref}")
    return name.replace("~1", "/").replace("~0", "~")


def _resolve_schema(
    document: Mapping[str, Any],
    schema: Mapping[str, Any],
) -> Mapping[str, Any]:
    if "$ref" in schema:
        ref = schema["$ref"]
        if not isinstance(ref, str):
            raise ConversionError("A $ref value must be a string")
        _get_ref_name(ref)
        parts = ref[2:].split("/")
        current: Any = document
        for raw_part in parts:
            part = raw_part.replace("~1", "/").replace("~0", "~")
            if not isinstance(current, Mapping) or part not in current:
                raise ConversionError(f"Could not resolve reference {ref}")
            current = current[part]
        if not isinstance(current, Mapping):
            raise ConversionError(f"Reference {ref} does not resolve to an object")
        return dict(current)
    return schema


def _merge_all_of(
    document: Mapping[str, Any],
    schema: Mapping[str, Any],
) -> Mapping[str, Any]:
    parts = schema.get("allOf")
    if not isinstance(parts, list):
        return _resolve_schema(document, schema)

    merged: dict[str, Any] = {}
    for part in parts:
        if not isinstance(part, Mapping):
            raise ConversionError("Every allOf entry must be an object")
        resolved = _resolve_schema(document, part)
        merged = _merge_objects(merged, resolved)
    for key, value in schema.items():
        if key != "allOf":
            merged[key] = value
    return merged


def _merge_objects(
    left: Mapping[str, Any],
    right: Mapping[str, Any],
) -> dict[str, Any]:
    merged = dict(left)
    properties = dict(merged.get("properties", {}))
    right_properties = right.get("properties")
    if isinstance(right_properties, Mapping):
        properties.update(right_properties)
        merged["properties"] = properties

    required = set(merged.get("required", []))
    right_required = right.get("required")
    if isinstance(right_required, list):
        required.update(right_required)
        merged["required"] = list(required)

    for key, value in right.items():
        if key not in {"properties", "required"}:
            merged.setdefault(key, value)
    return merged


def _default_value(schema: Mapping[str, Any]) -> Any:
    if "default" in schema:
        return schema["default"]

    schema_type = schema.get("type")
    if schema_type == "string":
        return ""
    if schema_type == "integer":
        return 0
    if schema_type == "number":
        return 0.0
    if schema_type == "boolean":
        return False
    if schema_type == "array":
        return []
    return ""


def _atomic_tag(name: str, schema: Mapping[str, Any]) -> dict[str, Any]:
    schema_type = schema.get("type")
    if not isinstance(schema_type, str):
        schema_type = "string"
    fmt = schema.get("format")
    data_type = IGNITION_TYPES.get((schema_type, fmt))
    if data_type is None:
        data_type = "String"

    tag: dict[str, Any] = {
        "name": name,
        "tagType": "AtomicTag",
        "valueSource": "memory",
        "dataType": data_type,
        "value": _default_value(schema),
        "enabled": True,
    }
    if isinstance(schema.get("description"), str):
        tag["documentation"] = schema["description"]
    if "enum" in schema:
        tag["documentation"] = (
            (tag.get("documentation", "") + "\n" if tag.get("documentation") else "")
            + "Allowed values: "
            + ", ".join(str(value) for value in schema["enum"])
        )
    return tag


def _schema_tag(
    document: Mapping[str, Any],
    name: str,
    raw_schema: Mapping[str, Any],
    prefix: str,
    folder: str,
) -> dict[str, Any]:
    schema = _merge_all_of(document, raw_schema)
    if "$ref" in raw_schema:
        ref_name = _get_ref_name(raw_schema["$ref"])
        resolved_ref = _resolve_schema(document, raw_schema)
        if (
            resolved_ref.get("enum") is not None
            or resolved_ref.get("type") in {"string", "integer", "number", "boolean"}
        ):
            return _atomic_tag(name, resolved_ref)
        return {
            "name": name,
            "tagType": "UdtInstance",
            "typeId": _udt_type_id(ref_name, prefix, folder),
            "enabled": True,
        }

    resolved_type = schema.get("type")
    if resolved_type == "array":
        items = schema.get("items")
        if not isinstance(items, Mapping):
            tag = _atomic_tag(name, schema)
            tag["value"] = schema.get("default", "")
            return tag
        resolved_items = _merge_all_of(document, items)
        item_is_object = (
            resolved_items.get("type") == "object"
            or isinstance(resolved_items.get("properties"), Mapping)
            or isinstance(resolved_items.get("allOf"), list)
        ) and "$ref" in items
        if item_is_object:
            return {
                "name": name,
                "tagType": "Folder",
                "tags": [],
                "documentation": (
                    "Array of "
                    + str(items["$ref"])
                    + " UDT instances"
                ),
            }
        if (
            resolved_items.get("type") == "object"
            or isinstance(resolved_items.get("properties"), Mapping)
        ):
            return {
                "name": name,
                "tagType": "Folder",
                "tags": [],
                "documentation": "Array of nested objects",
            }
        item_type = resolved_items.get("type")
        item_format = resolved_items.get("format")
        item_data_type = IGNITION_TYPES.get((item_type, item_format))
        if item_data_type is not None:
            array_schema = dict(schema)
            array_schema["type"] = item_type
            array_schema["format"] = item_format
            tag = _atomic_tag(name, array_schema)
            tag["dataType"] = item_data_type + "Array"
            tag["value"] = schema.get("default", [])
            return tag
        array_schema = dict(schema)
        array_schema["type"] = "array"
        tag = _atomic_tag(name, array_schema)
        tag["value"] = schema.get("default", "")
        return tag

    if resolved_type == "object" or isinstance(schema.get("properties"), Mapping):
        properties = schema.get("properties")
        if isinstance(properties, Mapping):
            child_tags: list[dict[str, Any]] = []
            for child_name, child_schema in properties.items():
                if not isinstance(child_schema, Mapping):
                    raise ConversionError(
                        f"Schema property {name}.{child_name} must be an object"
                    )
                child_tags.append(
                    _schema_tag(
                        document,
                        str(child_name),
                        child_schema,
                        prefix,
                        folder,
                    )
                )
            return {
                "name": name,
                "tagType": "Folder",
                "tags": child_tags,
            }
    return _atomic_tag(name, schema)


def _udt_type(
    document: Mapping[str, Any],
    name: str,
    raw_schema: Mapping[str, Any],
    prefix: str,
    folder: str,
) -> dict[str, Any]:
    schema = _merge_all_of(document, raw_schema)
    properties = schema.get("properties")
    tags: list[dict[str, Any]] = []
    if isinstance(properties, Mapping):
        for property_name, property_schema in properties.items():
            if not isinstance(property_schema, Mapping):
                raise ConversionError(
                    f"Schema property {name}.{property_name} must be an object"
                )
            tags.append(
                _schema_tag(
                    document,
                    str(property_name),
                    property_schema,
                    prefix,
                    folder,
                )
            )
    elif schema.get("additionalProperties") is not None:
        tags.append(
            {
                "name": "_AdditionalProperties",
                "tagType": "AtomicTag",
                "valueSource": "memory",
                "dataType": "String",
                "value": "",
                "enabled": True,
                "documentation": (
                    "OpenAPI additionalProperties were preserved as JSON text."
                ),
            }
        )

    udt: dict[str, Any] = {
        "name": f"{prefix}{name}",
        "tagType": "UdtType",
        "tags": tags,
    }
    if isinstance(schema.get("description"), str):
        udt["documentation"] = schema["description"]
    return udt


def _normalize_folder(folder: str) -> str:
    normalized = folder.strip().strip("/")
    if not normalized:
        raise ConversionError("The UDT folder name cannot be empty")
    if "/" in normalized:
        raise ConversionError("The UDT folder name cannot contain '/'")
    return normalized


def _udt_type_id(name: str, prefix: str, folder: str) -> str:
    return f"{folder}/{prefix}{name}"


def convert_openapi(
    document: Mapping[str, Any],
    *,
    prefix: str = "",
    include_schemas: Iterable[str] | None = None,
    folder: str = "OpenApi",
) -> dict[str, Any]:
    if not isinstance(document, Mapping):
        raise ConversionError("The OpenAPI document must be a JSON object")

    components = document.get("components")
    if not isinstance(components, Mapping):
        raise ConversionError("OpenAPI document has no components object")
    schemas = components.get("schemas")
    if not isinstance(schemas, Mapping):
        raise ConversionError("OpenAPI document has no components.schemas object")

    if include_schemas is None:
        selected = list(schemas)
    else:
        selected = list(include_schemas)
        missing = [name for name in selected if name not in schemas]
        if missing:
            raise ConversionError(
                "Unknown component schema(s): " + ", ".join(missing)
            )

    normalized_folder = _normalize_folder(folder)
    udts: list[dict[str, Any]] = []
    for name in selected:
        raw_schema = schemas[name]
        if not isinstance(raw_schema, Mapping):
            raise ConversionError(f"Component schema {name} must be an object")
        udts.append(
            _udt_type(document, str(name), raw_schema, prefix, normalized_folder)
        )

    return {
        "tags": [
            {
                "name": "_types_",
                "tagType": "Folder",
                "tags": [
                    {
                        "name": normalized_folder,
                        "tagType": "Folder",
                        "tags": udts,
                    }
                ],
            }
        ]
    }


def convert_openapi_file(
    input_path: str | Path,
    output_path: str | Path,
    *,
    prefix: str = "",
    include_schemas: Iterable[str] | None = None,
    indent: int = 2,
    folder: str = "OpenApi",
) -> Path:
    input_file = Path(input_path)
    try:
        with input_file.open("r", encoding="utf-8") as handle:
            document = json.load(handle)
    except json.JSONDecodeError as exc:
        raise ConversionError(
            f"Invalid JSON in {input_file}: line {exc.lineno}, column {exc.colno}"
        ) from exc
    except OSError as exc:
        raise ConversionError(f"Could not read {input_file}: {exc}") from exc

    converted = convert_openapi(
        document,
        prefix=prefix,
        include_schemas=include_schemas,
        folder=folder,
    )
    output_file = Path(output_path)
    try:
        output_file.parent.mkdir(parents=True, exist_ok=True)
        with output_file.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(converted, handle, indent=indent, ensure_ascii=False)
            handle.write("\n")
    except OSError as exc:
        raise ConversionError(f"Could not write {output_file}: {exc}") from exc
    return output_file

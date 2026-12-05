from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable, Mapping


class ConversionError(ValueError):
    pass


IGNITION_TYPES = {
    ("string", None): "String",
    ("string", "date"): "String",
    ("string", "date-time"): "DateTime",
    ("string", "binary"): "String",
    ("string", "byte"): "String",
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


def _resolve_schema(document: Mapping[str, Any], schema: Mapping[str, Any]) -> Mapping[str, Any]:
    if "$ref" in schema:
        ref = schema["$ref"]
        if not isinstance(ref, str):
            raise ConversionError("A $ref value must be a string")
        name = _get_ref_name(ref)
        parts = ref[2:].split("/")
        current: Any = document
        for raw_part in parts:
            part = raw_part.replace("~1", "/").replace("~0", "~")
            if not isinstance(current, Mapping) or part not in current:
                raise ConversionError(f"Could not resolve reference {ref}")
            current = current[part]
        if not isinstance(current, Mapping):
            raise ConversionError(f"Reference {ref} does not resolve to an object")
        resolved = dict(current)
        return resolved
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


def _merge_objects(left: Mapping[str, Any], right: Mapping[str, Any]) -> dict[str, Any]:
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
        return ""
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
            + "Allowed values: " + ", ".join(str(value) for value in schema["enum"])
        )
    return tag


def _nested_property_name(property_name: str) -> str:
    return property_name


def _schema_tag(
    document: Mapping[str, Any],
    name: str,
    raw_schema: Mapping[str, Any],
    prefix: str,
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
            "name": _nested_property_name(name),
            "tagType": "UdtInstance",
            "typeId": f"{prefix}{ref_name}",
            "enabled": True,
        }

    resolved_type = schema.get("type")
    if resolved_type == "array":
        items = schema.get("items")
        if isinstance(items, Mapping):
            if "$ref" in items:
                return {
                    "name": name,
                    "tagType": "AtomicTag",
                    "valueSource": "memory",
                    "dataType": "String",
                    "value": "",
                    "enabled": True,
                    "documentation": "Array of $ref: "
                    + str(items["$ref"])
                    + " (JSON array stored as a string)",
                }
        array_schema = dict(schema)
        array_schema["type"] = "array"
        return _atomic_tag(name, array_schema)

    if resolved_type == "object" or (
        isinstance(schema.get("properties"), Mapping)
    ):
        properties = schema.get("properties")
        if isinstance(properties, Mapping):
            return {
                "name": name,
                "tagType": "AtomicTag",
                "valueSource": "memory",
                "dataType": "String",
                "value": "",
                "enabled": True,
                "documentation": "Nested object stored as JSON text",
            }
    return _atomic_tag(name, schema)


def _udt_type(
    document: Mapping[str, Any],
    name: str,
    raw_schema: Mapping[str, Any],
    prefix: str,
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
                )
            )
    else:
        additional = schema.get("additionalProperties")
        if additional is not None:
            tags.append(
                {
                    "name": "_AdditionalProperties",
                    "tagType": "AtomicTag",
                    "valueSource": "memory",
                    "dataType": "String",
                    "value": "",
                    "enabled": True,
                    "documentation": "OpenAPI additionalProperties were preserved as JSON text.",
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


def convert_openapi(
    document: Mapping[str, Any],
    *,
    prefix: str = "",
    include_schemas: Iterable[str] | None = None,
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

    udts: list[dict[str, Any]] = []
    for name in selected:
        raw_schema = schemas[name]
        if not isinstance(raw_schema, Mapping):
            raise ConversionError(f"Component schema {name} must be an object")
        udts.append(_udt_type(document, str(name), raw_schema, prefix))

    return {"tags": udts}


def convert_openapi_file(
    input_path: str | Path,
    output_path: str | Path,
    *,
    prefix: str = "",
    include_schemas: Iterable[str] | None = None,
    indent: int = 2,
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


def _snake_case(name: str) -> str:
    value = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    value = re.sub(r"[^A-Za-z0-9]+", "_", value)
    value = re.sub(r"_+", "_", value).strip("_").lower()
    return value or "operation"


def _schema_name(schema: Any, prefix: str = "") -> tuple[str | None, str | None]:
    if not isinstance(schema, Mapping):
        return None, None
    if "$ref" in schema:
        ref = schema["$ref"]
        if isinstance(ref, str) and ref.startswith("#/"):
            name = ref.rsplit("/", 1)[-1]
            name = name.replace("~1", "/").replace("~0", "~")
            return prefix + name, None
    if schema.get("type") == "array":
        items = schema.get("items")
        item_type, _ = _schema_name(items, prefix)
        return None, item_type
    return None, None


def _success_response_schema(operation: Mapping[str, Any]) -> Mapping[str, Any] | None:
    responses = operation.get("responses")
    if not isinstance(responses, Mapping):
        return None

    for status, response in responses.items():
        try:
            status_code = int(str(status))
        except ValueError:
            continue
        if not 200 <= status_code < 300:
            continue
        if not isinstance(response, Mapping):
            continue
        content = response.get("content")
        if not isinstance(content, Mapping):
            continue
        for media_type in ("application/json", "application/problem+json"):
            media = content.get(media_type)
            if isinstance(media, Mapping) and isinstance(media.get("schema"), Mapping):
                return media["schema"]
        for media in content.values():
            if isinstance(media, Mapping) and isinstance(media.get("schema"), Mapping):
                return media["schema"]
    return None


def _merge_parameters(
    document: Mapping[str, Any],
    path_item: Mapping[str, Any],
    operation: Mapping[str, Any],
) -> list[Mapping[str, Any]]:
    result: list[Mapping[str, Any]] = []
    names: set[tuple[str, str]] = set()
    for source in (path_item.get("parameters"), operation.get("parameters")):
        if not isinstance(source, list):
            continue
        for parameter in source:
            if not isinstance(parameter, Mapping):
                continue
            name = parameter.get("name")
            location = parameter.get("in")
            if isinstance(name, str) and isinstance(location, str):
                key = (location, name)
                if key in names:
                    continue
                names.add(key)
            result.append(parameter)
    return result


def generate_jython(
    document: Mapping[str, Any],
    *,
    class_name: str = "OpenApiClient",
    tag_provider: str = "default",
    tag_root: str = "OpenApi",
    prefix: str = "",
) -> str:
    if not isinstance(document, Mapping):
        raise ConversionError("The OpenAPI document must be a JSON object")

    class_name = re.sub(r"[^A-Za-z0-9_]", "", class_name) or "OpenApiClient"
    if class_name[0].isdigit():
        class_name = "OpenApi" + class_name

    lines = [
        "import urllib",
        "",
        "import system.net",
        "import system.tag",
        "import system.util",
        "",
        "",
        "class " + class_name + ":",
        "\tdef __init__(self, base_url=\"http://localhost\", tag_provider="
        + repr(tag_provider)
        + ", tag_root="
        + repr(tag_root)
        + "):",
        "\t\tself.url = base_url.rstrip(\"/\")",
        "\t\tself.tag_provider = tag_provider or \"default\"",
        "\t\tself.tag_root = tag_root.strip(\"/ \")",
        "\t\tself.client = system.net.httpClient(timeout=10000)",
        "\t\tself.headers = {\"Content-Type\": \"application/json\", \"Accept\": \"application/json\"}",
        "",
        "\tdef _url(self, path):",
        "\t\treturn self.url.rstrip(\"/\") + \"/\" + path.lstrip(\"/\")",
        "",
        "\tdef _default_tag_path(self, tag_name):",
        "\t\tparts = [self.tag_provider]",
        "\t\tif self.tag_root:",
        "\t\t\tparts.extend(self.tag_root.split(\"/\"))",
        "\t\tparts.append(tag_name)",
        "\t\treturn \"[\" + parts[0] + \"]\" + \"/\".join(parts[1:])",
        "",
        "\tdef _parent_path(self, tag_path):",
        "\t\treturn tag_path.rsplit(\"/\", 1)[0]",
        "",
        "\tdef _member_name(self, tag_path):",
        "\t\treturn tag_path.rstrip(\"/\").rsplit(\"/\", 1)[-1]",
        "",
        "\tdef _ensure_instance(self, tag_path, udt_type):",
        "\t\ttag = {",
        "\t\t\t\"name\": self._member_name(tag_path),",
        "\t\t\t\"tagType\": \"UdtInstance\",",
        "\t\t\t\"typeId\": udt_type",
        "\t\t}",
        "\t\tsystem.tag.configure(self._parent_path(tag_path), [tag], \"m\")",
        "",
        "\tdef _decode_response(self, response):",
        "\t\ttext = getattr(response, \"text\", \"\")",
        "\t\tif text is None:",
        "\t\t\treturn None",
        "\t\ttext = str(text).strip()",
        "\t\tif not text:",
        "\t\t\treturn None",
        "\t\ttry:",
        "\t\t\treturn system.util.jsonDecode(text)",
        "\t\texcept Exception:",
        "\t\t\treturn None",
        "",
        "\tdef _is_success(self, response):",
        "\t\ttry:",
        "\t\t\tstatus = response.getStatusCode()",
        "\t\t\treturn 200 <= status < 300",
        "\t\texcept Exception:",
        "\t\t\treturn False",
        "",
        "\tdef _populate_object(self, base_path, value):",
        "\t\tif isinstance(value, dict):",
        "\t\t\tfor key in value:",
        "\t\t\t\tchild_path = base_path + \"/\" + str(key)",
        "\t\t\t\tchild_value = value[key]",
        "\t\t\t\tif isinstance(child_value, dict):",
        "\t\t\t\t\tself._populate_object(child_path, child_value)",
        "\t\t\t\telif isinstance(child_value, list):",
        "\t\t\t\t\tsystem.tag.write(child_path, system.util.jsonEncode(child_value))",
        "\t\t\t\telse:",
        "\t\t\t\t\tsystem.tag.write(child_path, child_value)",
        "",
        "\tdef _populate_response(self, response, udt_type, tag_name, tag_path=None, item_udt_type=None):",
        "\t\tif not self._is_success(response):",
        "\t\t\treturn False",
        "\t\tpayload = self._decode_response(response)",
        "\t\tif payload is None:",
        "\t\t\treturn False",
        "\t\tinstance_path = tag_path or self._default_tag_path(tag_name)",
        "\t\tif isinstance(payload, list):",
        "\t\t\tif item_udt_type:",
        "\t\t\t\tfolder = {",
        "\t\t\t\t\t\"name\": self._member_name(instance_path),",
        "\t\t\t\t\t\"tagType\": \"Folder\",",
        "\t\t\t\t\t\"tags\": []",
        "\t\t\t\t}",
        "\t\t\t\tsystem.tag.configure(self._parent_path(instance_path), [folder], \"m\")",
        "\t\t\t\tfor index in range(len(payload)):",
        "\t\t\t\t\titem_path = instance_path + \"/\" + str(index)",
        "\t\t\t\t\tself._ensure_instance(item_path, item_udt_type)",
        "\t\t\t\t\tself._populate_object(item_path, payload[index])",
        "\t\t\telse:",
        "\t\t\t\ttag = {",
        "\t\t\t\t\t\"name\": self._member_name(instance_path),",
        "\t\t\t\t\t\"tagType\": \"AtomicTag\",",
        "\t\t\t\t\t\"valueSource\": \"memory\",",
        "\t\t\t\t\t\"dataType\": \"String\",",
        "\t\t\t\t\t\"value\": \"\"",
        "\t\t\t\t}",
        "\t\t\t\tsystem.tag.configure(self._parent_path(instance_path), [tag], \"m\")",
        "\t\t\t\tsystem.tag.write(instance_path, system.util.jsonEncode(payload))",
        "\t\t\treturn True",
        "\t\tif isinstance(payload, dict):",
        "\t\t\tif udt_type:",
        "\t\t\t\tself._ensure_instance(instance_path, udt_type)",
        "\t\t\tself._populate_object(instance_path, payload)",
        "\t\t\treturn True",
        "\t\ttag = {",
        "\t\t\t\"name\": self._member_name(instance_path),",
        "\t\t\t\"tagType\": \"AtomicTag\",",
        "\t\t\t\"valueSource\": \"memory\",",
        "\t\t\t\"dataType\": \"String\",",
        "\t\t\t\"value\": \"\"",
        "\t\t}",
        "\t\tsystem.tag.configure(self._parent_path(instance_path), [tag], \"m\")",
        "\t\tsystem.tag.write(instance_path, system.util.jsonEncode(payload))",
        "\t\treturn True",
        "",
        "\tdef _request(self, method, path, body=None, udt_type=None, tag_name=None, tag_path=None, item_udt_type=None, query=None):",
        "\t\tfull_path = self._url(path)",
        "\t\tif query:",
        "\t\t\tfull_path = full_path + \"?\" + urllib.urlencode(query)",
        "\t\tmethod = method.upper()",
        "\t\tif method == \"GET\":",
        "\t\t\tresponse = self.client.get(full_path, headers=self.headers)",
        "\t\telif method == \"POST\":",
        "\t\t\tresponse = self.client.post(full_path, data=system.util.jsonEncode(body), headers=self.headers)",
        "\t\telif method == \"PUT\":",
        "\t\t\tresponse = self.client.put(full_path, data=system.util.jsonEncode(body), headers=self.headers)",
        "\t\telif method == \"DELETE\":",
        "\t\t\tresponse = self.client.delete(full_path, headers=self.headers)",
        "\t\telse:",
        "\t\t\tresponse = self.client.request(method, full_path, data=system.util.jsonEncode(body), headers=self.headers)",
        "\t\tif udt_type or item_udt_type:",
        "\t\t\tself._populate_response(response, udt_type, tag_name, tag_path, item_udt_type)",
        "\t\treturn response",
        "",
    ]

    paths = document.get("paths")
    if not isinstance(paths, Mapping):
        raise ConversionError("OpenAPI document has no paths object")

    used_names: set[str] = set()
    for path_template, path_item in paths.items():
        if not isinstance(path_template, str) or not isinstance(path_item, Mapping):
            continue
        for http_method in ("get", "post", "put", "delete", "patch"):
            operation = path_item.get(http_method)
            if not isinstance(operation, Mapping):
                continue

            operation_id = operation.get("operationId")
            method_name = _snake_case(
                str(operation_id)
                if isinstance(operation_id, str) and operation_id
                else http_method + "_" + path_template
            )
            base_name = method_name
            suffix = 2
            while method_name in used_names:
                method_name = base_name + "_" + str(suffix)
                suffix += 1
            used_names.add(method_name)

            parameters = _merge_parameters(document, path_item, operation)
            path_params = [
                str(parameter["name"])
                for parameter in parameters
                if parameter.get("in") == "path"
                and isinstance(parameter.get("name"), str)
            ]
            args = path_params + (
                ["body=None"]
                if http_method in {"post", "put", "patch"}
                and isinstance(operation.get("requestBody"), Mapping)
                else []
            )
            args.append("tag_path=None")
            signature = ", ".join(["self"] + args)
            lines.append("\tdef " + method_name + "(" + signature + "):")

            if path_params:
                lines.append("\t\tpath = " + repr(path_template))
                for parameter_name in path_params:
                    lines.append(
                        "\t\tpath = path.replace("
                        + repr("{" + parameter_name + "}")
                        + ", str("
                        + parameter_name
                        + "))"
                    )
            else:
                lines.append("\t\tpath = " + repr(path_template))

            response_schema = _success_response_schema(operation)
            udt_type, item_type = _schema_name(response_schema, prefix)
            request_args = [
                repr(http_method.upper()),
                "path",
            ]
            if http_method in {"post", "put", "patch"} and isinstance(
                operation.get("requestBody"), Mapping
            ):
                request_args.append("body")
            else:
                request_args.append("None")

            if udt_type:
                request_args.append("udt_type=" + repr(udt_type))
                request_args.append("tag_name=" + repr(method_name))
            elif item_type:
                request_args.append("udt_type=None")
                request_args.append("tag_name=" + repr(method_name))
                request_args.append("item_udt_type=" + repr(item_type))
            else:
                request_args.append("udt_type=None")
                request_args.append("tag_name=" + repr(method_name))

            request_args.append("tag_path=tag_path")
            lines.append("\t\treturn self._request(" + ", ".join(request_args) + ", query=None)")
            lines.append("")

    if len(lines[-1]) == 0:
        lines.append("\tpass")
    return "\n".join(lines) + "\n"


def generate_jython_file(
    input_path: str | Path,
    output_path: str | Path,
    **kwargs: Any,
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

    content = generate_jython(document, **kwargs)
    output_file = Path(output_path)
    try:
        output_file.parent.mkdir(parents=True, exist_ok=True)
        with output_file.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
    except OSError as exc:
        raise ConversionError(f"Could not write {output_file}: {exc}") from exc
    return output_file

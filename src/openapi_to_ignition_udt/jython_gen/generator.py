from __future__ import annotations

import json
import re
from importlib.resources import files
from pathlib import Path
from string import Template
from typing import Any, Mapping

from ..errors import ConversionError
from ..udt_gen.generator import _normalize_folder


def _snake_case(name: str) -> str:
    value = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    value = re.sub(r"[^A-Za-z0-9]+", "_", value)
    value = re.sub(r"_+", "_", value).strip("_").lower()
    return value or "operation"


def _schema_name(
    schema: Any,
    prefix: str = "",
    folder: str = "OpenApi",
) -> tuple[str | None, str | None]:
    if not isinstance(schema, Mapping):
        return None, None
    if "$ref" in schema:
        ref = schema["$ref"]
        if isinstance(ref, str) and ref.startswith("#/"):
            name = ref.rsplit("/", 1)[-1]
            name = name.replace("~1", "/").replace("~0", "~")
            return f"{folder}/{prefix}{name}", None
    if schema.get("type") == "array":
        items = schema.get("items")
        item_type, _ = _schema_name(items, prefix, folder)
        return None, item_type
    return None, None


def _tag_members(
    document: Mapping[str, Any],
    schema: Any,
    prefix: str = "",
    folder: str = "OpenApi",
) -> dict[str, Any]:
    if not isinstance(schema, Mapping):
        return {}
    resolved = _resolved_schema(document, schema)
    members: dict[str, Any] = {}
    all_of = resolved.get("allOf")
    if isinstance(all_of, list):
        for part in all_of:
            members.update(_tag_members(document, part, prefix, folder))
    properties = resolved.get("properties")
    if isinstance(properties, Mapping):
        for name, property_schema in properties.items():
            if not isinstance(property_schema, Mapping):
                members[str(name)] = None
                continue
            resolved_property = _resolved_schema(document, property_schema)
            if "$ref" in property_schema and resolved_property.get("type") not in {
                "string",
                "integer",
                "number",
                "boolean",
            } and resolved_property.get("enum") is None:
                child_members = _tag_members(
                    document, property_schema, prefix, folder
                )
                child_ref = property_schema.get("$ref")
                if isinstance(child_ref, str):
                    child_name = child_ref.rsplit("/", 1)[-1]
                    child_name = child_name.replace("~1", "/").replace("~0", "~")
                    child_members["__udt_type__"] = (
                        f"{folder}/{prefix}{child_name}"
                    )
                members[str(name)] = child_members
            elif resolved_property.get("type") == "array":
                items = resolved_property.get("items")
                item_type, _ = _schema_name(items, prefix, folder)
                resolved_items = (
                    _resolved_schema(document, items)
                    if isinstance(items, Mapping)
                    else {}
                )
                item_is_object = (
                    resolved_items.get("type") == "object"
                    or isinstance(resolved_items.get("properties"), Mapping)
                ) and resolved_items.get("enum") is None
                if item_type and item_is_object:
                    members[str(name)] = {
                        "__item_udt_type__": item_type,
                        "__item_members__": _tag_members(
                            document, items, prefix, folder
                        ),
                    }
                else:
                    members[str(name)] = None
            elif (
                resolved_property.get("type") == "object"
                or isinstance(resolved_property.get("properties"), Mapping)
            ):
                members[str(name)] = _tag_members(
                    document, property_schema, prefix, folder
                )
            else:
                members[str(name)] = None
    return members


def _response_tag_members(
    document: Mapping[str, Any],
    response_schema: Mapping[str, Any] | None,
    prefix: str = "",
    folder: str = "OpenApi",
) -> dict[str, Any] | None:
    if not isinstance(response_schema, Mapping):
        return None
    if "$ref" in response_schema:
        return _tag_members(document, response_schema, prefix, folder)
    if response_schema.get("type") == "array":
        return _tag_members(
            document, response_schema.get("items"), prefix, folder
        )
    return None


def _success_response_schema(
    operation: Mapping[str, Any],
) -> Mapping[str, Any] | None:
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


def _load_templates(
    template_root: Any = None,
) -> tuple[Template, Template, Template]:
    candidates = (
        [template_root]
        if template_root is not None
        else [files("openapi_to_ignition_udt.jython_gen").joinpath("templates")]
    )

    last_error: OSError | None = None
    for root in candidates:
        try:
            return (
                Template(
                    root.joinpath("jython_http_udt_client.py.tmpl").read_text(
                        encoding="utf-8"
                    )
                ),
                Template(
                    root.joinpath("jython_client.py.tmpl").read_text(
                        encoding="utf-8"
                    )
                ),
                Template(
                    root.joinpath("jython_operation.py.tmpl").read_text(
                        encoding="utf-8"
                    )
                ),
            )
        except OSError as exc:
            last_error = exc
    raise ConversionError(f"Could not read Jython template: {last_error}") from last_error


def _load_test_template(name: str) -> Template:
    templates = files("openapi_to_ignition_udt.jython_gen").joinpath("templates")
    try:
        return Template(
            templates.joinpath(name).read_text(encoding="utf-8")
        )
    except OSError as exc:
        raise ConversionError(f"Could not read Jython test template: {exc}") from exc


def _operation_specs(paths: Mapping[str, Any]) -> list[dict[str, Any]]:
    operations: list[dict[str, Any]] = []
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

            parameters = _merge_parameters(path_item, operation)
            path_params = [
                str(parameter["name"])
                for parameter in parameters
                if parameter.get("in") == "path"
                and isinstance(parameter.get("name"), str)
            ]
            operations.append(
                {
                    "http_method": http_method,
                    "method_name": method_name,
                    "operation": operation,
                    "path": path_template,
                    "path_params": path_params,
                    "has_body": (
                        http_method in {"post", "put", "patch"}
                        and isinstance(operation.get("requestBody"), Mapping)
                    ),
                }
            )
    return operations


def _sample_value(schema: Any, document: Mapping[str, Any] | None = None) -> Any:
    if not isinstance(schema, Mapping):
        return "test"
    if "example" in schema:
        return schema["example"]
    if "default" in schema:
        return schema["default"]
    enum = schema.get("enum")
    if isinstance(enum, list) and enum:
        return enum[0]
    if "$ref" in schema and document is not None:
        ref = schema["$ref"]
        if isinstance(ref, str) and ref.startswith("#/"):
            current: Any = document
            for part in ref[2:].split("/"):
                key = part.replace("~1", "/").replace("~0", "~")
                if not isinstance(current, Mapping) or key not in current:
                    break
                current = current[key]
            else:
                if isinstance(current, Mapping):
                    return _sample_value(current, document)
    schema_type = schema.get("type")
    if schema_type == "integer":
        minimum = schema.get("minimum")
        return minimum if isinstance(minimum, int) else 1
    if schema_type == "number":
        minimum = schema.get("minimum")
        return minimum if isinstance(minimum, (int, float)) else 1.0
    if schema_type == "boolean":
        return True
    if schema_type == "array":
        return [_sample_value(schema.get("items"), document)]
    properties = schema.get("properties")
    if schema_type == "object" or isinstance(properties, Mapping):
        required = schema.get("required")
        names = (
            list(required)
            if isinstance(required, list)
            else list(properties or {})[:3]
        )
        return {
            str(name): _sample_value(properties.get(name), document)
            for name in names
            if isinstance(properties, Mapping) and name in properties
        }
    return "test"


def _test_path_value(
    document: Mapping[str, Any],
    path_item: Mapping[str, Any],
    operation: Mapping[str, Any],
    parameter_name: str,
) -> Any:
    for source in (path_item.get("parameters"), operation.get("parameters")):
        if not isinstance(source, list):
            continue
        for parameter in source:
            if (
                isinstance(parameter, Mapping)
                and parameter.get("in") == "path"
                and parameter.get("name") == parameter_name
            ):
                if "example" in parameter:
                    return parameter["example"]
                return _sample_value(parameter.get("schema"), document)
    return "test"


def _request_body_sample(
    document: Mapping[str, Any],
    operation: Mapping[str, Any],
) -> Any:
    request_body = operation.get("requestBody")
    if not isinstance(request_body, Mapping):
        return None
    content = request_body.get("content")
    if not isinstance(content, Mapping):
        return {}
    for media_type in ("application/json", "application/problem+json"):
        media = content.get(media_type)
        if isinstance(media, Mapping):
            if "example" in media:
                return media["example"]
            if isinstance(media.get("examples"), Mapping):
                for example in media["examples"].values():
                    if isinstance(example, Mapping) and "value" in example:
                        return example["value"]
            return _sample_value(media.get("schema"), document)
    for media in content.values():
        if isinstance(media, Mapping):
            return _sample_value(media.get("schema"), document)
    return {}


def _expected_status(operation: Mapping[str, Any]) -> int | None:
    responses = operation.get("responses")
    if not isinstance(responses, Mapping):
        return None
    for status in responses:
        try:
            code = int(str(status))
        except ValueError:
            continue
        if 200 <= code < 300:
            return code
    return None


def _resolved_schema(
    document: Mapping[str, Any],
    schema: Mapping[str, Any],
) -> Mapping[str, Any]:
    ref = schema.get("$ref")
    if not isinstance(ref, str) or not ref.startswith("#/"):
        return schema
    current: Any = document
    for raw_part in ref[2:].split("/"):
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if not isinstance(current, Mapping) or part not in current:
            return schema
        current = current[part]
    return current if isinstance(current, Mapping) else schema


def _first_udt_leaf(
    document: Mapping[str, Any],
    schema: Mapping[str, Any],
    visited: set[str] | None = None,
) -> str | None:
    visited = visited or set()
    ref = schema.get("$ref")
    if isinstance(ref, str):
        if ref in visited:
            return None
        visited.add(ref)
    resolved = _resolved_schema(document, schema)
    properties = resolved.get("properties")
    if not isinstance(properties, Mapping):
        return None
    for name, property_schema in properties.items():
        if not isinstance(property_schema, Mapping):
            continue
        resolved_property = _resolved_schema(document, property_schema)
        child_ref = property_schema.get("$ref")
        if isinstance(child_ref, str) and child_ref not in visited:
            child = _first_udt_leaf(document, property_schema, set(visited))
            if child:
                return f"{name}/{child}"
            continue
        if resolved_property.get("type") == "array":
            continue
        if (
            resolved_property.get("type") == "object"
            or isinstance(resolved_property.get("properties"), Mapping)
        ):
            continue
        return str(name)
    return None


def _class_name(value: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_]", "", value) or "OpenApiClient"
    if name[0].isdigit():
        name = "OpenApi" + name
    return name


def _generate_jython(
    document: Mapping[str, Any],
    *,
    class_name: str = "OpenApiClient",
    tag_provider: str = "default",
    tag_root: str = "OpenApi",
    base_url: str = "http://localhost",
    namespace: str = "open_api",
    prefix: str = "",
    folder: str = "OpenApi",
    template_root: Any = None,
) -> str:
    if not isinstance(document, Mapping):
        raise ConversionError("The OpenAPI document must be a JSON object")

    class_name = _class_name(class_name)

    paths = document.get("paths")
    if not isinstance(paths, Mapping):
        raise ConversionError("OpenAPI document has no paths object")

    folder = _normalize_folder(folder)
    _, client_template, operation_template = _load_templates(template_root)
    operations: list[str] = []
    for spec in _operation_specs(paths):
        operation = spec["operation"]
        http_method = spec["http_method"]
        method_name = spec["method_name"]
        path_template = spec["path"]
        path_params = spec["path_params"]
        args = path_params + (["body=None"] if spec["has_body"] else [])
        args.append("tag_path=None")
        signature = ", ".join(["self"] + args)
        path_replacements = "".join(
            "\t\tpath = path.replace("
            + repr("{" + parameter_name + "}")
            + ", str("
            + parameter_name
            + "))\n"
            for parameter_name in path_params
        )

        response_schema = _success_response_schema(operation)
        udt_type, item_type = _schema_name(response_schema, prefix, folder)
        tag_members = _response_tag_members(
            document, response_schema, prefix, folder
        )
        request_args = [repr(http_method.upper()), "path"]
        if spec["has_body"]:
            request_args.append("body")
        else:
            request_args.append("None")

        if udt_type:
            request_args.append("udt_type=" + repr(udt_type))
            request_args.append("tag_name=" + repr(method_name))
            request_args.append("tag_members=" + repr(tag_members))
        elif item_type:
            request_args.append("udt_type=None")
            request_args.append("tag_name=" + repr(method_name))
            request_args.append("item_udt_type=" + repr(item_type))
            request_args.append("tag_members=" + repr(tag_members))
        else:
            request_args.append("udt_type=None")
            request_args.append("tag_name=" + repr(method_name))

        request_args.append("tag_path=tag_path")
        operations.append(
            operation_template.substitute(
                method_name=method_name,
                signature=signature,
                path=repr(path_template),
                path_replacements=path_replacements,
                request_args=", ".join(request_args),
            )
        )

    return client_template.substitute(
        class_name=class_name,
        namespace=_snake_case(namespace),
        base_url=repr(base_url),
        tag_provider=repr(tag_provider),
        tag_root=repr(tag_root),
        operations="".join(operations),
    )


def generate_jython_parent(
    *,
    tag_provider: str = "default",
    tag_root: str = "OpenApi",
    template_root: Any = None,
) -> str:
    parent_template, _, _ = _load_templates(template_root)
    return parent_template.substitute(
        tag_provider=repr(tag_provider),
        tag_root=repr(tag_root),
    )


def generate_jython_test(
    document: Mapping[str, Any],
    *,
    class_name: str,
    module_path: str,
    base_url: str = "http://localhost",
    tag_provider: str = "default",
    tag_root: str = "OpenApi",
) -> str:
    if not isinstance(document, Mapping):
        raise ConversionError("The OpenAPI document must be a JSON object")
    paths = document.get("paths")
    if not isinstance(paths, Mapping):
        raise ConversionError("OpenAPI document has no paths object")
    class_name = _class_name(class_name)

    api_calls: list[str] = []
    tag_calls: list[str] = []
    path_items = document.get("paths")
    if not isinstance(path_items, Mapping):
        path_items = {}
    for spec in _operation_specs(paths):
        path_item = path_items.get(spec["path"], {})
        args = [
            repr(
                _test_path_value(
                    document,
                    path_item if isinstance(path_item, Mapping) else {},
                    spec["operation"],
                    parameter,
                )
            )
            for parameter in spec["path_params"]
        ]
        if spec["has_body"]:
            args.append("body=" + repr(_request_body_sample(document, spec["operation"])))
        call = (
            "client."
            + spec["method_name"]
            + "("
            + ", ".join(args)
            + ")"
        )
        api_calls.append(
            "\t\tself.assert_status("
            + repr(spec["method_name"])
            + ", "
            + call
            + ", "
            + repr(_expected_status(spec["operation"]))
            + ")"
        )
        response_schema = _success_response_schema(spec["operation"])
        udt_type, item_type = _schema_name(response_schema)
        if udt_type and not item_type:
            leaf = (
                _first_udt_leaf(document, response_schema)
                if isinstance(response_schema, Mapping)
                else None
            )
            if leaf:
                tag_calls.append(
                    "\t\tself.assert_status("
                    + repr(spec["method_name"])
                    + ", "
                    + call
                    + ", "
                    + repr(_expected_status(spec["operation"]))
                    + ")"
                )
                tag_path = (
                    "client._default_tag_path("
                    + repr(spec["method_name"])
                    + ") + "
                    + repr("/" + leaf)
                )
                tag_calls.extend(
                    [
                        "\t\ttag_value = system.tag.readBlocking([" + tag_path + "])[0]",
                        "\t\tself.assertTrue(",
                        "\t\t\ttag_value.quality.isGood(),",
                        "\t\t\t"
                        + repr("Tag was not populated: ")
                        + " + "
                        + tag_path,
                        "\t\t)",
                    ]
                )
    if not tag_calls:
        tag_calls.append("\t\tself.skipTest('No UDT-backed response operations')")
    return _load_test_template("jython_test.py.tmpl").substitute(
        module_path=module_path,
        class_name=class_name,
        api_calls="".join(call + "\n" for call in api_calls),
        tag_calls="".join(call + "\n" for call in tag_calls),
        base_url=repr(base_url),
        tag_provider=repr(tag_provider),
        tag_root=repr(tag_root),
    )


def generate_jython_test_runner(test_module_path: str) -> str:
    return _load_test_template("jython_test_runner.py.tmpl").substitute(
        test_module_path=test_module_path
    )


def generate_jython(
    document: Mapping[str, Any],
    *,
    class_name: str = "OpenApiClient",
    tag_provider: str = "default",
    tag_root: str = "OpenApi",
    base_url: str = "http://localhost",
    namespace: str = "open_api",
    prefix: str = "",
    folder: str = "OpenApi",
) -> str:
    return _generate_jython(
        document,
        class_name=class_name,
        tag_provider=tag_provider,
        tag_root=tag_root,
        base_url=base_url,
        namespace=namespace,
        prefix=prefix,
        folder=folder,
    )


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

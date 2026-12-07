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


def _load_templates(template_root: Any = None) -> tuple[Template, Template]:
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


def _generate_jython(
    document: Mapping[str, Any],
    *,
    class_name: str = "OpenApiClient",
    tag_provider: str = "default",
    tag_root: str = "OpenApi",
    prefix: str = "",
    folder: str = "OpenApi",
    template_root: Any = None,
) -> str:
    if not isinstance(document, Mapping):
        raise ConversionError("The OpenAPI document must be a JSON object")

    class_name = re.sub(r"[^A-Za-z0-9_]", "", class_name) or "OpenApiClient"
    if class_name[0].isdigit():
        class_name = "OpenApi" + class_name

    paths = document.get("paths")
    if not isinstance(paths, Mapping):
        raise ConversionError("OpenAPI document has no paths object")

    folder = _normalize_folder(folder)
    client_template, operation_template = _load_templates(template_root)
    operations: list[str] = []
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
            args = path_params + (
                ["body=None"]
                if http_method in {"post", "put", "patch"}
                and isinstance(operation.get("requestBody"), Mapping)
                else []
            )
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
            request_args = [repr(http_method.upper()), "path"]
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
        tag_provider=repr(tag_provider),
        tag_root=repr(tag_root),
        operations="".join(operations),
    )


def generate_jython(
    document: Mapping[str, Any],
    *,
    class_name: str = "OpenApiClient",
    tag_provider: str = "default",
    tag_root: str = "OpenApi",
    prefix: str = "",
    folder: str = "OpenApi",
) -> str:
    return _generate_jython(
        document,
        class_name=class_name,
        tag_provider=tag_provider,
        tag_root=tag_root,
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

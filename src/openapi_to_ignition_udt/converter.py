from __future__ import annotations

import json
from importlib.resources import files
from pathlib import Path
from typing import Any, Mapping

from .errors import ConversionError
from .jython_gen.generator import _generate_jython
from .udt_gen import convert_openapi, convert_openapi_file

_DEFAULT_FILES = files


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
    legacy_template_root = (
        None
        if files is _DEFAULT_FILES
        else files("openapi_to_ignition_udt").joinpath("templates")
    )
    return _generate_jython(
        document,
        class_name=class_name,
        tag_provider=tag_provider,
        tag_root=tag_root,
        base_url=base_url,
        namespace=namespace,
        prefix=prefix,
        folder=folder,
        template_root=legacy_template_root,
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


__all__ = [
    "ConversionError",
    "convert_openapi",
    "convert_openapi_file",
    "generate_jython",
    "generate_jython_file",
]

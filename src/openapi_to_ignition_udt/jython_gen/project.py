from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from ..errors import ConversionError
from ..udt_gen import convert_openapi
from .generator import (
    _class_name,
    _snake_case,
    generate_jython,
    generate_jython_parent,
    generate_jython_test,
    generate_jython_test_runner,
)


def _resource_json(code: str, timestamp: str) -> str:
    resource = {
        "scope": "A",
        "version": 1,
        "restricted": False,
        "overridable": True,
        "files": ["code.py"],
        "attributes": {
            "hintScope": 2,
            "lastModificationSignature": hashlib.sha256(
                code.encode("utf-8")
            ).hexdigest(),
            "lastModification": {
                "actor": "external",
                "timestamp": timestamp,
            },
        },
    }
    return json.dumps(resource, indent=2) + "\n"


def generate_jython_project_file(
    input_path: str | Path,
    output_path: str | Path,
    *,
    project_name: str = "OpenApi",
    class_name: str = "OpenApiClient",
    namespace: str | None = None,
    tag_provider: str = "default",
    tag_root: str = "OpenApi",
    base_url: str = "http://localhost",
    prefix: str = "",
    folder: str = "OpenApi",
    include_schemas: list[str] | None = None,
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

    if not namespace:
        namespace = _snake_case(project_name)
    namespace = _snake_case(namespace)
    class_name = _class_name(class_name)
    module_name = _snake_case(class_name)
    test_module = "_test_" + module_name
    module_path = f"{namespace}.{module_name}"
    archive_path = Path(output_path)
    if archive_path.suffix.lower() != ".zip":
        archive_path = archive_path.with_suffix(".zip")
    archive_path.parent.mkdir(parents=True, exist_ok=True)

    client_code = generate_jython(
        document,
        class_name=class_name,
        tag_provider=tag_provider,
        tag_root=tag_root,
        base_url=base_url,
        namespace=namespace,
        prefix=prefix,
        folder=folder,
    )
    parent_code = generate_jython_parent(
        tag_provider=tag_provider,
        tag_root=tag_root,
    )
    test_code = generate_jython_test(
        document,
        class_name=class_name,
        module_path=module_path,
        base_url=base_url,
        tag_provider=tag_provider,
        tag_root=tag_root,
    )
    timestamp = datetime.now(UTC).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )
    run_tests_code = generate_jython_test_runner(
        f"{namespace}.tests.{test_module}"
    )
    tag_import = convert_openapi(
        document,
        prefix=prefix,
        include_schemas=include_schemas,
        folder=folder,
    )
    project_resource = {
        "title": project_name,
        "description": "Generated OpenAPI Ignition project",
        "enabled": True,
        "inheritable": False,
        "parent": "",
    }

    entries: dict[str, str] = {
        "project.json": json.dumps(project_resource, indent=2) + "\n",
        "ignition_udts.json": json.dumps(
            tag_import, indent=2, ensure_ascii=False
        )
        + "\n",
        f"ignition/script-python/{namespace}/{module_name}/code.py": client_code,
        f"ignition/script-python/{namespace}/{module_name}/resource.json": (
            _resource_json(client_code, timestamp)
        ),
        f"ignition/script-python/{namespace}/http_udt_client/code.py": (
            parent_code
        ),
        f"ignition/script-python/{namespace}/http_udt_client/resource.json": (
            _resource_json(parent_code, timestamp)
        ),
        f"ignition/script-python/{namespace}/tests/{test_module}/code.py": test_code,
        f"ignition/script-python/{namespace}/tests/{test_module}/resource.json": (
            _resource_json(test_code, timestamp)
        ),
        f"ignition/script-python/{namespace}/tests/run_tests/code.py": (
            run_tests_code
        ),
        f"ignition/script-python/{namespace}/tests/run_tests/resource.json": (
            _resource_json(run_tests_code, timestamp)
        ),
    }
    try:
        with ZipFile(archive_path, "w", ZIP_DEFLATED) as archive:
            for name, content in entries.items():
                archive.writestr(name, content)
    except OSError as exc:
        raise ConversionError(f"Could not write {archive_path}: {exc}") from exc
    return archive_path

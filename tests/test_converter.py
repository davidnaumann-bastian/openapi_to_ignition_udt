import json
from importlib.resources import files

import pytest

import openapi_to_ignition_udt.converter as converter
from openapi_to_ignition_udt import (
    ConversionError,
    convert_openapi,
    generate_jython,
)
from openapi_to_ignition_udt.cli import main
from openapi_to_ignition_udt.jython_gen import (
    generate_jython as library_generate_jython,
)
from openapi_to_ignition_udt.udt_gen import (
    convert_openapi as library_convert_openapi,
)


@pytest.fixture
def openapi_document():
    return {
        "openapi": "3.0.0",
        "components": {
            "schemas": {
                "Pet": {
                    "type": "object",
                    "description": "A pet",
                    "properties": {
                        "id": {"type": "integer", "format": "int64"},
                        "name": {"type": "string"},
                        "active": {"type": "boolean", "default": True},
                        "weight": {"type": "number", "format": "double"},
                        "owner": {"$ref": "#/components/schemas/Owner"},
                        "aliases": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                    },
                },
                "Owner": {
                    "type": "object",
                    "properties": {
                        "displayName": {"type": "string"},
                    },
                },
            }
        },
    }


def test_convert_openapi_maps_types(openapi_document):
    result = convert_openapi(openapi_document)

    pet = result["tags"][0]
    assert pet["name"] == "Pet"
    assert pet["tagType"] == "UdtType"
    tags = {tag["name"]: tag for tag in pet["tags"]}
    assert tags["id"]["dataType"] == "Int8"
    assert tags["name"]["dataType"] == "String"
    assert tags["active"]["value"] is True
    assert tags["weight"]["dataType"] == "Float8"
    assert tags["owner"]["tagType"] == "UdtInstance"
    assert tags["owner"]["typeId"] == "Owner"
    assert tags["aliases"]["dataType"] == "String"


def test_generator_library_exports_match_package_api(openapi_document):
    assert library_convert_openapi(openapi_document) == convert_openapi(openapi_document)
    assert library_generate_jython({"paths": {}}) == generate_jython({"paths": {}})


def test_prefix_and_schema_filter(openapi_document):
    result = convert_openapi(
        openapi_document,
        prefix="API_",
        include_schemas=["Owner"],
    )
    assert [tag["name"] for tag in result["tags"]] == ["API_Owner"]


def test_unknown_schema_error(openapi_document):
    with pytest.raises(ConversionError, match="Unknown component schema"):
        convert_openapi(openapi_document, include_schemas=["Missing"])


def test_missing_components_error():
    with pytest.raises(ConversionError, match="components object"):
        convert_openapi({"openapi": "3.0.0"})


def test_enum_reference_becomes_atomic_tag():
    document = {
        "openapi": "3.0.0",
        "components": {
            "schemas": {
                "Status": {
                    "type": "string",
                    "enum": ["Ready", "Stopped"],
                },
                "Machine": {
                    "type": "object",
                    "properties": {
                        "status": {"$ref": "#/components/schemas/Status"},
                    },
                },
            }
        },
    }

    result = convert_openapi(document)
    machine = next(tag for tag in result["tags"] if tag["name"] == "Machine")
    status = machine["tags"][0]
    assert status["tagType"] == "AtomicTag"
    assert status["dataType"] == "String"
    assert "Ready" in status["documentation"]


def test_cli_writes_output(tmp_path, openapi_document):
    input_file = tmp_path / "openapi.json"
    output_file = tmp_path / "udts.json"
    input_file.write_text(json.dumps(openapi_document), encoding="utf-8")

    assert main(["--prefix", "API_", "-o", str(output_file), str(input_file)]) == 0
    result = json.loads(output_file.read_text(encoding="utf-8"))
    assert result["tags"][0]["name"] == "API_Pet"


def test_generate_jython_populates_udt_instances():
    document = {
        "openapi": "3.0.0",
        "components": {
            "schemas": {
                "Pet": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "integer", "format": "int64"},
                        "name": {"type": "string"},
                    },
                },
            }
        },
        "paths": {
            "/pets/{petId}": {
                "parameters": [
                    {
                        "name": "petId",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "integer"},
                    }
                ],
                "get": {
                    "operationId": "GetPet",
                    "responses": {
                        "200": {
                            "description": "OK",
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/Pet"}
                                }
                            },
                        }
                    },
                },
            }
        },
    }

    source = generate_jython(
        document,
        class_name="PetApiClient",
        tag_provider="default",
        tag_root="Pets",
    )

    compile(source, "generated_code.py", "exec")
    assert "import system.tag" in source
    assert "def get_pet(self, petId, tag_path=None):" in source
    assert "udt_type='Pet'" in source
    assert "_ensure_instance(instance_path, udt_type)" in source


def test_generate_jython_uses_packaged_templates(tmp_path, monkeypatch):
    template_dir = tmp_path / "templates"
    template_dir.mkdir()
    packaged = files("openapi_to_ignition_udt.jython_gen").joinpath("templates")
    for name in ("jython_client.py.tmpl", "jython_operation.py.tmpl"):
        contents = packaged.joinpath(name).read_text(encoding="utf-8")
        (template_dir / name).write_text(
            contents.replace("import urllib", "import urllib\n# custom client"),
            encoding="utf-8",
        )
    operation = template_dir / "jython_operation.py.tmpl"
    operation.write_text(
        operation.read_text(encoding="utf-8").replace(
            "path = ${path}", "path = ${path}  # custom operation"
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(converter, "files", lambda _package: tmp_path)

    source = generate_jython(
        {"paths": {
            "/pets/{id}": {
                "parameters": [{"name": "id", "in": "path"}],
                "post": {"requestBody": {}},
            }
        }},
        class_name="Pet-Client",
        tag_provider="provider'$value",
        tag_root="root/$value",
    )

    compile(source, "generated_code.py", "exec")
    assert "# custom client" in source
    assert "# custom operation" in source
    assert "class PetClient:" in source
    assert 'tag_provider="provider\'$value"' in source
    assert "tag_root='root/$value'" in source
    assert "path.replace('{id}', str(id))" in source
    assert "self._request('POST', path, body," in source


def test_generate_jython_empty_paths_and_missing_template(tmp_path, monkeypatch):
    source = generate_jython({"paths": {}})
    compile(source, "generated_code.py", "exec")
    assert source.endswith("\tpass\n")

    monkeypatch.setattr(converter, "files", lambda _package: tmp_path)
    with pytest.raises(ConversionError, match="Could not read Jython template"):
        generate_jython({"paths": {}})

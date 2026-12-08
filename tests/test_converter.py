import json
import sys
import types
from importlib.resources import files
from unittest.mock import Mock
from zipfile import ZipFile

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
    generate_jython_parent as library_generate_jython_parent,
    generate_jython_project_file,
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

    types_root = result["tags"][0]
    assert types_root["name"] == "_types_"
    assert types_root["tagType"] == "Folder"
    folder = types_root["tags"][0]
    assert folder["name"] == "OpenApi"
    assert folder["tagType"] == "Folder"
    pet = folder["tags"][0]
    assert pet["name"] == "Pet"
    assert pet["tagType"] == "UdtType"
    tags = {tag["name"]: tag for tag in pet["tags"]}
    assert tags["id"]["dataType"] == "Int8"
    assert tags["name"]["dataType"] == "String"
    assert tags["active"]["value"] is True
    assert tags["weight"]["dataType"] == "Float8"
    assert tags["owner"]["tagType"] == "UdtInstance"
    assert tags["owner"]["typeId"] == "OpenApi/Owner"
    assert tags["aliases"]["dataType"] == "StringArray"
    assert tags["aliases"]["value"] == []
    assert len(result["tags"]) == 1


def test_generator_library_exports_match_package_api(openapi_document):
    assert library_convert_openapi(openapi_document) == convert_openapi(openapi_document)
    assert library_generate_jython({"paths": {}}) == generate_jython({"paths": {}})


def test_prefix_and_schema_filter(openapi_document):
    result = convert_openapi(
        openapi_document,
        prefix="API_",
        include_schemas=["Owner"],
        folder="Equipment",
    )
    assert result["tags"][0]["tags"][0]["name"] == "Equipment"
    assert [
        tag["name"] for tag in result["tags"][0]["tags"][0]["tags"]
    ] == ["API_Owner"]
    assert len(result["tags"]) == 1


def test_udt_folder_must_be_single_nonempty_name(openapi_document):
    with pytest.raises(ConversionError, match="cannot be empty"):
        convert_openapi(openapi_document, folder=" / ")
    with pytest.raises(ConversionError, match="cannot contain"):
        convert_openapi(openapi_document, folder="OpenApi/Equipment")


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
    udts = result["tags"][0]["tags"][0]["tags"]
    machine = next(tag for tag in udts if tag["name"] == "Machine")
    status = machine["tags"][0]
    assert status["tagType"] == "AtomicTag"
    assert status["dataType"] == "String"
    assert "Ready" in status["documentation"]


def test_nested_objects_and_object_arrays_keep_udt_structure():
    document = {
        "openapi": "3.0.0",
        "components": {
            "schemas": {
                "Check": {
                    "type": "object",
                    "properties": {"name": {"type": "string"}},
                },
                "Health": {
                    "type": "object",
                    "properties": {
                        "checks": {
                            "type": "array",
                            "items": {
                                "$ref": "#/components/schemas/Check"
                            },
                        },
                        "details": {
                            "type": "object",
                            "properties": {
                                "enabled": {"type": "boolean"},
                            },
                        },
                    },
                },
            },
        },
    }

    result = convert_openapi(document)
    udts = result["tags"][0]["tags"][0]["tags"]
    health = next(tag for tag in udts if tag["name"] == "Health")
    members = {tag["name"]: tag for tag in health["tags"]}

    assert members["checks"]["tagType"] == "Folder"
    assert members["checks"]["tags"] == []
    assert "Check" in members["checks"]["documentation"]
    assert members["details"]["tagType"] == "Folder"
    assert members["details"]["tags"][0]["name"] == "enabled"
    assert members["details"]["tags"][0]["dataType"] == "Boolean"


@pytest.mark.parametrize(
    ("item_schema", "expected_type"),
    [
        ({"type": "integer"}, "Int4Array"),
        ({"type": "integer", "format": "int8"}, "Int1Array"),
        ({"type": "integer", "format": "int16"}, "Int2Array"),
        ({"type": "integer", "format": "int32"}, "Int4Array"),
        ({"type": "integer", "format": "int64"}, "Int8Array"),
        ({"type": "number"}, "Float8Array"),
        ({"type": "number", "format": "float"}, "Float4Array"),
        ({"type": "number", "format": "double"}, "Float8Array"),
        ({"type": "boolean"}, "BooleanArray"),
        ({"type": "string"}, "StringArray"),
        ({"type": "string", "format": "date-time"}, "DateTimeArray"),
    ],
)
def test_primitive_arrays_use_ignition_array_types(item_schema, expected_type):
    document = {
        "components": {
            "schemas": {
                "Values": {
                    "type": "object",
                    "properties": {
                        "items": {
                            "type": "array",
                            "items": item_schema,
                        }
                    },
                }
            }
        }
    }

    result = convert_openapi(document)
    values = result["tags"][0]["tags"][0]["tags"][0]

    assert values["tags"][0]["dataType"] == expected_type
    assert values["tags"][0]["value"] == []


def test_generated_jython_populates_nested_udt_arrays():
    document = {
        "components": {
            "schemas": {
                "Check": {
                    "type": "object",
                    "properties": {"name": {"type": "string"}},
                },
                "Health": {
                    "type": "object",
                    "properties": {
                        "checks": {
                            "type": "array",
                            "items": {
                                "$ref": "#/components/schemas/Check"
                            },
                        },
                    },
                },
            },
        },
        "paths": {
            "/health": {
                "get": {
                    "operationId": "GetHealth",
                    "responses": {
                        "200": {
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "$ref": "#/components/schemas/Health"
                                    }
                                }
                            }
                        }
                    },
                },
            },
        },
    }

    source = generate_jython(document)

    compile(source, "generated_code.py", "exec")
    assert "'__item_udt_type__': 'OpenApi/Check'" in source
    parent = library_generate_jython_parent()
    compile(parent, "generated_parent.py", "exec")
    assert 'child_members["__item_udt_type__"]' in parent


def test_cli_writes_output(tmp_path, openapi_document):
    input_file = tmp_path / "openapi.json"
    output_file = tmp_path / "udts.json"
    input_file.write_text(json.dumps(openapi_document), encoding="utf-8")

    assert main(
        [
            "--prefix",
            "API_",
            "--udt-folder",
            "Equipment",
            "-o",
            str(output_file),
            str(input_file),
        ]
    ) == 0
    result = json.loads(output_file.read_text(encoding="utf-8"))
    assert result["tags"][0]["tags"][0]["name"] == "Equipment"
    assert result["tags"][0]["tags"][0]["tags"][0]["name"] == "API_Pet"
    assert len(result["tags"]) == 1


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
        base_url="http://api.example.test",
    )

    compile(source, "generated_code.py", "exec")
    assert "from open_api.http_udt_client import HttpUDTClient" in source
    assert "base_url='http://api.example.test'" in source
    assert "def get_pet(self, petId, tag_path=None):" in source
    assert "udt_type='OpenApi/Pet'" in source
    assert "class PetApiClient(HttpUDTClient):" in source
    parent = library_generate_jython_parent()
    assert "_ensure_instance(instance_path, udt_type)" in parent


def test_generate_jython_uses_packaged_templates(tmp_path, monkeypatch):
    template_dir = tmp_path / "templates"
    template_dir.mkdir()
    packaged = files("openapi_to_ignition_udt.jython_gen").joinpath("templates")
    for name in (
        "jython_http_udt_client.py.tmpl",
        "jython_client.py.tmpl",
        "jython_operation.py.tmpl",
    ):
        contents = packaged.joinpath(name).read_text(encoding="utf-8")
        (template_dir / name).write_text(
            contents.replace(
                "from ${namespace}",
                "# custom client\nfrom ${namespace}",
            ),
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
        namespace="petstore",
    )

    compile(source, "generated_code.py", "exec")
    assert "# custom client" in source
    assert "# custom operation" in source
    assert "from petstore.http_udt_client import HttpUDTClient" in source
    assert "class PetClient(HttpUDTClient):" in source
    assert 'tag_provider="provider\'$value"' in source
    assert "tag_root='root/$value'" in source
    assert "path.replace('{id}', str(id))" in source
    assert "self._request('POST', path, body," in source


def test_generated_project_runs_every_http_operation(tmp_path, monkeypatch):
    document = {
        "components": {
            "schemas": {
                "Pet": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "aliases": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                        "checks": {
                            "type": "array",
                            "items": {
                                "$ref": "#/components/schemas/HealthCheck"
                            },
                        },
                    },
                },
                "HealthCheck": {
                    "type": "object",
                    "properties": {"status": {"type": "string"}},
                }
            }
        },
        "paths": {
            "/pets/{petId}": {
                "get": {
                    "operationId": "GetPet",
                    "parameters": [
                        {"name": "petId", "in": "path", "required": True}
                    ],
                    "responses": {
                        "200": {
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "$ref": "#/components/schemas/Pet"
                                    }
                                }
                            }
                        }
                    },
                },
                "delete": {"operationId": "DeletePet"},
            },
            "/pets": {
                "post": {
                    "operationId": "CreatePet",
                    "requestBody": {"content": {}},
                }
            },
        },
    }
    input_file = tmp_path / "openapi.json"
    input_file.write_text(json.dumps(document), encoding="utf-8")
    archive_path = generate_jython_project_file(
        input_file,
        tmp_path / "dist" / "PandG_2026-12-07_1651",
        project_name="PandG",
        class_name="MovuApiClient",
        namespace="movu",
        base_url="http://api.example.test",
    )

    assert archive_path.suffix == ".zip"
    with ZipFile(archive_path) as archive:
        names = set(archive.namelist())
        assert "project.json" in names
        assert "ignition_udts.json" in names
        client_path = "ignition/script-python/movu/movu_api_client/code.py"
        test_path = (
            "ignition/script-python/movu/tests/_test_movu_api_client/code.py"
        )
        runner_path = "ignition/script-python/movu/tests/run_tests/code.py"
        parent_path = (
            "ignition/script-python/movu/http_udt_client/code.py"
        )
        assert {
            client_path,
            test_path,
            runner_path,
            parent_path,
            "ignition/script-python/movu/http_udt_client/resource.json",
        } <= names
        client_source = archive.read(client_path).decode("utf-8")
        parent_source = archive.read(parent_path).decode("utf-8")
        test_source = archive.read(test_path).decode("utf-8")
        runner_source = archive.read(runner_path).decode("utf-8")
        assert "from movu.http_udt_client import HttpUDTClient" in client_source
        assert "class MovuApiClient(HttpUDTClient):" in client_source
        assert "base_url='http://api.example.test'" in client_source
        assert "class HttpUDTClient(object):" in parent_source
        assert "RecordingHttpClient" not in test_source
        assert "base_url='http://api.example.test'" in test_source
        assert "def test_api_smoke(self):" in test_source
        assert "def test_tag_population_smoke(self):" in test_source

    system_module = types.ModuleType("system")
    net_module = types.ModuleType("system.net")
    tag_module = types.ModuleType("system.tag")
    util_module = types.ModuleType("system.util")
    response = Mock()
    response.text = (
        '{"name": "live", "aliases": ["primary"], '
        '"checks": [{"status": "healthy"}], '
        '"type": "undeclared"}'
    )
    response.getStatusCode.return_value = 200
    transport = Mock()
    transport.get.return_value = response
    transport.post.return_value = response
    transport.put.return_value = response
    transport.delete.return_value = response
    transport.request.return_value = response
    net_module.httpClient = Mock(return_value=transport)
    tag_module.configure = Mock()
    tag_module.write = Mock()
    tag_quality = Mock()
    tag_quality.isGood.return_value = True
    tag_value = Mock(quality=tag_quality)
    tag_module.readBlocking = Mock(return_value=[tag_value])
    util_module.jsonDecode = json.loads
    util_module.jsonEncode = json.dumps
    system_module.net = net_module
    system_module.tag = tag_module
    system_module.util = util_module
    monkeypatch.setitem(sys.modules, "system", system_module)
    monkeypatch.setitem(sys.modules, "system.net", net_module)
    monkeypatch.setitem(sys.modules, "system.tag", tag_module)
    monkeypatch.setitem(sys.modules, "system.util", util_module)

    movu_package = types.ModuleType("movu")
    movu_package.__path__ = []
    tests_package = types.ModuleType("movu.tests")
    tests_package.__path__ = []
    client_module = types.ModuleType("movu.movu_api_client")
    parent_module = types.ModuleType("movu.http_udt_client")
    test_module = types.ModuleType("movu.tests._test_movu_api_client")
    runner_module = types.ModuleType("movu.tests.run_tests")
    monkeypatch.setitem(sys.modules, "movu", movu_package)
    monkeypatch.setitem(sys.modules, "movu.tests", tests_package)
    monkeypatch.setitem(sys.modules, "movu.movu_api_client", client_module)
    monkeypatch.setitem(sys.modules, "movu.http_udt_client", parent_module)
    monkeypatch.setitem(sys.modules, "movu.tests._test_movu_api_client", test_module)
    exec(compile(parent_source, parent_path, "exec"), parent_module.__dict__)
    exec(compile(client_source, client_path, "exec"), client_module.__dict__)
    exec(compile(test_source, test_path, "exec"), test_module.__dict__)
    exec(compile(runner_source, runner_path, "exec"), runner_module.__dict__)

    result = runner_module.main()
    assert result.wasSuccessful()
    assert result.testsRun == 2
    assert not result.skipped
    assert (
        transport.get.call_count
        + transport.post.call_count
        + transport.put.call_count
        + transport.delete.call_count
        + transport.request.call_count
    ) == 4
    tag_module.readBlocking.assert_called()
    assert all(
        not str(call.args[0]).endswith("/type")
        for call in tag_module.write.call_args_list
    )
    assert any(
        call.args[0] == "[default]_types_/OpenApi/Pet"
        and call.args[1][0].get("name") == "checks"
        and call.args[1][0]["tags"][0].get("name") == "Item0"
        and call.args[1][0]["tags"][0].get("typeId") == "OpenApi/HealthCheck"
        and call.args[2] == "o"
        for call in tag_module.configure.call_args_list
    )
    assert any(
        call.args[0].endswith("/checks/Item0/status")
        and call.args[1] == "healthy"
        for call in tag_module.write.call_args_list
    )
    assert any(
        call.args[0].endswith("/aliases") and call.args[1] == ["primary"]
        for call in tag_module.write.call_args_list
    )


def test_generate_jython_empty_paths_and_missing_template(tmp_path, monkeypatch):
    source = generate_jython({"paths": {}})
    compile(source, "generated_code.py", "exec")
    assert source.endswith("\tpass\n")

    monkeypatch.setattr(converter, "files", lambda _package: tmp_path)
    with pytest.raises(ConversionError, match="Could not read Jython template"):
        generate_jython({"paths": {}})

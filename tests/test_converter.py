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
    assert tags["aliases"]["dataType"] == "String"
    assert all(tag.get("readOnly") is False for tag in tags.values() if tag["tagType"] == "AtomicTag")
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
    )

    compile(source, "generated_code.py", "exec")
    assert "import system.tag" in source
    assert "def get_pet(self, petId, tag_path=None):" in source
    assert "udt_type='OpenApi/Pet'" in source
    assert "_ensure_instance(instance_path, udt_type)" in source
    assert "value.derive(QualityCode.Bad)" in source
    assert '"readOnly": False' in source
    assert "BasicQualifiedValue(value)" in source


def test_generate_jython_degrades_tags_when_request_fails(monkeypatch):
    document = {
        "components": {
            "schemas": {
                "Pet": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "integer"},
                        "name": {"type": "string"},
                    },
                }
            }
        },
        "paths": {
            "/pets": {
                "get": {
                    "operationId": "GetPets",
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
                }
            }
        },
    }

    system_module = types.ModuleType("system")
    net_module = types.ModuleType("system.net")
    tag_module = types.ModuleType("system.tag")
    util_module = types.ModuleType("system.util")
    transport = Mock()
    transport.get.side_effect = OSError("endpoint unavailable")
    net_module.httpClient = Mock(return_value=transport)
    tag_module.configure = Mock()
    tag_module.readBlocking = Mock(
        side_effect=lambda paths: [Mock(value=path + "-value") for path in paths]
    )
    tag_module.writeBlocking = Mock()
    util_module.jsonEncode = json.dumps
    system_module.net = net_module
    system_module.tag = tag_module
    system_module.util = util_module
    monkeypatch.setitem(sys.modules, "system", system_module)
    monkeypatch.setitem(sys.modules, "system.net", net_module)
    monkeypatch.setitem(sys.modules, "system.tag", tag_module)
    monkeypatch.setitem(sys.modules, "system.util", util_module)

    bad_quality = object()
    good_quality = object()

    class BasicQualifiedValue:
        def __init__(self, value, quality=good_quality):
            self.value = value
            self.quality = quality

        def derive(self, quality):
            return BasicQualifiedValue(self.value, quality)

    class QualityCode:
        Bad = bad_quality

    tag_module.readBlocking.side_effect = lambda paths: [
        BasicQualifiedValue(path + "-value") for path in paths
    ]

    value_modules = types.ModuleType(
        "com.inductiveautomation.ignition.common.model.values"
    )
    value_modules.BasicQualifiedValue = BasicQualifiedValue
    value_modules.QualityCode = QualityCode
    for package_name in (
        "com",
        "com.inductiveautomation",
        "com.inductiveautomation.ignition",
        "com.inductiveautomation.ignition.common",
        "com.inductiveautomation.ignition.common.model",
    ):
        monkeypatch.setitem(sys.modules, package_name, types.ModuleType(package_name))
    monkeypatch.setitem(
        sys.modules,
        "com.inductiveautomation.ignition.common.model.values",
        value_modules,
    )

    source = generate_jython(document)
    module = types.ModuleType("generated_client")
    exec(compile(source, "generated_client.py", "exec"), module.__dict__)
    client = module.OpenApiClient()

    with pytest.raises(OSError, match="endpoint unavailable"):
        client.get_pets()

    expected_paths = [
        "[default]OpenApi/get_pets/id",
        "[default]OpenApi/get_pets/name",
    ]
    tag_module.configure.assert_called()
    tag_module.readBlocking.assert_called_once_with(expected_paths)
    written_paths, written_values = tag_module.writeBlocking.call_args.args
    assert written_paths == expected_paths
    assert [value.value for value in written_values] == [
        path + "-value" for path in expected_paths
    ]
    assert all(
        value.quality is bad_quality for value in written_values
    )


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


def test_generated_project_runs_every_http_operation(tmp_path, monkeypatch):
    document = {
        "components": {
            "schemas": {
                "Pet": {
                    "type": "object",
                    "properties": {"name": {"type": "string"}},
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
        assert {client_path, test_path, runner_path} <= names
        client_source = archive.read(client_path).decode("utf-8")
        test_source = archive.read(test_path).decode("utf-8")
        runner_source = archive.read(runner_path).decode("utf-8")
        assert "RecordingHttpClient" not in test_source
        assert "base_url='http://api.example.test'" in test_source
        assert "def test_api_smoke(self):" in test_source
        assert "def test_tag_population_smoke(self):" in test_source
        assert "def test_tag_degradation_smoke(self):" in test_source
        assert "base_url='http://127.0.0.1:1'" in test_source

    system_module = types.ModuleType("system")
    net_module = types.ModuleType("system.net")
    tag_module = types.ModuleType("system.tag")
    util_module = types.ModuleType("system.util")
    response = Mock()
    response.text = '{"name": "live", "type": "undeclared"}'
    response.getStatusCode.return_value = 200

    class IgnitionIOException(BaseException):
        pass

    transport = Mock()
    transport.get.side_effect = (
        lambda url, **kwargs: (
            (_ for _ in ()).throw(IgnitionIOException("endpoint unavailable"))
            if "127.0.0.1:1" in url
            else response
        )
    )
    transport.post.return_value = response
    transport.put.return_value = response
    transport.delete.return_value = response
    transport.request.return_value = response
    net_module.httpClient = Mock(return_value=transport)
    tag_module.configure = Mock()
    tag_values = {}
    tag_qualities = {}
    good_quality = Mock()
    good_quality.isGood.return_value = True
    bad_quality = Mock()
    bad_quality.isGood.return_value = False

    def write_tag(path, value):
        tag_values[path] = value
        tag_qualities[path] = good_quality

    def read_tags(paths):
        return [
            BasicQualifiedValue(
                tag_values.get(path),
                tag_qualities.get(path, good_quality),
            )
            for path in paths
        ]

    class BasicQualifiedValue:
        def __init__(self, value, quality=good_quality):
            self.value = value
            self.quality = quality

        def derive(self, quality):
            return BasicQualifiedValue(self.value, quality)

    class QualityCode:
        Bad = bad_quality

    def write_tags(paths, values):
        for path, value in zip(paths, values):
            tag_values[path] = value.value
            tag_qualities[path] = value.quality

    tag_module.write = Mock(side_effect=write_tag)
    tag_module.readBlocking = Mock(side_effect=read_tags)
    tag_module.writeBlocking = Mock(side_effect=write_tags)
    util_module.jsonDecode = json.loads
    util_module.jsonEncode = json.dumps
    system_module.net = net_module
    system_module.tag = tag_module
    system_module.util = util_module
    monkeypatch.setitem(sys.modules, "system", system_module)
    monkeypatch.setitem(sys.modules, "system.net", net_module)
    monkeypatch.setitem(sys.modules, "system.tag", tag_module)
    monkeypatch.setitem(sys.modules, "system.util", util_module)
    value_modules = types.ModuleType(
        "com.inductiveautomation.ignition.common.model.values"
    )
    value_modules.BasicQualifiedValue = BasicQualifiedValue
    value_modules.QualityCode = QualityCode
    for package_name in (
        "com",
        "com.inductiveautomation",
        "com.inductiveautomation.ignition",
        "com.inductiveautomation.ignition.common",
        "com.inductiveautomation.ignition.common.model",
    ):
        monkeypatch.setitem(sys.modules, package_name, types.ModuleType(package_name))
    monkeypatch.setitem(
        sys.modules,
        "com.inductiveautomation.ignition.common.model.values",
        value_modules,
    )

    movu_package = types.ModuleType("movu")
    movu_package.__path__ = []
    tests_package = types.ModuleType("movu.tests")
    tests_package.__path__ = []
    client_module = types.ModuleType("movu.movu_api_client")
    test_module = types.ModuleType("movu.tests._test_movu_api_client")
    runner_module = types.ModuleType("movu.tests.run_tests")
    monkeypatch.setitem(sys.modules, "movu", movu_package)
    monkeypatch.setitem(sys.modules, "movu.tests", tests_package)
    monkeypatch.setitem(sys.modules, "movu.movu_api_client", client_module)
    monkeypatch.setitem(sys.modules, "movu.tests._test_movu_api_client", test_module)
    exec(compile(client_source, client_path, "exec"), client_module.__dict__)
    exec(compile(test_source, test_path, "exec"), test_module.__dict__)
    exec(compile(runner_source, runner_path, "exec"), runner_module.__dict__)

    result = runner_module.main()
    assert result.wasSuccessful()
    assert result.testsRun == 3
    assert not result.skipped
    assert (
        transport.get.call_count
        + transport.post.call_count
        + transport.put.call_count
        + transport.delete.call_count
        + transport.request.call_count
    ) == 7
    tag_module.readBlocking.assert_called()
    assert tag_module.writeBlocking.called
    assert all(
        not path.endswith("/type")
        for call in tag_module.writeBlocking.call_args_list
        for path in call.args[0]
    )


def test_generate_jython_empty_paths_and_missing_template(tmp_path, monkeypatch):
    source = generate_jython({"paths": {}})
    compile(source, "generated_code.py", "exec")
    assert source.endswith("\tpass\n")

    monkeypatch.setattr(converter, "files", lambda _package: tmp_path)
    with pytest.raises(ConversionError, match="Could not read Jython template"):
        generate_jython({"paths": {}})

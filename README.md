# OpenAPI to Ignition UDT

Convert an OpenAPI 3 JSON document's `components.schemas` entries into an Ignition Tag JSON file containing UDT definitions.

## Requirements

- Python 3.10 or newer
- Poetry

## Install

```powershell
poetry install
```

## Convert

```powershell
poetry run python -m openapi_to_ignition_udt.cli openapi.json -o ignition_udts.json
```

Convert only selected schemas:

```powershell
poetry run python -m openapi_to_ignition_udt.cli openapi.json --schema Pet --schema Owner -o ignition_udts.json
```

Prefix generated UDT names:

```powershell
poetry run python -m openapi_to_ignition_udt.cli openapi.json --prefix API_ -o ignition_udts.json
```

## GUI

Start the desktop interface:

```powershell
poetry run python -m openapi_to_ignition_udt.gui
```

Or install the Poetry package and launch the entry point:

```powershell
poetry run openapi-to-ignition-gui
```

The GUI lets you choose an OpenAPI JSON file, select individual schemas or keep all schemas, set a UDT name prefix, and choose the output file.

## Python API

```python
from openapi_to_ignition_udt import convert_openapi_file

convert_openapi_file("openapi.json", "ignition_udts.json")
```

Generated JSON is ready to import at the tag provider root. It creates only UDT
definitions under `_types_/OpenApi`. Runtime UDT instances are not created for
every schema; the generated Jython client creates instances as needed when it
populates API responses.

Use `folder="Equipment"` in the Python API or `--udt-folder Equipment` on the CLI
to choose another folder name for the generated definitions.

## Mapping

| OpenAPI | Ignition |
|---|---|
| `integer/int32` | `Int4` |
| `integer/int64` | `Int8` |
| `integer/int8` | `Int1` |
| `integer/int16` | `Int2` |
| `integer` | `Int4` |
| `number/float` | `Float4` |
| `number/double` | `Float8` |
| `boolean` | `Boolean` |
| `string/date-time` | `DateTime` |
| Other strings | `String` |
| `$ref` property | `UdtInstance` |
| Array of `$ref` objects | `Folder` populated with indexed UDT instances |
| Array of primitives | Matching Ignition array type, such as `StringArray` or `Int4Array` |
| Inline nested object | Nested `Folder` with recursively mapped members |

OpenAPI component schemas with object properties become `UdtType` definitions.
Primitive properties become memory tags. Arrays of referenced objects become
folders of indexed UDT instances at runtime. Arrays of primitive values use
Ignition's matching typed array tags.

Import the generated JSON at the tag provider root from the Ignition Designer
Tag Browser. Right-click the provider root, choose **Import/Export**, and select
the JSON file. The import creates the UDT definitions under `_types_` without
creating unused implementation tags.

## Generate Ignition Jython

Generate an Ignition `code.py` script module from an OpenAPI document:

```powershell
poetry run python -m openapi_to_ignition_udt.cli openapi.json \
  -o ignition_udts.json \
  --jython-output dist/PandG_2026-12-07_1651.zip \
  --project-name PandG \
  --jython-class MovuEquipmentClient \
  --tag-provider default \
  --tag-root Movu/Equipment \
  --api-base-url http://localhost:3001
```

The generated Jython client keeps HTTP response behavior and additionally populates imported UDT instances for successful JSON responses. Primitive fields write to matching UDT members, nested objects follow nested member paths, lists are JSON-encoded unless an item UDT is known, and every operation accepts an optional `tag_path` override.
Response properties not declared by the operation's UDT schema are ignored during
population, so additional API payload fields do not produce missing-tag writes.
The generated client and smoke tests both default to `--api-base-url`; the
client constructor can still override the URL at runtime.

The Jython output is an Ignition project ZIP matching this structure:

```text
project.json
ignition_udts.json
ignition/script-python/<namespace>/<client>/code.py
ignition/script-python/<namespace>/<client>/resource.json
ignition/script-python/<namespace>/http_udt_client/code.py
ignition/script-python/<namespace>/http_udt_client/resource.json
ignition/script-python/<namespace>/tests/_test_<client>/code.py
ignition/script-python/<namespace>/tests/_test_<client>/resource.json
ignition/script-python/<namespace>/tests/run_tests/code.py
ignition/script-python/<namespace>/tests/run_tests/resource.json
```

The generated test module contains two smoke tests. `test_api_smoke` calls every
generated HTTP operation against `--api-base-url` and validates documented
success status codes. `test_tag_population_smoke` re-runs UDT-backed operations
and verifies that a generated member tag has good Ignition quality. Request
path/body values come from OpenAPI examples, defaults, enums, and schema types.
Invoke `<namespace>.tests.run_tests.main()` to run both live smoke tests. The
included `ignition_udts.json` must be imported at the tag provider root first.

Jython UDT `typeId` values use the same definition folder and prefix as the UDT
JSON output. Pass the same `--udt-folder` and `--prefix` values to both generators.

The shared HTTP/UDT parent, client, and operation source templates are in
`src/openapi_to_ignition_udt/jython_gen/templates/`. The generated client
inherits from the `http_udt_client.HttpUDTClient` module included in the
project ZIP. Templates use Python `string.Template` placeholders; escape
literal dollar signs as `$$`.
The generated client tests and `run_tests` entry point use
`jython_test.py.tmpl` and `jython_test_runner.py.tmpl` in the same directory.

Generator-specific Python APIs are also available from
`openapi_to_ignition_udt.udt_gen` and `openapi_to_ignition_udt.jython_gen`.
The existing package-level imports remain supported.

## Test

```powershell
poetry run pytest
```

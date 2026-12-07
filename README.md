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

Generated JSON is ready to import at the tag provider root. It creates UDT
definitions under `_types_/OpenApi` and matching UDT implementation tags under
`OpenApi`. The implementation tags use the definitions' memory-backed members by
default, so engineers can change member value sources or other paths later.

Use `folder="Equipment"` in the Python API or `--udt-folder Equipment` on the CLI
to choose another folder name for both definitions and implementation tags.

## Mapping

| OpenAPI | Ignition |
|---|---|
| `integer/int32` | `Int4` |
| `integer/int64` | `Int8` |
| `integer` | `Int4` |
| `number/float` | `Float4` |
| `number/double` | `Float8` |
| `boolean` | `Boolean` |
| `string/date-time` | `DateTime` |
| Other strings | `String` |
| `$ref` property | `UdtInstance` |
| Array of primitives | `String` containing JSON text |
| Nested object | `String` containing JSON text |

OpenAPI component schemas with object properties become `UdtType` definitions. Primitive properties become memory tags. Arrays of primitive values are stored as strings because static Ignition JSON tag definitions do not map naturally to OpenAPI arrays.

Import the generated JSON at the tag provider root from the Ignition Designer
Tag Browser. Right-click the provider root, choose **Import/Export**, and select
the JSON file. The import creates both UDT definitions and implementation tags.

## Generate Ignition Jython

Generate an Ignition `code.py` script module from an OpenAPI document:

```powershell
poetry run python -m openapi_to_ignition_udt.cli openapi.json \
  -o ignition_udts.json \
  --jython-output code.py \
  --jython-class MovuEquipmentClient \
  --tag-provider default \
  --tag-root Movu/Equipment
```

The generated Jython client keeps HTTP response behavior and additionally populates imported UDT instances for successful JSON responses. Primitive fields write to matching UDT members, nested objects follow nested member paths, lists are JSON-encoded unless an item UDT is known, and every operation accepts an optional `tag_path` override.

Jython UDT `typeId` values use the same definition folder and prefix as the UDT
JSON output. Pass the same `--udt-folder` and `--prefix` values to both generators.

The client and operation source templates are in `src/openapi_to_ignition_udt/jython_gen/templates/`. They use Python `string.Template` placeholders; escape literal dollar signs as `$$`.

Generator-specific Python APIs are also available from
`openapi_to_ignition_udt.udt_gen` and `openapi_to_ignition_udt.jython_gen`.
The existing package-level imports remain supported.

## Test

```powershell
poetry run pytest
```

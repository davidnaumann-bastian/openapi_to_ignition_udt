from __future__ import annotations

import argparse
import sys

from .errors import ConversionError
from .jython_gen import generate_jython_project_file
from .udt_gen import convert_openapi_file


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="openapi-to-ignition",
        description="Convert OpenAPI component schemas to Ignition UDT JSON.",
    )
    parser.add_argument("input", help="OpenAPI JSON input file")
    parser.add_argument(
        "-o",
        "--output",
        default="ignition_udts.json",
        help="Ignition JSON output file (default: ignition_udts.json)",
    )
    parser.add_argument(
        "--prefix",
        default="",
        help="Prefix to add to generated UDT names",
    )
    parser.add_argument(
        "--schema",
        action="append",
        dest="schemas",
        help="Convert only this components.schemas name; repeat to include several",
    )
    parser.add_argument(
        "--udt-folder",
        default="OpenApi",
        help="Folder containing generated UDT definitions (default: OpenApi)",
    )
    parser.add_argument(
        "--indent",
        type=int,
        default=2,
        help="Number of spaces used for JSON indentation (default: 2)",
    )
    parser.add_argument(
        "--jython-output",
        help="Generate a zipped Ignition project containing the Jython client and tests",
    )
    parser.add_argument(
        "--project-name",
        default="OpenApi",
        help="Ignition project title (default: OpenApi)",
    )
    parser.add_argument(
        "--project-namespace",
        help="Script library namespace (default: normalized project name)",
    )
    parser.add_argument(
        "--jython-class",
        default="OpenApiClient",
        help="Generated Jython client class name (default: OpenApiClient)",
    )
    parser.add_argument(
        "--tag-provider",
        default="default",
        help="Default Ignition tag provider (default: default)",
    )
    parser.add_argument(
        "--tag-root",
        default="OpenApi",
        help="Default root folder for populated UDT instances",
    )
    parser.add_argument(
        "--api-base-url",
        default="http://localhost",
        help="Base URL used by generated live API tests (default: http://localhost)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    return _main(argv, parser)


def _main(argv: list[str] | None, parser: argparse.ArgumentParser) -> int:
    args = parser.parse_args(argv)
    try:
        output = convert_openapi_file(
            args.input,
            args.output,
            prefix=args.prefix,
            include_schemas=args.schemas,
            indent=args.indent,
            folder=args.udt_folder,
        )
        if args.jython_output:
            jython_output = generate_jython_project_file(
                args.input,
                args.jython_output,
                project_name=args.project_name,
                namespace=args.project_namespace,
                class_name=args.jython_class,
                tag_provider=args.tag_provider,
                tag_root=args.tag_root,
                base_url=args.api_base_url,
                prefix=args.prefix,
                folder=args.udt_folder,
                include_schemas=args.schemas,
            )
            print(f"Wrote {jython_output}")
    except ConversionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"Wrote {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

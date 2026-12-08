from __future__ import annotations

import json
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Iterable

from .errors import ConversionError
from .jython_gen import generate_jython_project_file
from .udt_gen import convert_openapi_file


class OpenApiIgnitionGui:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("OpenAPI to Ignition UDT")
        self.root.geometry("760x560")
        self.root.minsize(650, 460)

        self.input_path = tk.StringVar()
        self.output_path = tk.StringVar(value="ignition_udts.json")
        self.jython_output_path = tk.StringVar(value="ignition_api.zip")
        self.project_name = tk.StringVar(value="OpenApi")
        self.jython_class = tk.StringVar(value="OpenApiClient")
        self.tag_provider = tk.StringVar(value="default")
        self.tag_root = tk.StringVar(value="OpenApi")
        self.api_base_url = tk.StringVar(value="http://localhost")
        self.prefix = tk.StringVar()
        self.udt_folder = tk.StringVar(value="OpenApi")
        self.indent = tk.StringVar(value="2")
        self.status = tk.StringVar(value="Select an OpenAPI JSON file to begin.")
        self.schema_vars: dict[str, tk.BooleanVar] = {}

        self._build_ui()

    def _build_ui(self) -> None:
        container = ttk.Frame(self.root, padding=16)
        container.pack(fill="both", expand=True)

        ttk.Label(container, text="OpenAPI JSON").grid(
            row=0, column=0, sticky="w", pady=(0, 6)
        )
        input_frame = ttk.Frame(container)
        input_frame.grid(row=1, column=0, sticky="ew")
        ttk.Entry(input_frame, textvariable=self.input_path).pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(input_frame, text="Browse...", command=self.choose_input).pack(
            side="left", padx=(8, 0)
        )

        ttk.Label(container, text="Schemas").grid(
            row=2, column=0, sticky="w", pady=(14, 6)
        )
        schema_frame = ttk.Frame(container)
        schema_frame.grid(row=3, column=0, sticky="nsew")
        container.rowconfigure(3, weight=1)

        self.schema_list = tk.Listbox(
            schema_frame,
            selectmode="multiple",
            height=10,
            activestyle="dotbox",
        )
        scrollbar = ttk.Scrollbar(
            schema_frame,
            orient="vertical",
            command=self.schema_list.yview,
        )
        self.schema_list.configure(yscrollcommand=scrollbar.set)
        self.schema_list.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        options = ttk.Frame(container)
        options.grid(row=4, column=0, sticky="ew", pady=(12, 0))
        options.columnconfigure(1, weight=1)

        ttk.Label(options, text="Output file").grid(
            row=0, column=0, sticky="w", padx=(0, 8)
        )
        ttk.Entry(options, textvariable=self.output_path).grid(
            row=0, column=1, sticky="ew"
        )
        ttk.Button(options, text="Browse...", command=self.choose_output).grid(
            row=0, column=2, padx=(8, 0)
        )

        ttk.Label(options, text="UDT prefix").grid(
            row=1, column=0, sticky="w", padx=(0, 8), pady=(8, 0)
        )
        ttk.Entry(options, textvariable=self.prefix, width=30).grid(
            row=1, column=1, sticky="w", pady=(8, 0)
        )

        ttk.Label(options, text="UDT folder").grid(
            row=2, column=0, sticky="w", padx=(0, 8), pady=(8, 0)
        )
        ttk.Entry(options, textvariable=self.udt_folder, width=30).grid(
            row=2, column=1, sticky="w", pady=(8, 0)
        )

        ttk.Label(options, text="JSON indent").grid(
            row=1, column=2, sticky="e", pady=(8, 0)
        )
        ttk.Spinbox(
            options,
            from_=0,
            to=8,
            textvariable=self.indent,
            width=5,
        ).grid(row=1, column=3, sticky="e", pady=(8, 0), padx=(8, 0))

        ttk.Label(options, text="Jython project ZIP").grid(
            row=3, column=0, sticky="w", padx=(0, 8), pady=(8, 0)
        )
        ttk.Entry(options, textvariable=self.jython_output_path).grid(
            row=3, column=1, sticky="ew", pady=(8, 0)
        )
        ttk.Button(options, text="Browse...", command=self.choose_jython_output).grid(
            row=3, column=2, padx=(8, 0), pady=(8, 0)
        )

        ttk.Label(options, text="Jython class").grid(
            row=4, column=0, sticky="w", padx=(0, 8), pady=(8, 0)
        )
        ttk.Entry(options, textvariable=self.jython_class, width=30).grid(
            row=4, column=1, sticky="w", pady=(8, 0)
        )

        ttk.Label(options, text="Tag provider").grid(
            row=4, column=2, sticky="e", pady=(8, 0)
        )
        ttk.Entry(options, textvariable=self.tag_provider, width=12).grid(
            row=4, column=3, sticky="e", pady=(8, 0)
        )

        ttk.Label(options, text="Project name").grid(
            row=5, column=0, sticky="w", padx=(0, 8), pady=(8, 0)
        )
        ttk.Entry(options, textvariable=self.project_name).grid(
            row=5, column=1, sticky="w", pady=(8, 0)
        )

        ttk.Label(options, text="Tag root").grid(
            row=5, column=2, sticky="e", pady=(8, 0)
        )
        ttk.Entry(options, textvariable=self.tag_root, width=12).grid(
            row=5, column=3, sticky="e", pady=(8, 0)
        )

        ttk.Label(options, text="API base URL").grid(
            row=6, column=0, sticky="w", padx=(0, 8), pady=(8, 0)
        )
        ttk.Entry(options, textvariable=self.api_base_url).grid(
            row=6, column=1, columnspan=3, sticky="ew", pady=(8, 0)
        )

        actions = ttk.Frame(container)
        actions.grid(row=5, column=0, sticky="ew", pady=(14, 0))
        ttk.Button(
            actions,
            text="Reload Schemas",
            command=self.reload_schemas,
        ).pack(side="left")
        ttk.Button(
            actions,
            text="Convert",
            command=self.convert,
        ).pack(side="right")

        ttk.Label(container, textvariable=self.status).grid(
            row=6, column=0, sticky="w", pady=(12, 0)
        )
        container.columnconfigure(0, weight=1)

    def choose_input(self) -> None:
        path = filedialog.askopenfilename(
            title="Select OpenAPI JSON",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
        )
        if path:
            self.input_path.set(path)
            self.reload_schemas()

    def choose_output(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Save Ignition UDT JSON",
            defaultextension=".json",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
        )
        if path:
            self.output_path.set(path)

    def choose_jython_output(self) -> None:
        path = filedialog.asksaveasfilename(
            title="Save Ignition Jython project",
            defaultextension=".zip",
            filetypes=[("ZIP files", "*.zip"), ("All files", "*.*")],
        )
        if path:
            self.jython_output_path.set(path)

    def reload_schemas(self) -> None:
        path_text = self.input_path.get().strip()
        if not path_text:
            messagebox.showwarning("OpenAPI file", "Select an OpenAPI JSON file first.")
            return

        try:
            with open(path_text, "r", encoding="utf-8") as handle:
                document = json.load(handle)
            components = document.get("components")
            schemas = components.get("schemas") if isinstance(components, dict) else None
            if not isinstance(schemas, dict):
                raise ConversionError("OpenAPI document has no components.schemas object")
        except (OSError, json.JSONDecodeError, ConversionError) as exc:
            messagebox.showerror("Could not load OpenAPI file", str(exc))
            self.status.set("OpenAPI file could not be loaded.")
            return

        names = sorted(schemas)
        self.schema_names = names
        self.schema_list.delete(0, "end")
        for name in names:
            self.schema_list.insert("end", name)
        self.schema_list.selection_set(0, "end")
        self.status.set(f"Loaded {len(names)} schema(s).")

    def selected_schemas(self) -> Iterable[str] | None:
        indexes = self.schema_list.curselection()
        if not indexes:
            return None
        names = [self.schema_list.get(index) for index in indexes]
        all_names = list(getattr(self, "schema_names", names))
        if len(names) == len(all_names):
            return None
        return names

    def convert(self) -> None:
        input_text = self.input_path.get().strip()
        output_text = self.output_path.get().strip()
        if not input_text:
            messagebox.showwarning("OpenAPI file", "Select an OpenAPI JSON file.")
            return
        if not output_text:
            messagebox.showwarning("Output file", "Enter or choose an output JSON file.")
            return

        try:
            indent = int(self.indent.get())
            if indent < 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid indent", "Indent must be a whole number from 0 to 8.")
            return

        try:
            output = convert_openapi_file(
                input_text,
                output_text,
                prefix=self.prefix.get().strip(),
                include_schemas=self.selected_schemas(),
                indent=indent,
                folder=self.udt_folder.get().strip(),
            )
            jython_output = None
            if self.jython_output_path.get().strip():
                jython_output = generate_jython_project_file(
                    input_text,
                    self.jython_output_path.get().strip(),
                    project_name=self.project_name.get().strip() or "OpenApi",
                    class_name=self.jython_class.get().strip() or "OpenApiClient",
                    tag_provider=self.tag_provider.get().strip() or "default",
                    tag_root=self.tag_root.get().strip(),
                    base_url=self.api_base_url.get().strip() or "http://localhost",
                    prefix=self.prefix.get().strip(),
                    folder=self.udt_folder.get().strip(),
                    include_schemas=self.selected_schemas(),
                )
        except ConversionError as exc:
            messagebox.showerror("Conversion failed", str(exc))
            self.status.set("Conversion failed.")
            return

        message = f"Wrote Ignition UDT JSON:\n{output}"
        if jython_output:
            message += f"\nWrote Ignition Jython:\n{jython_output}"
        self.status.set(message.replace("\n", " "))
        messagebox.showinfo("Conversion complete", message)


def main() -> int:
    root = tk.Tk()
    OpenApiIgnitionGui(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

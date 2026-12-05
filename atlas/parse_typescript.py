"""TypeScript / JavaScript source extraction with tree-sitter.

`.ts`/`.mts`/`.cts` use the TypeScript grammar. `.tsx`, `.jsx`, `.js`,
`.mjs`, and `.cjs` use the TSX grammar so JSX parses without false errors.
"""

from __future__ import annotations

import tree_sitter_typescript
from tree_sitter import Language, Parser

from atlas.graph import (
    Binding,
    CallSite,
    ImportRecord,
    ParseFailure,
    ParsedFile,
    collapse_whitespace,
    end_line,
    symbol_record,
)

TS_LANGUAGE = Language(tree_sitter_typescript.language_typescript())
TSX_LANGUAGE = Language(tree_sitter_typescript.language_tsx())

TSX_SUFFIXES = {".tsx", ".jsx", ".js", ".mjs", ".cjs"}
DECLARATIONS = {
    "function_declaration",
    "class_declaration",
    "abstract_class_declaration",
    "lexical_declaration",
    "variable_declaration",
}
MODIFIERS = {"static", "async", "get", "set", "abstract", "override", "readonly"}


def _text(node) -> str:
    raw = node.text
    return raw.decode("utf-8") if raw else ""


def _first_error(node):
    if node.is_error or node.is_missing:
        return node
    for child in node.children:
        if child.has_error or child.is_error or child.is_missing:
            found = _first_error(child)
            if found is not None:
                return found
    return None


def _parse_failure(root) -> ParseFailure:
    node = _first_error(root)
    if node is None:
        return ParseFailure("parse error")
    line = node.start_point.row + 1
    if node.is_missing:
        detail = f"expected {node.type}"
    elif node.is_error:
        detail = "unexpected syntax"
    else:
        detail = f"invalid {node.type}"
    return ParseFailure(detail, line)


def _string_value(node) -> str:
    for child in node.named_children:
        if child.type == "string_fragment":
            return _text(child)
    text = _text(node)
    if len(text) >= 2 and text[0] in "'\"" and text[-1] == text[0]:
        return text[1:-1]
    return text


class _TypeScriptExtractor:
    def __init__(self, path: str, text: str, root) -> None:
        self.path = path
        self.text = text
        self.root = root
        self.symbols: list[dict] = []
        self.used_ids: set[str] = set()
        self.imports: list[ImportRecord] = []
        self.bindings: dict[str, list[Binding]] = {}
        self.calls: list[CallSite] = []
        self.entries: list[dict] = []
        self.top_level_ids: dict[str, str] = {}

    def run(self) -> ParsedFile:
        self._visit_module(self.root)
        self._collect_cli_entries()
        self._mark_named_exports()
        self.entries.sort(key=lambda item: (item["kind"], item["name"], item["line"]))
        return ParsedFile(
            path=self.path,
            language="typescript" if self._typescript else "javascript",
            family="ts",
            lines=_line_count(self.text),
            imports=self.imports,
            bindings=self.bindings,
            symbols=self.symbols,
            calls=self.calls,
            entries=self.entries,
        )

    _typescript = True

    # -- module -------------------------------------------------------

    def _visit_module(self, node) -> None:
        for child in node.named_children:
            if child.type == "import_statement":
                self._collect_import(child)
            elif child.type == "export_statement":
                self._collect_export(child)
            elif child.type in DECLARATIONS:
                self._collect_declaration(child, exported=False, default=False)
            elif child.type in ("interface_declaration", "type_alias_declaration", "enum_declaration"):
                continue

    def _add_binding(self, local: str, binding: Binding) -> None:
        bucket = self.bindings.setdefault(local, [])
        if binding not in bucket:
            bucket.append(binding)

    def _collect_import(self, node) -> None:
        source_node = node.child_by_field_name("source")
        if source_node is None:
            return
        module = _string_value(source_node)
        names: list[str] = []
        clause = next(
            (child for child in node.named_children if child.type == "import_clause"),
            None,
        )
        if clause is not None:
            for child in clause.named_children:
                if child.type == "identifier":
                    names.append("default")
                    self._add_binding(
                        _text(child), Binding(module=module, name="default")
                    )
                elif child.type == "namespace_import":
                    identifier = next(
                        (
                            item
                            for item in child.named_children
                            if item.type == "identifier"
                        ),
                        None,
                    )
                    if identifier is not None:
                        names.append("*")
                        self._add_binding(
                            _text(identifier),
                            Binding(module=module, name=None, namespace=True),
                        )
                elif child.type == "named_imports":
                    for specifier in child.named_children:
                        if specifier.type != "import_specifier":
                            continue
                        name_node = specifier.child_by_field_name("name")
                        if name_node is None:
                            continue
                        imported = _text(name_node)
                        alias = specifier.child_by_field_name("alias")
                        local = _text(alias) if alias is not None else imported
                        names.append(imported)
                        self._add_binding(
                            local, Binding(module=module, name=imported)
                        )
        self.imports.append(
            ImportRecord(
                module=module,
                names=tuple(names),
                line=node.start_point.row + 1,
            )
        )

    def _collect_export(self, node) -> None:
        default = any(child.type == "default" for child in node.children)
        declaration = node.child_by_field_name("declaration")
        value = node.child_by_field_name("value")
        source_node = node.child_by_field_name("source")
        export_clause = next(
            (
                child
                for child in node.named_children
                if child.type == "export_clause"
            ),
            None,
        )

        if declaration is not None:
            self._collect_declaration(
                declaration, exported=True, default=default
            )
            return
        if export_clause is not None:
            names: list[str] = []
            for specifier in export_clause.named_children:
                if specifier.type != "export_specifier":
                    continue
                name_node = specifier.child_by_field_name("name")
                if name_node is None:
                    continue
                local = _text(name_node)
                alias = specifier.child_by_field_name("alias")
                exported_name = _text(alias) if alias is not None else local
                names.append(exported_name)
                target = None if source_node is not None else self.top_level_ids.get(local)
                self._add_entry("export", exported_name, target, node)
            if source_node is not None:
                self.imports.append(
                    ImportRecord(
                        module=_string_value(source_node),
                        names=tuple(names),
                        line=node.start_point.row + 1,
                    )
                )
            return
        if default and value is not None:
            target = (
                self.top_level_ids.get(_text(value))
                if value.type == "identifier"
                else None
            )
            self._add_entry("export", "default", target, node)
            return
        if source_node is not None:
            self.imports.append(
                ImportRecord(
                    module=_string_value(source_node),
                    names=("*",),
                    line=node.start_point.row + 1,
                )
            )
            return
        if any(child.type == "=" for child in node.children):
            identifier = next(
                (
                    child
                    for child in node.named_children
                    if child.type == "identifier"
                ),
                None,
            )
            target = self.top_level_ids.get(_text(identifier)) if identifier else None
            self._add_entry("export", "default", target, node)

    def _collect_declaration(
        self, node, exported: bool, default: bool
    ) -> None:
        if node.type == "function_declaration":
            self._collect_function(node, exported, default)
        elif node.type in ("class_declaration", "abstract_class_declaration"):
            self._collect_class(node, exported, default)
        elif node.type in ("lexical_declaration", "variable_declaration"):
            self._collect_variables(node, exported, default)
        elif node.type in ("interface_declaration", "type_alias_declaration", "enum_declaration"):
            if exported:
                name_node = node.child_by_field_name("name")
                if name_node is not None:
                    self._add_entry(
                        "export",
                        "default" if default else _text(name_node),
                        None,
                        node,
                    )
        elif node.type == "ambient_declaration":
            for child in node.named_children:
                if child.type == "class_declaration":
                    self._collect_class(child, exported, default)
                elif child.type == "function_signature":
                    name_node = child.child_by_field_name("name")
                    if name_node is not None:
                        self._add_entry(
                            "export",
                            "default" if default else _text(name_node),
                            None,
                            child,
                        )

    def _collect_function(self, node, exported: bool, default: bool) -> None:
        name_node = node.child_by_field_name("name")
        if name_node is None:
            if default:
                self._add_entry("export", "default", f"file:{self.path}", node)
            return
        name = _text(name_node)
        async_prefix = "async " if any(
            child.type == "async" for child in node.children
        ) else ""
        params = self._parameters(node)
        return_type = node.child_by_field_name("return_type")
        signature = (
            f"{self._export_prefix(exported, default)}{async_prefix}"
            f"function {name}{params}"
            f"{collapse_whitespace(_text(return_type)) if return_type is not None else ''}"
        )
        symbol_id = self._add_symbol(
            kind="function",
            name=name,
            qualified=name,
            node=node,
            signature=signature,
            exported=exported,
            parent_kind="module",
        )
        if exported:
            self._add_entry(
                "export", "default" if default else name, symbol_id, node
            )
        body = node.child_by_field_name("body")
        if body is not None:
            self._collect_calls(body, symbol_id)

    def _collect_class(self, node, exported: bool, default: bool) -> None:
        name_node = node.child_by_field_name("name")
        if name_node is None:
            if default:
                self._add_entry("export", "default", f"file:{self.path}", node)
            return
        name = _text(name_node)
        abstract = "abstract " if node.type == "abstract_class_declaration" else ""
        heritage = node.child_by_field_name("class_heritage")
        if heritage is None:
            heritage = next(
                (
                    child
                    for child in node.named_children
                    if child.type == "class_heritage"
                ),
                None,
            )
        signature = (
            f"{self._export_prefix(exported, default)}{abstract}class {name}"
            f"{' ' + collapse_whitespace(_text(heritage)) if heritage is not None else ''}"
        )
        symbol_id = self._add_symbol(
            kind="class",
            name=name,
            qualified=name,
            node=node,
            signature=signature,
            exported=exported,
            parent_kind="module",
        )
        if exported:
            self._add_entry(
                "export", "default" if default else name, symbol_id, node
            )
        body = node.child_by_field_name("body")
        if body is not None:
            self._collect_class_body(body, name)

    def _collect_class_body(self, body, class_name: str) -> None:
        for child in body.named_children:
            if child.type == "method_definition":
                self._collect_method(child, class_name)
            elif child.type == "public_field_definition":
                value = child.child_by_field_name("value")
                name_node = child.child_by_field_name("name")
                if (
                    value is not None
                    and name_node is not None
                    and value.type in ("arrow_function", "function_expression")
                ):
                    self._collect_field_function(child, name_node, value, class_name)
            elif child.type in ("class_declaration", "abstract_class_declaration"):
                self._collect_class(child, exported=False, default=False)

    def _collect_method(self, node, class_name: str) -> None:
        name_node = node.child_by_field_name("name")
        if name_node is None:
            return
        name = _text(name_node)
        modifiers: list[str] = []
        for child in node.children:
            if child is name_node or child.type == "name":
                break
            if child.type in MODIFIERS or child.type == "accessibility_modifier":
                modifiers.append(collapse_whitespace(_text(child)))
        prefix = f"{' '.join(modifiers)} " if modifiers else ""
        params = self._parameters(node)
        return_type = node.child_by_field_name("return_type")
        signature = (
            f"{prefix}{name}{params}"
            f"{collapse_whitespace(_text(return_type)) if return_type is not None else ''}"
        )
        qualified = f"{class_name}.{name}"
        symbol_id = self._add_symbol(
            kind="method",
            name=name,
            qualified=qualified,
            node=node,
            signature=signature,
            exported=False,
            parent_kind="class",
        )
        body = node.child_by_field_name("body")
        if body is not None:
            self._collect_calls(body, symbol_id)

    def _collect_field_function(self, node, name_node, value, class_name: str) -> None:
        name = _text(name_node)
        modifiers: list[str] = []
        for child in node.children:
            if child is name_node or child.type == "name":
                break
            if child.type in MODIFIERS or child.type == "accessibility_modifier":
                modifiers.append(collapse_whitespace(_text(child)))
        prefix = f"{' '.join(modifiers)} " if modifiers else ""
        signature = f"{prefix}{name} = {self._arrow_signature(value)}"
        symbol_id = self._add_symbol(
            kind="method",
            name=name,
            qualified=f"{class_name}.{name}",
            node=node,
            signature=signature,
            exported=False,
            parent_kind="class",
        )
        body = value.child_by_field_name("body")
        if body is not None:
            self._collect_calls(body, symbol_id)

    def _collect_variables(self, node, exported: bool, default: bool) -> None:
        kind_node = node.child_by_field_name("kind")
        if kind_node is not None:
            kind = _text(kind_node)
        elif node.children and node.children[0].type in ("const", "let", "var"):
            kind = node.children[0].type
        else:
            kind = "const"
        for declarator in node.named_children:
            if declarator.type != "variable_declarator":
                continue
            name_node = declarator.child_by_field_name("name")
            value = declarator.child_by_field_name("value")
            if name_node is None or name_node.type != "identifier":
                continue
            name = _text(name_node)
            if value is not None and value.type == "arrow_function":
                signature = (
                    f"{self._export_prefix(exported, default)}"
                    f"{kind} {name} = {self._arrow_signature(value)}"
                )
                symbol_id = self._add_symbol(
                    kind="function",
                    name=name,
                    qualified=name,
                    node=declarator,
                    signature=signature,
                    exported=exported,
                    parent_kind="module",
                )
                if exported:
                    self._add_entry(
                        "export", "default" if default else name, symbol_id, declarator
                    )
                body = value.child_by_field_name("body")
                if body is not None:
                    self._collect_calls(body, symbol_id)
            elif value is not None and value.type == "function_expression":
                async_prefix = (
                    "async "
                    if any(child.type == "async" for child in value.children)
                    else ""
                )
                signature = (
                    f"{self._export_prefix(exported, default)}"
                    f"{kind} {name} = {async_prefix}function{self._parameters(value)}"
                    f"{self._return_type(value)}"
                )
                symbol_id = self._add_symbol(
                    kind="function",
                    name=name,
                    qualified=name,
                    node=declarator,
                    signature=signature,
                    exported=exported,
                    parent_kind="module",
                )
                if exported:
                    self._add_entry(
                        "export", "default" if default else name, symbol_id, declarator
                    )
                body = value.child_by_field_name("body")
                if body is not None:
                    self._collect_calls(body, symbol_id)
            elif exported:
                self._add_entry(
                    "export", "default" if default else name, None, declarator
                )

    # -- signatures ---------------------------------------------------

    def _export_prefix(self, exported: bool, default: bool) -> str:
        if default:
            return "export default "
        return "export " if exported else ""

    def _parameters(self, node) -> str:
        parameters = node.child_by_field_name("parameters")
        if parameters is not None:
            return collapse_whitespace(_text(parameters))
        parameter = node.child_by_field_name("parameter")
        if parameter is not None:
            return collapse_whitespace(_text(parameter))
        return "()"

    def _return_type(self, node) -> str:
        return_type = node.child_by_field_name("return_type")
        return (
            collapse_whitespace(_text(return_type))
            if return_type is not None
            else ""
        )

    def _arrow_signature(self, node) -> str:
        async_prefix = (
            "async "
            if any(child.type == "async" for child in node.children)
            else ""
        )
        return f"{async_prefix}{self._parameters(node)}{self._return_type(node)} =>"

    # -- symbols and calls --------------------------------------------

    def _add_symbol(
        self,
        *,
        kind: str,
        name: str,
        qualified: str,
        node,
        signature: str,
        exported: bool,
        parent_kind: str,
    ) -> str:
        record = symbol_record(
            path=self.path,
            kind=kind,
            name=name,
            qualified_name=qualified,
            line=node.start_point.row + 1,
            end_line=end_line(node),
            signature=signature,
            exported=exported,
        )
        symbol_id = record["id"]
        if symbol_id in self.used_ids:
            symbol_id = f"{symbol_id}@{record['line']}"
            record["id"] = symbol_id
        self.used_ids.add(symbol_id)
        self.symbols.append(record)
        if parent_kind == "module":
            self.top_level_ids.setdefault(name, symbol_id)
        return symbol_id

    def _add_entry(
        self, kind: str, name: str, target: str | None, node
    ) -> None:
        self.entries.append(
            {
                "kind": kind,
                "name": name,
                "target": target,
                "path": self.path,
                "line": node.start_point.row + 1,
            }
        )

    def _mark_named_exports(self) -> None:
        targets = {
            entry["target"]
            for entry in self.entries
            if entry["kind"] == "export" and entry["target"]
        }
        for symbol in self.symbols:
            if symbol["id"] in targets:
                symbol["exported"] = True

    def _collect_calls(self, node, symbol_id: str) -> None:
        for child in node.named_children:
            if child.type in ("function_declaration", "class_declaration", "abstract_class_declaration"):
                continue
            if child.type == "call_expression":
                self._add_call(child, symbol_id)
            elif child.type == "new_expression":
                self._add_new(child, symbol_id)
            self._collect_calls(child, symbol_id)

    def _collect_cli_entries(self) -> None:
        command_calls: list[tuple[object, str]] = []
        actions: dict[tuple[int, int], str] = {}
        for call in self._all_calls(self.root):
            function = call.child_by_field_name("function")
            if function is None or function.type != "member_expression":
                continue
            prop = function.child_by_field_name("property")
            obj = function.child_by_field_name("object")
            if prop is None or obj is None:
                continue
            prop_name = _text(prop)
            if (
                prop_name == "command"
                and obj.type == "identifier"
                and _text(obj) in {"program", "cli"}
            ):
                name = self._first_string_argument(call)
                if name is not None:
                    command_calls.append((call, name))
            elif prop_name == "action":
                handler = self._first_identifier_argument(call)
                if handler is not None:
                    root = self._command_root(obj)
                    if root is not None:
                        actions[(root.start_byte, root.end_byte)] = handler

        seen: set[tuple[str, int]] = set()
        for call, name in command_calls:
            key = (name, call.start_point.row + 1)
            if key in seen:
                continue
            seen.add(key)
            handler = actions.get((call.start_byte, call.end_byte))
            target = self.top_level_ids.get(handler) if handler else None
            self._add_entry("cli", name, target or f"file:{self.path}", call)

    def _all_calls(self, node):
        for child in node.named_children:
            if child.type == "call_expression":
                yield child
            yield from self._all_calls(child)

    def _command_root(self, node):
        while node is not None and node.type == "call_expression":
            function = node.child_by_field_name("function")
            if function is None or function.type != "member_expression":
                return None
            prop = function.child_by_field_name("property")
            obj = function.child_by_field_name("object")
            if prop is None or obj is None:
                return None
            if (
                _text(prop) == "command"
                and obj.type == "identifier"
                and _text(obj) in {"program", "cli"}
            ):
                return node
            node = obj
        return None

    def _first_string_argument(self, call) -> str | None:
        arguments = call.child_by_field_name("arguments")
        if arguments is None:
            return None
        for argument in arguments.named_children:
            return _string_value(argument) if argument.type == "string" else None
        return None

    def _first_identifier_argument(self, call) -> str | None:
        arguments = call.child_by_field_name("arguments")
        if arguments is None:
            return None
        for argument in arguments.named_children:
            return _text(argument) if argument.type == "identifier" else None
        return None

    def _add_call(self, node, symbol_id: str) -> None:
        function = node.child_by_field_name("function")
        if function is None:
            return
        receiver, name = self._callee(function)
        if name is None:
            return
        self.calls.append(
            CallSite(
                caller_id=symbol_id,
                name=name,
                line=node.start_point.row + 1,
                arguments=self._arguments(node),
                receiver=receiver,
            )
        )

    def _add_new(self, node, symbol_id: str) -> None:
        constructor = node.child_by_field_name("constructor")
        if constructor is None:
            return
        receiver, name = self._callee(constructor)
        if name is None:
            return
        self.calls.append(
            CallSite(
                caller_id=symbol_id,
                name=name,
                line=node.start_point.row + 1,
                arguments=self._arguments(node),
                receiver=receiver,
                kind="new",
            )
        )

    def _callee(self, node) -> tuple[str | None, str | None]:
        if node.type == "identifier":
            return None, _text(node)
        if node.type == "member_expression":
            prop = node.child_by_field_name("property")
            obj = node.child_by_field_name("object")
            if prop is None or obj is None:
                return None, None
            return collapse_whitespace(_text(obj)), _text(prop)
        return None, None

    def _arguments(self, node) -> tuple[str, ...]:
        arguments = node.child_by_field_name("arguments")
        if arguments is None:
            return ()
        return tuple(
            collapse_whitespace(_text(child))
            for child in arguments.named_children
        )


def _line_count(text: str) -> int:
    if not text:
        return 0
    return text.count("\n") + (0 if text.endswith("\n") else 1)


def parse_typescript(path: str, text: str, suffix: str) -> ParsedFile:
    """Parse one TS/JS file with the grammar selected by extension."""

    language = TSX_LANGUAGE if suffix in TSX_SUFFIXES else TS_LANGUAGE
    parser = Parser(language)
    tree = parser.parse(text.encode("utf-8"))
    root = tree.root_node
    if root.has_error:
        raise _parse_failure(root)
    extractor = _TypeScriptExtractor(path, text, root)
    extractor._typescript = suffix not in {".js", ".jsx", ".mjs", ".cjs"}
    return extractor.run()

"""Python source extraction with tree-sitter.

Only the pinned Python grammar is used. Extraction is source-faithful: the
signature is assembled from the definition tokens, never reconstructed from a
type model.
"""

from __future__ import annotations

import ast

import tree_sitter_python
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

PY_LANGUAGE = Language(tree_sitter_python.language())

DEFINITION_TYPES = {
    "function_definition",
    "class_definition",
    "decorated_definition",
}
HTTP_METHODS = {"get", "post", "put", "patch", "delete", "options", "head", "trace"}
CLI_FACTORIES = {"Typer", "Group"}
ROUTE_FACTORIES = {"FastAPI", "Flask", "Blueprint", "APIRouter", "Router"}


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


def _decode_string(node) -> str | None:
    try:
        value = ast.literal_eval(_text(node))
    except (ValueError, SyntaxError):
        return None
    return value if isinstance(value, str) else None


class _PythonExtractor:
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
        self.all_names: set[str] = set()
        self.all_lines: dict[str, int] = {}
        self.top_level_ids: dict[str, str] = {}
        self.cli_objects: set[str] = set()
        self.route_objects: set[str] = set()
        self.decorator_targets: list[tuple[list, str, str]] = []

    def run(self) -> ParsedFile:
        self._collect_module_facts()
        self._visit_block(self.root, scope=[], parent_kind="module")
        self._collect_decorator_entries()
        self._collect_argparse_entries()
        self._collect_all_entries()
        self.entries.sort(key=lambda item: (item["kind"], item["name"], item["line"]))
        return ParsedFile(
            path=self.path,
            language="python",
            family="python",
            lines=_line_count(self.text),
            imports=self.imports,
            bindings=self.bindings,
            symbols=self.symbols,
            calls=self.calls,
            entries=self.entries,
        )

    # -- module facts -------------------------------------------------

    def _walk_module(self, node):
        for child in node.named_children:
            if child.type in DEFINITION_TYPES:
                continue
            yield child
            if child.type in {
                "if_statement",
                "try_statement",
                "with_statement",
                "block",
                "elif_clause",
                "except_clause",
                "else_clause",
                "finally_clause",
            }:
                yield from self._walk_module(child)

    def _collect_module_facts(self) -> None:
        for node in self._walk_module(self.root):
            if node.type in ("import_statement", "import_from_statement"):
                self._collect_import(node)
            elif node.type == "expression_statement":
                self._collect_expression_statement(node)
            elif node.type in ("assignment", "augmented_assignment"):
                self._collect_assignment(node)

    def _collect_expression_statement(self, node) -> None:
        for child in node.named_children:
            if child.type in ("assignment", "augmented_assignment"):
                self._collect_assignment(child)

    def _collect_assignment(self, node) -> None:
        left = node.child_by_field_name("left")
        right = node.child_by_field_name("right")
        if left is None:
            return
        left_text = _text(left)
        if left_text == "__all__" and right is not None:
            if right.type in ("list", "tuple"):
                for item in right.named_children:
                    if item.type == "string":
                        value = _decode_string(item)
                        if value is not None:
                            self.all_names.add(value)
                            self.all_lines.setdefault(
                                value, node.start_point.row + 1
                            )
            return
        if (
            left.type == "identifier"
            and right is not None
            and right.type == "call"
            and node.type == "assignment"
        ):
            factory = _call_function_name(right)
            if factory in CLI_FACTORIES:
                self.cli_objects.add(left_text)
            elif factory in ROUTE_FACTORIES:
                self.route_objects.add(left_text)

    def _add_binding(self, local: str, binding: Binding) -> None:
        bucket = self.bindings.setdefault(local, [])
        if binding not in bucket:
            bucket.append(binding)

    def _collect_import(self, node) -> None:
        if node.type == "import_statement":
            for imported in node.children_by_field_name("name"):
                module = _text(imported)
                local = module.split(".")[0]
                if imported.type == "aliased_import":
                    alias = imported.child_by_field_name("alias")
                    name_node = imported.child_by_field_name("name")
                    if name_node is not None:
                        module = _text(name_node)
                    if alias is not None:
                        local = _text(alias)
                if module == "__future__":
                    continue
                self._add_binding(local, Binding(module=module, namespace=True))
                self.imports.append(
                    ImportRecord(
                        module=module,
                        names=(),
                        line=node.start_point.row + 1,
                    )
                )
            return

        if node.type != "import_from_statement":
            return
        module_node = node.child_by_field_name("module_name")
        module = _text(module_node) if module_node is not None else ""
        if module == "__future__":
            return
        imported_names: list[str] = []
        for imported in node.children_by_field_name("name"):
            imported_text = _text(imported)
            local = imported_text.split(".")[-1]
            if imported.type == "aliased_import":
                alias = imported.child_by_field_name("alias")
                name_node = imported.child_by_field_name("name")
                if name_node is not None:
                    imported_text = _text(name_node)
                if alias is not None:
                    local = _text(alias)
            imported_names.append(imported_text)
            self._add_binding(local, Binding(module=module, name=imported_text))
        wildcard = any(child.type == "wildcard_import" for child in node.named_children)
        if wildcard:
            imported_names.append("*")
        self.imports.append(
            ImportRecord(
                module=module,
                names=tuple(imported_names),
                line=node.start_point.row + 1,
            )
        )

    # -- definitions --------------------------------------------------

    def _visit_block(self, node, scope: list[str], parent_kind: str) -> None:
        for child in node.named_children:
            if child.type in ("comment",):
                continue
            if child.type == "decorated_definition":
                decorators = [
                    _text(item)
                    for item in child.named_children
                    if item.type == "decorator"
                ]
                decorator_nodes = [
                    item
                    for item in child.named_children
                    if item.type == "decorator"
                ]
                definition = child.child_by_field_name("definition")
                if definition is not None:
                    self._visit_definition(
                        definition,
                        decorators,
                        decorator_nodes,
                        scope,
                        parent_kind,
                    )
            elif child.type in ("function_definition", "class_definition"):
                self._visit_definition(child, [], [], scope, parent_kind)

    def _visit_definition(
        self,
        node,
        decorators: list[str],
        decorator_nodes: list,
        scope: list[str],
        parent_kind: str,
    ) -> None:
        name_node = node.child_by_field_name("name")
        if name_node is None:
            return
        name = _text(name_node)
        qualified = ".".join([*scope, name])
        line = node.start_point.row + 1
        finish = end_line(node)
        body = node.child_by_field_name("body")

        if node.type == "class_definition":
            kind = "class"
            signature = f"class {name}"
            superclasses = node.child_by_field_name("superclasses")
            if superclasses is not None:
                signature += collapse_whitespace(_text(superclasses))
            exported = parent_kind == "module" and name in self.all_names
            record = symbol_record(
                path=self.path,
                kind=kind,
                name=name,
                qualified_name=qualified,
                line=line,
                end_line=finish,
                signature=signature,
                exported=exported,
                decorators=tuple(collapse_whitespace(item) for item in decorators),
            )
            self._add_symbol(record, parent_kind)
            if body is not None:
                self._visit_block(body, scope=[*scope, name], parent_kind="class")
            return

        kind = "method" if parent_kind == "class" else "function"
        prefix = "async " if any(child.type == "async" for child in node.children) else ""
        params = node.child_by_field_name("parameters")
        params_text = collapse_whitespace(_text(params)) if params is not None else "()"
        signature = f"{prefix}def {name}{params_text}"
        return_type = node.child_by_field_name("return_type")
        if return_type is not None:
            signature += f" -> {collapse_whitespace(_text(return_type))}"
        exported = parent_kind == "module" and name in self.all_names
        record = symbol_record(
            path=self.path,
            kind=kind,
            name=name,
            qualified_name=qualified,
            line=line,
            end_line=finish,
            signature=signature,
            exported=exported,
            decorators=tuple(collapse_whitespace(item) for item in decorators),
        )
        symbol_id = self._add_symbol(record, parent_kind)
        if decorator_nodes:
            self.decorator_targets.append((decorator_nodes, symbol_id, name))
        if body is not None:
            self._collect_calls(body, symbol_id)
            self._visit_block(body, scope=[*scope, name], parent_kind="function")

    def _add_symbol(self, record: dict, parent_kind: str) -> str:
        symbol_id = record["id"]
        if symbol_id in self.used_ids:
            symbol_id = f"{symbol_id}@{record['line']}"
            record["id"] = symbol_id
        self.used_ids.add(symbol_id)
        self.symbols.append(record)
        if parent_kind == "module":
            self.top_level_ids.setdefault(record["name"], symbol_id)
        return symbol_id

    # -- calls --------------------------------------------------------

    def _collect_calls(self, node, symbol_id: str) -> None:
        for child in node.named_children:
            if child.type in DEFINITION_TYPES:
                continue
            if child.type == "call":
                self._add_call(child, symbol_id)
            self._collect_calls(child, symbol_id)

    def _add_call(self, node, symbol_id: str) -> None:
        function = node.child_by_field_name("function")
        if function is None:
            return
        receiver: str | None = None
        if function.type == "identifier":
            name = _text(function)
        elif function.type == "attribute":
            attribute = function.child_by_field_name("attribute")
            obj = function.child_by_field_name("object")
            if attribute is None or obj is None:
                return
            name = _text(attribute)
            receiver = collapse_whitespace(_text(obj))
        else:
            return
        arguments_node = node.child_by_field_name("arguments")
        arguments: list[str] = []
        if arguments_node is not None:
            arguments = [
                collapse_whitespace(_text(child))
                for child in arguments_node.named_children
            ]
        self.calls.append(
            CallSite(
                caller_id=symbol_id,
                name=name,
                line=node.start_point.row + 1,
                arguments=tuple(arguments),
                receiver=receiver,
            )
        )

    # -- entries ------------------------------------------------------

    def _collect_decorator_entries(self) -> None:
        for decorators, symbol_id, function_name in self.decorator_targets:
            for decorator in decorators:
                call = next(
                    (child for child in decorator.named_children if child.type == "call"),
                    None,
                )
                if call is None:
                    continue
                function = call.child_by_field_name("function")
                if function is None or function.type != "attribute":
                    continue
                attribute = function.child_by_field_name("attribute")
                obj = function.child_by_field_name("object")
                if attribute is None or obj is None:
                    continue
                attribute_name = _text(attribute)
                object_name = _text(obj)
                line = decorator.start_point.row + 1
                is_cli = object_name in self.cli_objects or object_name == "click"
                if attribute_name in {"command", "group"} and is_cli:
                    command_name = self._first_string_arg(call) or function_name
                    self.entries.append(
                        {
                            "kind": "cli",
                            "name": command_name,
                            "target": symbol_id,
                            "path": self.path,
                            "line": line,
                        }
                    )
                elif (
                    attribute_name in HTTP_METHODS or attribute_name == "route"
                ) and object_name in self.route_objects:
                    route_path = self._first_string_arg(call)
                    if route_path is None:
                        continue
                    if attribute_name == "route":
                        methods = self._methods_arg(call) or ["ROUTE"]
                    else:
                        methods = [attribute_name.upper()]
                    for method in methods:
                        self.entries.append(
                            {
                                "kind": "route",
                                "name": f"{method} {route_path}",
                                "target": symbol_id,
                                "path": self.path,
                                "line": line,
                            }
                        )

    def _collect_argparse_entries(self) -> None:
        calls = list(self._all_calls(self.root))
        commands: list[tuple[str, int]] = []
        handlers: list[str] = []
        for call in calls:
            function = call.child_by_field_name("function")
            if function is None or function.type != "attribute":
                continue
            attribute = function.child_by_field_name("attribute")
            if attribute is None:
                continue
            attribute_name = _text(attribute)
            if attribute_name == "add_parser":
                command = self._first_string_arg(call)
                if command is not None:
                    commands.append((command, call.start_point.row + 1))
            elif attribute_name == "set_defaults":
                arguments = call.child_by_field_name("arguments")
                if arguments is None:
                    continue
                for argument in arguments.named_children:
                    if argument.type != "keyword_argument":
                        continue
                    name_node = argument.child_by_field_name("name")
                    value_node = argument.child_by_field_name("value")
                    if (
                        name_node is not None
                        and _text(name_node) == "func"
                        and value_node is not None
                        and value_node.type == "identifier"
                    ):
                        handlers.append(_text(value_node))
        target = f"file:{self.path}"
        if len(commands) == 1 and len(handlers) == 1:
            target = self.top_level_ids.get(handlers[0], target)
        for command, line in commands:
            self.entries.append(
                {
                    "kind": "cli",
                    "name": command,
                    "target": target,
                    "path": self.path,
                    "line": line,
                }
            )

    def _collect_all_entries(self) -> None:
        for name in sorted(self.all_names):
            target = self.top_level_ids.get(name)
            self.entries.append(
                {
                    "kind": "export",
                    "name": name,
                    "target": target,
                    "path": self.path,
                    "line": self.all_lines.get(name, 1),
                }
            )

    def _all_calls(self, node):
        for child in node.named_children:
            if child.type == "call":
                yield child
            yield from self._all_calls(child)

    def _first_string_arg(self, call) -> str | None:
        arguments = call.child_by_field_name("arguments")
        if arguments is None:
            return None
        for argument in arguments.named_children:
            if argument.type == "string":
                return _decode_string(argument)
            if argument.type == "keyword_argument":
                break
        return None

    def _methods_arg(self, call) -> list[str]:
        arguments = call.child_by_field_name("arguments")
        if arguments is None:
            return []
        for argument in arguments.named_children:
            if argument.type != "keyword_argument":
                continue
            name_node = argument.child_by_field_name("name")
            value_node = argument.child_by_field_name("value")
            if name_node is None or value_node is None:
                continue
            if _text(name_node) != "methods" or value_node.type not in ("list", "tuple"):
                continue
            methods = []
            for item in value_node.named_children:
                if item.type == "string":
                    value = _decode_string(item)
                    if value is not None:
                        methods.append(value.upper())
            return methods
        return []


def _call_function_name(call) -> str:
    function = call.child_by_field_name("function")
    if function is None:
        return ""
    if function.type == "identifier":
        return _text(function)
    if function.type == "attribute":
        attribute = function.child_by_field_name("attribute")
        if attribute is not None:
            return _text(attribute)
    return ""


def _line_count(text: str) -> int:
    if not text:
        return 0
    return text.count("\n") + (0 if text.endswith("\n") else 1)


def parse_python(path: str, text: str) -> ParsedFile:
    """Parse one Python file or raise :class:`ParseFailure`."""

    parser = Parser(PY_LANGUAGE)
    tree = parser.parse(text.encode("utf-8"))
    root = tree.root_node
    if root.has_error:
        raise _parse_failure(root)
    return _PythonExtractor(path, text, root).run()

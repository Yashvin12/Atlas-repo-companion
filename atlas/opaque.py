"""Conservative import extraction for Opaque Files.

Opaque Files never gain symbols or call edges. These line-anchored heuristics
record raw import specifiers only; they are deliberately not resolved to repo
paths, because cross-language resolution is exactly the fake edge v1 forbids.
"""

from __future__ import annotations

import re

from atlas.graph import ImportRecord

GO_SINGLE = re.compile(r'^\s*import\s+(?:"([^"\n]+)"|(?:[A-Za-z_]\w*|\.|_)\s+"([^"\n]+)")')
GO_BLOCK = re.compile(r'^\s*(?:(?:[A-Za-z_]\w*|\.|_)\s+)?"([^"\n]+)"\s*$')
GO_BLOCK_OPEN = re.compile(r"^\s*import\s*\(\s*$")
GO_BLOCK_CLOSE = re.compile(r"^\s*\)\s*$")
RUST_USE = re.compile(r"^\s*use\s+([A-Za-z_][A-Za-z0-9_:]*)")
RUST_MOD = re.compile(r"^\s*(?:pub\s+)?mod\s+([A-Za-z_]\w*)\s*;")
RUST_EXTERN = re.compile(r"^\s*extern\s+crate\s+([A-Za-z_]\w*)\s*;")
JAVA_IMPORT = re.compile(
    r"^\s*import\s+(?:static\s+)?([A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*(?:\.\*)?)\s*;"
)
C_INCLUDE = re.compile(r'^\s*#\s*include\s*[<"]([^>"\n]+)[>"]')
RUBY_REQUIRE = re.compile(r"^\s*require(?:_relative)?\s+['\"]([^'\"\n]+)['\"]")
RUBY_LOAD = re.compile(r"^\s*load\s+['\"]([^'\"\n]+)['\"]")
RUBY_AUTOLOAD = re.compile(
    r"^\s*autoload\s+:([A-Za-z_]\w*)\s*,\s*['\"]([^'\"\n]+)['\"]"
)
PY_FROM = re.compile(r"^\s*from\s+([A-Za-z_][\w.]*)\s+import\b")
PY_IMPORT = re.compile(r"^\s*import\s+([A-Za-z_][\w.]*)")
TS_IMPORT = re.compile(
    r"""^\s*import\s+(?:[^'"]*?\s+from\s+)?["']([^"']+)["']"""
)
TS_EXPORT_FROM = re.compile(r"""^\s*export\s+[^'"]*?\s+from\s+["']([^"']+)["']""")
TS_REQUIRE = re.compile(r"""require\(\s*["']([^"']+)["']\s*\)""")
PHP_USE = re.compile(r"^\s*use\s+([^;]+);")
PHP_INCLUDE = re.compile(
    r"^\s*(?:require|include)(?:_once)?\s*\(?\s*['\"]([^'\"]+)['\"]"
)
GENERIC_IMPORT = re.compile(
    r"^\s*(?:import|using|alias|use|require)\s+"
    r"(?:static\s+|qualified\s+)?([A-Za-z_][\w.*]*)"
)
QUOTED_IMPORT = re.compile(r"""^\s*import\s+["']([^"']+)["']""")
SHELL_SOURCE = re.compile(r"^\s*(?:source|\.)\s+([^\s;]+)")


def _append(records: list[ImportRecord], specifier: str | None, line: int) -> None:
    if not specifier:
        return
    specifier = specifier.strip()
    if not specifier:
        return
    records.append(ImportRecord(module=specifier, names=(), line=line))


def extract_imports(language: str, text: str) -> list[ImportRecord]:
    """Return deterministic, deduplicated import records for an Opaque File."""

    records: list[ImportRecord] = []
    go_block = False
    for line_number, line in enumerate(text.splitlines(), start=1):
        if language == "go":
            if GO_BLOCK_OPEN.match(line):
                go_block = True
                continue
            if go_block:
                if GO_BLOCK_CLOSE.match(line):
                    go_block = False
                    continue
                match = GO_BLOCK.match(line)
                if match:
                    _append(records, match.group(1), line_number)
                continue
            match = GO_SINGLE.match(line)
            if match:
                _append(records, match.group(1) or match.group(2), line_number)
        elif language == "rust":
            match = RUST_USE.match(line)
            if match:
                _append(records, match.group(1).rstrip(":"), line_number)
                continue
            match = RUST_MOD.match(line) or RUST_EXTERN.match(line)
            if match:
                _append(records, match.group(1), line_number)
        elif language == "java":
            match = JAVA_IMPORT.match(line)
            if match:
                _append(records, match.group(1), line_number)
        elif language in ("c", "cpp"):
            match = C_INCLUDE.match(line)
            if match:
                _append(records, match.group(1), line_number)
        elif language == "ruby":
            match = RUBY_REQUIRE.match(line) or RUBY_LOAD.match(line)
            if match:
                _append(records, match.group(1), line_number)
                continue
            match = RUBY_AUTOLOAD.match(line)
            if match:
                _append(records, match.group(2), line_number)
        elif language == "python":
            match = PY_FROM.match(line) or PY_IMPORT.match(line)
            if match and match.group(1) != "__future__":
                _append(records, match.group(1), line_number)
        elif language in ("typescript", "javascript"):
            match = TS_IMPORT.match(line) or TS_EXPORT_FROM.match(line)
            if match:
                _append(records, match.group(1), line_number)
                continue
            for match in TS_REQUIRE.finditer(line):
                _append(records, match.group(1), line_number)
        elif language == "php":
            match = PHP_USE.match(line) or PHP_INCLUDE.match(line)
            if match:
                _append(records, match.group(1), line_number)
        elif language in ("shell", "powershell"):
            match = SHELL_SOURCE.match(line)
            if match:
                _append(records, match.group(1), line_number)
        else:
            match = (
                GENERIC_IMPORT.match(line)
                or QUOTED_IMPORT.match(line)
            )
            if match:
                _append(records, match.group(1), line_number)

    deduped: dict[tuple[str, int], ImportRecord] = {}
    for record in records:
        deduped.setdefault((record.module, record.line), record)
    return [
        deduped[key]
        for key in sorted(deduped, key=lambda item: (item[1], item[0].encode("utf-8")))
    ]

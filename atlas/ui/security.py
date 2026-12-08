"""Path confinement and localhost-only request validation for Atlas UI."""

from __future__ import annotations

from pathlib import Path, PurePosixPath, PureWindowsPath


class PathSecurityError(PermissionError):
    """Raised when a requested path escapes the repository or hits forbidden dirs."""


def validate_repo_file(
    repo_root: Path,
    raw_path: str,
    *,
    forbidden_roots: tuple[str, ...] = (".atlas", ".git"),
) -> tuple[Path, str]:
    """Validate that `raw_path` stays inside `repo_root` and outside forbidden dirs."""

    if not isinstance(raw_path, str) or not raw_path.strip():
        raise PathSecurityError("Path must be a non-empty string.")

    stripped = raw_path.strip()
    if (
        stripped.startswith(("/", "\\"))
        or PureWindowsPath(stripped).is_absolute()
        or PurePosixPath(stripped).is_absolute()
    ):
        raise PathSecurityError("Absolute paths are not allowed.")
    if ":" in stripped.split("/", 1)[0].split("\\", 1)[0]:
        raise PathSecurityError("Drive-prefixed paths are not allowed.")

    posix_parts = [
        part for part in stripped.replace("\\", "/").split("/") if part not in ("", ".")
    ]
    if ".." in posix_parts:
        raise PathSecurityError("Path traversal ('..') is not allowed.")

    root_resolved = repo_root.resolve()
    candidate = root_resolved.joinpath(*posix_parts).resolve()
    if not candidate.is_relative_to(root_resolved):
        raise PathSecurityError("Path escapes repository root.")

    rel_parts = candidate.relative_to(root_resolved).parts
    if not rel_parts:
        raise PathSecurityError("Repository root itself is not a readable file.")
    if rel_parts[0] in forbidden_roots:
        raise PathSecurityError(f"Access to '{rel_parts[0]}/' is forbidden.")

    return candidate, PurePosixPath(*rel_parts).as_posix()


def read_source_slice(
    repo_root: Path,
    raw_path: str,
    *,
    start_line: int = 1,
    end_line: int | None = 250,
) -> dict:
    """Read a 1-indexed inclusive line range from a confined repository file."""

    target, rel_posix = validate_repo_file(repo_root, raw_path)
    if not target.exists():
        raise FileNotFoundError(f"File not found: {rel_posix}")
    if not target.is_file():
        raise IsADirectoryError(f"Path is not a file: {rel_posix}")
    if start_line < 1:
        raise ValueError("start_line must be >= 1")
    if end_line is not None and end_line < start_line:
        raise ValueError("end_line must be >= start_line")

    raw = target.read_bytes()
    if b"\x00" in raw[:8192]:
        return {
            "path": rel_posix,
            "binary": True,
            "start_line": 1,
            "end_line": 0,
            "total_lines": 0,
            "content": "",
        }

    lines = raw.decode("utf-8", errors="replace").splitlines()
    total_lines = len(lines)
    if total_lines == 0:
        return {
            "path": rel_posix,
            "binary": False,
            "start_line": start_line,
            "end_line": start_line - 1,
            "total_lines": 0,
            "content": "",
        }

    actual_end = min(total_lines if end_line is None else end_line, total_lines)
    selected = lines[start_line - 1 : actual_end]
    return {
        "path": rel_posix,
        "binary": False,
        "start_line": start_line,
        "end_line": actual_end if start_line <= total_lines else total_lines,
        "total_lines": total_lines,
        "content": "\n".join(selected),
    }


def is_local_host_header(host: str | None) -> bool:
    """Allow only loopback Host headers to prevent DNS rebinding."""

    if not host:
        return True
    hostname = host.split(":", 1)[0].strip().lower()
    return hostname in {"127.0.0.1", "localhost", "[::1]", "testserver"}

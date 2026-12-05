"""Deterministic freeze record generator and verifier for the Eval Suite."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_EVAL_DIR = Path(__file__).resolve().parent
DEFAULT_BASE_COMMIT = "844c39b"
FROZEN_FILES: tuple[str, ...] = (
    "eval/prompts.json",
    "eval/repos.json",
    "eval/rubric.json",
    "eval/tasks.json",
)


@dataclass(frozen=True, slots=True)
class FreezeVerificationResult:
    """Outcome of verifying `eval/FREEZE.json` against frozen files."""

    ok: bool
    status: str
    freeze_hash: str | None = None
    errors: tuple[str, ...] = ()
    drifted_files: tuple[str, ...] = ()
    unfreeze_reason: str | None = None
    reviewed_by: str | None = None


def _hash_lf_bytes(path: Path) -> str:
    """Return `sha256:<hex>` of UTF-8 file bytes normalized to LF."""

    normalized = path.read_bytes().replace(b"\r\n", b"\n")
    return f"sha256:{hashlib.sha256(normalized).hexdigest()}"


def _compute_freeze_hash(base_commit: str, files: dict[str, str]) -> str:
    """Return canonical `sha256:<hex>` over base commit pin and sorted file hashes."""

    payload = {
        "base_commit": base_commit,
        "files": {k: files[k] for k in sorted(files)},
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


def _non_empty_str(value: object) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        if stripped:
            return stripped
    return None


def compute_freeze_record(
    eval_dir: Path = DEFAULT_EVAL_DIR,
    *,
    base_commit: str = DEFAULT_BASE_COMMIT,
    status: str = "frozen",
    unfreeze_reason: str | None = None,
    reviewed_by: str | None = None,
) -> dict[str, Any]:
    """Compute a deterministic freeze record dict for the Eval Suite."""

    if status not in {"frozen", "unfrozen"}:
        raise ValueError(f"Unsupported freeze status: {status!r}")
    if status == "unfrozen" and (
        _non_empty_str(unfreeze_reason) is None or _non_empty_str(reviewed_by) is None
    ):
        raise ValueError(
            "Unfrozen record requires non-empty `unfreeze_reason` and `reviewed_by`."
        )

    files: dict[str, str] = {}
    for rel_path in sorted(FROZEN_FILES):
        target = eval_dir / Path(rel_path).name
        if not target.is_file():
            raise FileNotFoundError(f"Missing frozen file: {target}")
        files[rel_path] = _hash_lf_bytes(target)

    return {
        "schema_version": 1,
        "base_commit": base_commit,
        "status": status,
        "unfreeze_reason": _non_empty_str(unfreeze_reason) if status == "unfrozen" else None,
        "reviewed_by": _non_empty_str(reviewed_by) if status == "unfrozen" else None,
        "files": files,
        "freeze_hash": _compute_freeze_hash(base_commit, files),
    }


def write_freeze_record(
    eval_dir: Path = DEFAULT_EVAL_DIR,
    *,
    base_commit: str = DEFAULT_BASE_COMMIT,
    status: str = "frozen",
    unfreeze_reason: str | None = None,
    reviewed_by: str | None = None,
) -> Path:
    """Write `FREEZE.json` deterministically with LF line endings."""

    record = compute_freeze_record(
        eval_dir,
        base_commit=base_commit,
        status=status,
        unfreeze_reason=unfreeze_reason,
        reviewed_by=reviewed_by,
    )
    out_path = eval_dir / "FREEZE.json"
    rendered = json.dumps(record, indent=2) + "\n"
    out_path.write_bytes(rendered.encode("utf-8"))
    return out_path


def verify_freeze(
    eval_dir: Path = DEFAULT_EVAL_DIR,
    *,
    require_frozen: bool = False,
) -> FreezeVerificationResult:
    """Verify `FREEZE.json` integrity, file hashes, and unfreeze governance."""

    freeze_path = eval_dir / "FREEZE.json"
    if not freeze_path.is_file():
        return FreezeVerificationResult(
            ok=False,
            status="invalid",
            errors=(f"Missing freeze record: {freeze_path}",),
        )

    try:
        record = json.loads(freeze_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return FreezeVerificationResult(
            ok=False,
            status="invalid",
            errors=(f"Invalid FREEZE.json: {exc}",),
        )

    if not isinstance(record, dict):
        return FreezeVerificationResult(
            ok=False,
            status="invalid",
            errors=("FREEZE.json must be a JSON object.",),
        )

    errors: list[str] = []
    drifted: list[str] = []

    status = record.get("status")
    if status not in {"frozen", "unfrozen"}:
        errors.append(f"Invalid freeze status: {status!r}")

    recorded_freeze_hash = _non_empty_str(record.get("freeze_hash"))
    recorded_files = record.get("files")
    if not isinstance(recorded_files, dict) or set(recorded_files) != set(FROZEN_FILES):
        errors.append(
            f"FREEZE.json `files` must cover exactly {list(FROZEN_FILES)}."
        )
    else:
        for rel_path in sorted(FROZEN_FILES):
            target = eval_dir / Path(rel_path).name
            if not target.is_file():
                errors.append(f"Missing frozen file: {rel_path}")
                continue
            actual_digest = _hash_lf_bytes(target)
            if recorded_files.get(rel_path) != actual_digest:
                drifted.append(rel_path)

        base_commit = record.get("base_commit")
        if not isinstance(base_commit, str) or not base_commit.strip():
            errors.append("FREEZE.json missing non-empty `base_commit`.")
        else:
            expected_freeze_hash = _compute_freeze_hash(base_commit, recorded_files)
            if recorded_freeze_hash != expected_freeze_hash:
                errors.append("FREEZE.json `freeze_hash` mismatch.")

    if status == "frozen":
        if _non_empty_str(record.get("unfreeze_reason")) is not None:
            errors.append("Frozen record must not have `unfreeze_reason` set.")
        if _non_empty_str(record.get("reviewed_by")) is not None:
            errors.append("Frozen record must not have `reviewed_by` set.")
        for rel_path in drifted:
            errors.append(
                f"Frozen file modified without explicit reviewed unfreeze: {rel_path}"
            )
        return FreezeVerificationResult(
            ok=not errors,
            status="frozen" if not errors else "invalid",
            freeze_hash=recorded_freeze_hash if not errors else None,
            errors=tuple(errors),
            drifted_files=tuple(drifted),
        )

    if status == "unfrozen":
        reason = _non_empty_str(record.get("unfreeze_reason"))
        reviewer = _non_empty_str(record.get("reviewed_by"))
        if reason is None:
            errors.append("Unfrozen record missing non-empty `unfreeze_reason`.")
        if reviewer is None:
            errors.append("Unfrozen record missing non-empty `reviewed_by`.")
        if require_frozen:
            errors.append("Eval Suite is unfrozen (`status == 'unfrozen'`).")
        return FreezeVerificationResult(
            ok=not errors,
            status="unfrozen" if reason and reviewer else "invalid",
            freeze_hash=recorded_freeze_hash if not errors else None,
            errors=tuple(errors),
            drifted_files=tuple(drifted),
            unfreeze_reason=reason,
            reviewed_by=reviewer,
        )

    return FreezeVerificationResult(
        ok=False,
        status="invalid",
        errors=tuple(errors),
        drifted_files=tuple(drifted),
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m eval.freeze",
        description="Verify or write the Eval Suite freeze record (eval/FREEZE.json).",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--verify",
        action="store_true",
        help="Verify eval/FREEZE.json against frozen files.",
    )
    mode.add_argument(
        "--write",
        action="store_true",
        help="Generate and write eval/FREEZE.json from current eval files.",
    )
    parser.add_argument(
        "--eval-dir",
        type=Path,
        default=DEFAULT_EVAL_DIR,
        help="Directory containing the Eval Suite files (default: eval/).",
    )
    parser.add_argument(
        "--require-frozen",
        action="store_true",
        help="With --verify, fail unless status is strictly `frozen`.",
    )
    parser.add_argument(
        "--commit",
        default=DEFAULT_BASE_COMMIT,
        help="Base commit SHA recorded in `base_commit` when writing.",
    )
    parser.add_argument(
        "--status",
        choices=("frozen", "unfrozen"),
        default="frozen",
        help="Freeze status when writing (default: frozen).",
    )
    parser.add_argument(
        "--reason",
        default=None,
        help="Review reason required when writing `--status unfrozen`.",
    )
    parser.add_argument(
        "--reviewed-by",
        default=None,
        help="Reviewer identifier required when writing `--status unfrozen`.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.write:
        try:
            out_path = write_freeze_record(
                args.eval_dir,
                base_commit=args.commit,
                status=args.status,
                unfreeze_reason=args.reason,
                reviewed_by=args.reviewed_by,
            )
        except (ValueError, FileNotFoundError) as exc:
            print(f"eval.freeze: error: {exc}", file=sys.stderr)
            return 1
        print(f"eval.freeze: wrote {out_path} ({args.status})")
        return 0

    result = verify_freeze(args.eval_dir, require_frozen=args.require_frozen)
    if not result.ok:
        for err in result.errors:
            print(f"eval.freeze: FAILED: {err}", file=sys.stderr)
        return 1

    if result.status == "unfrozen":
        print(
            "eval.freeze: unfrozen "
            f"(reviewed_by={result.reviewed_by}, reason={result.unfreeze_reason})"
        )
    else:
        print("eval.freeze: ok (frozen)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

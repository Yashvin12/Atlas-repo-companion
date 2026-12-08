"""Slim relocation: Lean AGENTS plus Triggered Skills without deleting knowledge.

The command is deterministic by default.  It never reads the Code Graph and it
never asks a model for structural facts: relocated blocks are preserved
verbatim, while an optional phraser may only propose the one-line Trigger for
each skill.  The heuristic path needs no API keys.
"""

from __future__ import annotations

import math
import os
import re
import sys
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

LEAN_AGENTS_MAX_LINES = 60
LEAN_AGENTS_MAX_TOKENS = 1500
DEFAULT_MAX_COST_USD = 1.0
INPUT_COST_PER_MILLION = 3.0
OUTPUT_COST_PER_MILLION = 15.0
GENERATED_MARKER = "<!-- atlas-slim: generated -->"

FIXED_SECTIONS = ("map", "commands", "query")
FIXED_HEADINGS = {
    "map": "Map",
    "commands": "Commands",
    "query": "Query first, then read",
}
CANONICAL_BODIES = {
    "map": (
        "- `CODEMAP.md` - human-readable Code Graph; never hand-edit it.\n"
        "- `.atlas/` - machine truth; query it through `atlas serve`, never read raw.\n"
        "- `skills/<name>/SKILL.md` - triggered detail relocated by `atlas slim`."
    ),
    "commands": (
        "- `atlas build` - regenerate `.atlas/graph.json` (+ shards) and `CODEMAP.md`.\n"
        "- `atlas serve` - read-only MCP over stdio for Code Graph queries.\n"
        "- `atlas check` - fail CI on broken paths, stale signatures, triggers, and Drift."
    ),
    "query": (
        "1. Call `list_entries` to find where work starts.\n"
        "2. Use `resolve_symbol`, `get_callers`, `get_callees`, and "
        "`search_signatures` before grepping.\n"
        "3. Open source files only after the Code Graph points at them."
    ),
}

_HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_WHITESPACE_RE = re.compile(r"\s+")
_SLUG_RE = re.compile(r"[^a-z0-9]+")


class SlimError(RuntimeError):
    """Raised when Slim cannot safely produce a Lean AGENTS result."""


class SlimBudgetError(SlimError):
    """Raised before any LLM call when the estimated cost exceeds the cap."""

    def __init__(self, estimated_cost_usd: float, max_cost_usd: float) -> None:
        self.estimated_cost_usd = estimated_cost_usd
        self.max_cost_usd = max_cost_usd
        super().__init__(
            "estimated cost "
            f"${estimated_cost_usd:.6f} exceeds --max-cost ${max_cost_usd:.6f}; "
            "aborting before any LLM call"
        )


@dataclass(frozen=True, slots=True)
class SlimBlock:
    """One top-level instruction section, preserved verbatim when relocated."""

    index: int
    heading: str
    anchor: str
    body: str
    raw: str


@dataclass(frozen=True, slots=True)
class SlimCostEstimate:
    """Deterministic token and dollar estimate for optional Trigger phrasing."""

    input_tokens: int
    output_tokens: int
    cost_usd: float


@dataclass(frozen=True, slots=True)
class SlimReport:
    """Outcome of one successful ``atlas slim`` run."""

    agents_path: Path
    skills: tuple[Path, ...]
    kept: tuple[str, ...]
    relocated: tuple[str, ...]
    lines: int
    estimated_tokens: int
    estimated_cost_usd: float
    llm_used: bool
    warnings: tuple[str, ...] = ()


@runtime_checkable
class TriggerPhraser(Protocol):
    """Optional LLM hook that may only rewrite a skill's Trigger sentence."""

    def phrase_trigger(self, *, heading: str, body: str) -> str:
        """Return a single-line Trigger value for one relocated block."""


def estimate_tokens(text: str) -> int:
    """Return a deterministic approximate token count (four UTF-8 chars/token)."""

    if not text:
        return 0
    return max(1, (len(text.encode("utf-8")) + 3) // 4)


def estimate_slim_cost(blocks: list[SlimBlock] | tuple[SlimBlock, ...]) -> SlimCostEstimate:
    """Estimate the optional phrasing call before any network request is made."""

    if not blocks:
        return SlimCostEstimate(input_tokens=0, output_tokens=0, cost_usd=0.0)

    input_tokens = 64
    output_tokens = 16
    for block in blocks:
        input_tokens += estimate_tokens(block.raw) + 32
        # The provider caps each Trigger response at 64 tokens.
        output_tokens += 64
    cost = (
        input_tokens / 1_000_000 * INPUT_COST_PER_MILLION
        + output_tokens / 1_000_000 * OUTPUT_COST_PER_MILLION
    )
    return SlimCostEstimate(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=cost,
    )


def _line_count(text: str) -> int:
    if not text:
        return 0
    return len(text.splitlines())


def _normalize_text(text: str) -> str:
    if text.startswith("\ufeff"):
        text = text[1:]
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _collapse(text: str) -> str:
    return _WHITESPACE_RE.sub(" ", text).strip()


def _slugify(text: str) -> str:
    slug = _SLUG_RE.sub("-", text.lower()).strip("-")[:80].strip("-")
    return slug or "detail"


def _anchor_for(heading: str, used: set[str]) -> str:
    base = _slugify(heading) if heading else "preamble"
    anchor = base
    suffix = 2
    while anchor in used:
        anchor = f"{base}-{suffix}"
        suffix += 1
    used.add(anchor)
    return anchor


def _scan_headings(lines: list[str]) -> list[tuple[int, int, str]]:
    headings: list[tuple[int, int, str]] = []
    fence: str | None = None
    for index, line in enumerate(lines):
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            marker = stripped[:3]
            if fence is None:
                fence = marker
            elif marker == fence:
                fence = None
            continue
        if fence is not None:
            continue
        match = _HEADING_RE.match(line)
        if match:
            headings.append((index, len(match.group(1)), match.group(2).strip()))
    return headings


def _looks_like_title(heading: str) -> bool:
    key = _collapse(heading).lower()
    return any(
        word in key
        for word in ("agents", "instruction", "guide", "readme", "project", "repository")
    )


def _is_instruction_text(lines: list[str]) -> bool:
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("<!--") and stripped.endswith("-->"):
            continue
        if _HEADING_RE.match(stripped):
            continue
        return True
    return False


def parse_blocks(text: str) -> tuple[str, list[SlimBlock]]:
    """Split a root instruction file into a title plus top-level sections."""

    normalized = _normalize_text(text)
    lines = normalized.split("\n")
    headings = _scan_headings(lines)
    if not headings:
        raw = normalized.strip()
        return "", (
            [SlimBlock(0, "", "preamble", raw, raw)] if raw else []
        )

    levels = [level for _, level, _ in headings]
    top_level = 2 if 2 in levels else min(levels)

    title = ""
    title_index: int | None = None
    first_index, first_level, first_heading = headings[0]
    if first_level == 1 and (top_level == 2 or _looks_like_title(first_heading)):
        title = first_heading
        title_index = first_index

    block_headings = [
        (index, level, heading)
        for index, level, heading in headings
        if level == top_level and index != title_index
    ]

    blocks: list[SlimBlock] = []
    used_anchors: set[str] = set()

    if block_headings:
        first_block_start = block_headings[0][0]
    else:
        first_block_start = len(lines)

    preamble_lines = list(lines[:first_block_start])
    if title_index is not None:
        preamble_lines = [
            line for index, line in enumerate(preamble_lines) if index != title_index
        ]
    if _is_instruction_text(preamble_lines):
        raw = "\n".join(preamble_lines).strip()
        if raw:
            blocks.append(
                SlimBlock(
                    index=0,
                    heading="",
                    anchor=_anchor_for("", used_anchors),
                    body=raw,
                    raw=raw,
                )
            )

    for position, (start, _level, heading) in enumerate(block_headings):
        end = (
            block_headings[position + 1][0]
            if position + 1 < len(block_headings)
            else len(lines)
        )
        raw_lines = lines[start:end]
        while raw_lines and not raw_lines[-1].strip():
            raw_lines.pop()
        raw = "\n".join(raw_lines)
        body_lines = raw_lines[1:]
        while body_lines and not body_lines[0].strip():
            body_lines.pop(0)
        while body_lines and not body_lines[-1].strip():
            body_lines.pop()
        body = "\n".join(body_lines)
        blocks.append(
            SlimBlock(
                index=len(blocks),
                heading=heading,
                anchor=_anchor_for(heading, used_anchors),
                body=body,
                raw=raw,
            )
        )

    return title, blocks


def _fixed_section(heading: str) -> str | None:
    key = _collapse(heading).lower().rstrip(":")
    key = re.sub(r"^(?:\d+[.)]\s*|[-*]\s*)", "", key)
    if key in {"map", "map pointer", "repository map"} or key.startswith("map "):
        return "map"
    if key in {"commands", "command reference"} or key.startswith("commands "):
        return "commands"
    if key.startswith("query first") or key.startswith("query-first"):
        return "query"
    return None


_REQUIRED_MARKERS = {
    "map": ("codemap.md", ".atlas", "skills/<name>/skill.md"),
    "commands": ("atlas build", "atlas serve", "atlas check"),
    "query": ("list_entries", "resolve_symbol"),
}


def _merge_body(section: str, original: str) -> str:
    canonical = CANONICAL_BODIES[section]
    if not original.strip():
        return canonical
    original_lower = original.lower()
    if all(marker in original_lower for marker in _REQUIRED_MARKERS[section]):
        return original
    original_collapsed = _collapse(original)
    missing = [
        line
        for line in canonical.splitlines()
        if _collapse(line).lower() not in original_collapsed.lower()
    ]
    if not missing:
        return original
    return "\n".join([*missing, "", original])


def _render_agents(title: str, fixed_bodies: dict[str, str]) -> str:
    lines = [f"# {title or 'AGENTS'}", ""]
    for section in FIXED_SECTIONS:
        lines.append(f"## {FIXED_HEADINGS[section]}")
        lines.append("")
        lines.append(fixed_bodies[section].strip())
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _within_budget(text: str) -> bool:
    return (
        _line_count(text) <= LEAN_AGENTS_MAX_LINES
        and estimate_tokens(text) <= LEAN_AGENTS_MAX_TOKENS
    )


def _canonical_bodies() -> dict[str, str]:
    return {section: CANONICAL_BODIES[section] for section in FIXED_SECTIONS}


def _trigger_for(block: SlimBlock) -> str:
    if block.heading:
        return f"when working on {_collapse(block.heading)}."
    return "when reading the relocated instruction preamble."


def _sanitize_trigger(value: str) -> str:
    first_line = next((line for line in value.splitlines() if line.strip()), "")
    cleaned = _collapse(first_line)
    if cleaned.lower().startswith("trigger:"):
        cleaned = cleaned[len("Trigger:") :].strip()
    return cleaned


def _skill_text(
    block: SlimBlock,
    *,
    source: str,
    trigger: str,
) -> str:
    return (
        f"Trigger: {trigger}\n\n"
        f"{GENERATED_MARKER}\n"
        f"Back-pointer: {source}#{block.anchor}\n\n"
        f"{block.raw}\n"
    )


def _skill_path(
    skills_dir: Path,
    block: SlimBlock,
    *,
    new_text: str,
    used: set[str],
) -> tuple[Path, bool]:
    """Pick a deterministic, non-destructive skill directory for one block."""

    base = _slugify(block.heading) if block.heading else "preamble"
    suffix = 1
    while True:
        name = base if suffix == 1 else f"{base}-{suffix}"
        target = skills_dir / name / "SKILL.md"
        if name not in used:
            if not target.exists():
                used.add(name)
                return target, False
            try:
                existing = target.read_text(encoding="utf-8")
            except OSError:
                existing = ""
            if GENERATED_MARKER in existing:
                if existing == new_text:
                    used.add(name)
                    return target, False
                suffix += 1
                continue
        suffix += 1


def _write_skill(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def _refresh_codemap(root: Path) -> tuple[str, ...]:
    """Rebuild graph/CODEMAP when a prior build exists, so Check stays useful."""

    if not (root / ".atlas" / "graph.json").is_file():
        return ()

    try:
        from atlas.build import run_build

        with open(os.devnull, "w", encoding="utf-8") as sink:
            with redirect_stdout(sink), redirect_stderr(sink):
                code = run_build(str(root))
    except Exception as exc:
        return (f"CODEMAP refresh failed: {exc}",)
    if code != 0:
        return ("CODEMAP refresh failed; run `atlas build` manually",)
    return ()


def _plan_slim(
    root: Path | str,
    *,
    input_path: str = "AGENTS.md",
) -> dict:
    """Compute a read-only Slim relocation plan without modifying files."""

    root_path = Path(root)
    if not root_path.exists():
        raise SlimError(f"root not found: {root_path}")
    if not root_path.is_dir():
        raise SlimError(f"root is not a directory: {root_path}")
    root_path = root_path.resolve()

    source_rel = Path(input_path)
    if source_rel.is_absolute() or ".." in source_rel.parts:
        raise SlimError(f"input must be a repo-relative path: {input_path}")
    source_path = root_path / source_rel
    if not source_path.is_file():
        raise SlimError(f"input file not found: {source_rel.as_posix()}")

    original = _normalize_text(source_path.read_text(encoding="utf-8"))
    title, blocks = parse_blocks(original)
    if not blocks and not original.strip():
        raise SlimError(f"input file is empty: {source_rel.as_posix()}")

    fixed_blocks: dict[str, SlimBlock] = {}
    duplicates: list[SlimBlock] = []
    for block in blocks:
        section = _fixed_section(block.heading)
        if section is not None and section not in fixed_blocks:
            fixed_blocks[section] = block
        else:
            duplicates.append(block)

    merged_bodies = {
        section: _merge_body(
            section,
            fixed_blocks[section].body if section in fixed_blocks else "",
        )
        for section in FIXED_SECTIONS
    }
    agents_text = _render_agents(title, merged_bodies)
    kept_fixed = True
    if not _within_budget(agents_text):
        kept_fixed = False
        agents_text = _render_agents(title, _canonical_bodies())
        if not _within_budget(agents_text):
            raise SlimError(
                "Lean AGENTS cannot fit within "
                f"{LEAN_AGENTS_MAX_LINES} lines / {LEAN_AGENTS_MAX_TOKENS} tokens"
            )

    if kept_fixed:
        relocated = list(duplicates)
        kept = [
            section
            for section in FIXED_SECTIONS
            if section in fixed_blocks
        ]
        for section in kept:
            body = fixed_blocks[section].body.strip()
            if body and body not in agents_text:
                raise SlimError(
                    f"content preservation failed for fixed section {section}"
                )
    else:
        relocated = list(blocks)
        kept = []

    relocated.sort(key=lambda block: block.index)
    estimate = estimate_slim_cost(relocated)
    return {
        "root_path": root_path,
        "source_rel": source_rel,
        "original": original,
        "agents_text": agents_text,
        "kept": kept,
        "relocated": relocated,
        "estimate": estimate,
    }


def init_lean_agents(root: Path | str, *, overwrite: bool = False) -> Path:
    """Create a Lean AGENTS.md file with the canonical required sections."""

    root_path = Path(root)
    if not root_path.exists():
        raise SlimError(f"root not found: {root_path}")
    if not root_path.is_dir():
        raise SlimError(f"root is not a directory: {root_path}")
    root_path = root_path.resolve()

    agents_path = root_path / "AGENTS.md"
    if agents_path.exists() and not overwrite:
        raise SlimError("AGENTS.md already exists")

    content = _render_agents(root_path.name, _canonical_bodies())
    agents_path.write_bytes(content.encode("utf-8"))
    return agents_path


def preview_slim(
    root: Path | str,
    *,
    input_path: str = "AGENTS.md",
) -> dict:
    """Return a JSON-serializable dry-run preview of `atlas slim`."""

    plan = _plan_slim(root, input_path=input_path)
    original = plan["original"]
    agents_text = plan["agents_text"]
    relocated: list[SlimBlock] = plan["relocated"]
    estimate: SlimCostEstimate = plan["estimate"]
    return {
        "input_path": plan["source_rel"].as_posix(),
        "current_lines": _line_count(original),
        "current_tokens": estimate_tokens(original),
        "projected_lines": _line_count(agents_text),
        "projected_tokens": estimate_tokens(agents_text),
        "max_lines": LEAN_AGENTS_MAX_LINES,
        "max_tokens": LEAN_AGENTS_MAX_TOKENS,
        "within_budget": _within_budget(agents_text),
        "kept": list(plan["kept"]),
        "projected_agents_text": agents_text,
        "relocated_blocks": [
            {
                "index": block.index,
                "heading": block.heading or "(preamble)",
                "anchor": block.anchor,
                "slug": _slugify(block.heading) if block.heading else "preamble",
                "trigger": _trigger_for(block),
                "lines": _line_count(block.raw),
                "tokens": estimate_tokens(block.raw),
            }
            for block in relocated
        ],
        "cost_estimate": {
            "input_tokens": estimate.input_tokens,
            "output_tokens": estimate.output_tokens,
            "cost_usd": round(estimate.cost_usd, 6),
        },
    }


def slim_repository(
    root: Path | str,
    *,
    input_path: str = "AGENTS.md",
    no_llm: bool = False,
    max_cost_usd: float = DEFAULT_MAX_COST_USD,
    phraser: TriggerPhraser | None = None,
) -> SlimReport:
    """Relocate detail from a root instruction file into Triggered Skills."""

    if not math.isfinite(max_cost_usd) or max_cost_usd < 0:
        raise SlimError("--max-cost must be a finite number zero or greater")

    plan = _plan_slim(root, input_path=input_path)
    root_path: Path = plan["root_path"]
    source_rel: Path = plan["source_rel"]
    original: str = plan["original"]
    agents_text: str = plan["agents_text"]
    kept: list[str] = plan["kept"]
    relocated: list[SlimBlock] = plan["relocated"]
    estimate: SlimCostEstimate = plan["estimate"]

    if not no_llm and estimate.cost_usd > max_cost_usd:
        raise SlimBudgetError(estimate.cost_usd, max_cost_usd)

    use_llm = not no_llm and phraser is not None
    warnings: list[str] = []
    triggers: dict[int, str] = {}
    for block in relocated:
        trigger = _trigger_for(block)
        if use_llm:
            try:
                candidate = _sanitize_trigger(
                    phraser.phrase_trigger(  # type: ignore[union-attr]
                        heading=block.heading,
                        body=block.body,
                    )
                )
            except Exception as exc:  # optional phrasing must never lose facts
                warnings.append(
                    f"LLM phrasing failed for {block.anchor}: "
                    f"{' '.join(str(exc).split())[:160]}"
                )
                candidate = ""
            if candidate:
                trigger = candidate
        triggers[block.index] = trigger

    skills_dir = root_path / "skills"
    used_names: set[str] = set()
    skill_paths: list[Path] = []
    for block in relocated:
        text = _skill_text(
            block,
            source=source_rel.as_posix(),
            trigger=triggers[block.index],
        )
        if block.raw not in text:
            raise SlimError(
                f"content preservation failed for relocated block {block.anchor}"
            )
        path, _exists = _skill_path(
            skills_dir,
            block,
            new_text=text,
            used=used_names,
        )
        _write_skill(path, text)
        skill_paths.append(path)

    agents_path = root_path / source_rel
    agents_path.write_bytes(agents_text.encode("utf-8"))

    if relocated or agents_text != original:
        warnings.extend(_refresh_codemap(root_path))

    return SlimReport(
        agents_path=agents_path,
        skills=tuple(skill_paths),
        kept=tuple(kept),
        relocated=tuple(block.anchor for block in relocated),
        lines=_line_count(agents_text),
        estimated_tokens=estimate_tokens(agents_text),
        estimated_cost_usd=estimate.cost_usd,
        llm_used=use_llm,
        warnings=tuple(warnings),
    )


def run_slim(
    path_argument: str,
    *,
    input_path: str = "AGENTS.md",
    no_llm: bool = False,
    max_cost_usd: float = DEFAULT_MAX_COST_USD,
    phraser: TriggerPhraser | None = None,
) -> int:
    """CLI entry point for ``atlas slim``."""

    if not no_llm and phraser is None:
        # The optional provider is opt-in through ANTHROPIC_API_KEY.  Without
        # the key this stays on the deterministic, key-free heuristic path.
        from atlas.slim_llm import trigger_phraser_from_environment

        phraser = trigger_phraser_from_environment()

    try:
        report = slim_repository(
            path_argument,
            input_path=input_path,
            no_llm=no_llm,
            max_cost_usd=max_cost_usd,
            phraser=phraser,
        )
    except SlimBudgetError as exc:
        print(f"atlas slim: {exc}", file=sys.stderr)
        return 1
    except (SlimError, OSError, UnicodeError) as exc:
        print(f"atlas slim: {exc}", file=sys.stderr)
        return 1

    for warning in report.warnings:
        print(f"atlas slim: warning: {warning}", file=sys.stderr)

    mode = "llm" if report.llm_used else "heuristic"
    print(
        f"atlas slim: {report.agents_path.name} {report.lines} lines, "
        f"~{report.estimated_tokens} tokens ({mode}); "
        f"relocated {len(report.relocated)} block(s) to {len(report.skills)} skill(s)"
    )
    return 0

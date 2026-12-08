import { useMemo } from "react";
import {
  ChevronDown,
  ChevronRight,
  FileCode2,
  FileText,
  Folder,
  FolderOpen,
} from "lucide-react";
import type { TopologyNode } from "../utils/codemapParser";

interface CodemapTreeProps {
  nodes: TopologyNode[];
  expandedPaths: Set<string>;
  selectedPath: string | null;
  searchQuery: string;
  onToggleDir: (path: string) => void;
  onSelectFile: (node: TopologyNode) => void;
}

function collectDirPaths(nodes: TopologyNode[], out: string[] = []): string[] {
  for (const node of nodes) {
    if (node.isDir) {
      out.push(node.path);
      collectDirPaths(node.children, out);
    }
  }
  return out;
}

export function getAllDirPaths(nodes: TopologyNode[]): string[] {
  return collectDirPaths(nodes, []);
}

export function getTopLevelDirPaths(nodes: TopologyNode[]): string[] {
  return nodes.filter((n) => n.isDir).map((n) => n.path);
}

function filterTree(
  nodes: TopologyNode[],
  queryLower: string
): { filtered: TopologyNode[]; matchCount: number } {
  if (!queryLower) {
    return { filtered: nodes, matchCount: 0 };
  }
  let matchCount = 0;

  function walk(list: TopologyNode[]): TopologyNode[] {
    const result: TopologyNode[] = [];
    for (const node of list) {
      const selfMatches =
        node.name.toLowerCase().includes(queryLower) ||
        node.path.toLowerCase().includes(queryLower);
      if (node.isDir) {
        const matchedChildren = walk(node.children);
        if (selfMatches) {
          matchCount += 1;
          result.push({
            ...node,
            children: matchedChildren.length > 0 ? matchedChildren : node.children,
          });
        } else if (matchedChildren.length > 0) {
          result.push({ ...node, children: matchedChildren });
        }
      } else if (selfMatches) {
        matchCount += 1;
        result.push(node);
      }
    }
    return result;
  }

  return { filtered: walk(nodes), matchCount };
}

function HighlightedName({ name, query }: { name: string; query: string }) {
  if (!query) return <span>{name}</span>;
  const idx = name.toLowerCase().indexOf(query.toLowerCase());
  if (idx === -1) return <span>{name}</span>;
  const before = name.slice(0, idx);
  const hit = name.slice(idx, idx + query.length);
  const after = name.slice(idx + query.length);
  return (
    <span>
      {before}
      <mark className="rounded-[2px] bg-[var(--ochre-faint)] px-0.5 text-[var(--ochre)] ring-1 ring-[var(--ochre-border)]">
        {hit}
      </mark>
      {after}
    </span>
  );
}

function fileIconFor(node: TopologyNode) {
  const lang = node.stats?.language;
  if (lang === "python" || lang === "typescript" || lang === "javascript") {
    return <FileCode2 className="h-3.5 w-3.5 shrink-0 text-[var(--ochre)]" />;
  }
  return <FileText className="h-3.5 w-3.5 shrink-0 text-[var(--text-muted)]" />;
}

export function CodemapTree({
  nodes,
  expandedPaths,
  selectedPath,
  searchQuery,
  onToggleDir,
  onSelectFile,
}: CodemapTreeProps) {
  const trimmedQuery = searchQuery.trim();
  const queryLower = trimmedQuery.toLowerCase();

  const { filtered, matchCount } = useMemo(
    () => filterTree(nodes, queryLower),
    [nodes, queryLower]
  );

  const renderNodes = (items: TopologyNode[], depth: number) =>
    items.map((node) => {
      const isExpanded = Boolean(queryLower) || expandedPaths.has(node.path);
      const isSelected = !node.isDir && selectedPath === node.path;

      if (node.isDir) {
        return (
          <div key={node.path}>
            <button
              type="button"
              onClick={() => onToggleDir(node.path)}
              style={{ paddingLeft: `${depth * 18 + 10}px` }}
              className="group flex w-full min-w-max items-center gap-2 rounded-[5px] py-1 pr-3 text-left transition hover:bg-[var(--bg-hover)]"
            >
              {isExpanded ? (
                <ChevronDown className="h-3.5 w-3.5 shrink-0 text-[var(--text-muted)]" />
              ) : (
                <ChevronRight className="h-3.5 w-3.5 shrink-0 text-[var(--text-muted)]" />
              )}
              {isExpanded ? (
                <FolderOpen className="h-3.5 w-3.5 shrink-0 text-[var(--warn)]" />
              ) : (
                <Folder className="h-3.5 w-3.5 shrink-0 text-[var(--warn)]" />
              )}
              <span className="whitespace-nowrap font-mono text-[12px] font-semibold text-[var(--text-primary)]">
                <HighlightedName name={`${node.name}/`} query={trimmedQuery} />
              </span>
              <span className="ml-1 whitespace-nowrap font-mono text-[10px] text-[var(--text-muted)]">
                {node.children.length}
              </span>
            </button>
            {isExpanded && node.children.length > 0 && (
              <div className="relative">
                <div
                  style={{ left: `${depth * 18 + 16}px` }}
                  className="pointer-events-none absolute top-0 bottom-1 w-px bg-[var(--border)]/70"
                />
                {renderNodes(node.children, depth + 1)}
              </div>
            )}
          </div>
        );
      }

      return (
        <button
          key={node.path}
          type="button"
          onClick={() => onSelectFile(node)}
          style={{ paddingLeft: `${depth * 18 + 28}px` }}
          className={`flex w-full min-w-max items-center justify-between gap-4 rounded-[5px] py-1 pr-3 text-left transition ${
            isSelected
              ? "bg-[var(--ochre-faint)] text-[var(--ochre)] ring-1 ring-[var(--ochre-border)]"
              : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
          }`}
        >
          <span className="flex items-center gap-2 whitespace-nowrap font-mono text-[12px]">
            {fileIconFor(node)}
            <HighlightedName name={node.name} query={trimmedQuery} />
            {node.badge && (
              <span className="rounded-[3px] border border-[var(--border)] bg-[var(--bg-muted)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-muted)]">
                {node.badge}
              </span>
            )}
            {node.stats?.opaque && (
              <span className="rounded-[3px] border border-[var(--border)] bg-[var(--bg-muted)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--text-muted)]">
                opaque
              </span>
            )}
          </span>
          {node.stats && (
            <span className="flex shrink-0 items-center gap-2 whitespace-nowrap font-mono text-[10.5px] text-[var(--text-muted)]">
              <span>{node.stats.language}</span>
              <span>{node.stats.lines}L</span>
              {node.stats.symbols > 0 && (
                <span className="text-[var(--text-secondary)]">
                  {node.stats.symbols} sym
                </span>
              )}
            </span>
          )}
        </button>
      );
    });

  if (filtered.length === 0) {
    return (
      <div className="py-8 text-center text-xs text-[var(--text-muted)]">
        No files or folders match &ldquo;{trimmedQuery}&rdquo;.
      </div>
    );
  }

  return (
    <div className="space-y-1">
      {trimmedQuery && (
        <div className="px-2 pb-1 font-mono text-[10.5px] text-[var(--text-muted)]">
          {matchCount} matching {matchCount === 1 ? "item" : "items"}
        </div>
      )}
      <div className="max-h-[540px] overflow-auto pr-1">{renderNodes(filtered, 0)}</div>
    </div>
  );
}

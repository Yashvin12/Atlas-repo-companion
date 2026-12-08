export interface CodemapMetadata {
  sourceSha: string;
  graphHash: string;
  atlasVersion: string;
  coverage: string;
}

export interface CodemapFileStats {
  path: string;
  language: string;
  lines: number;
  symbols: number;
  opaque: boolean;
}

export interface TopologyNode {
  name: string;
  path: string;
  isDir: boolean;
  badge?: string;
  stats?: CodemapFileStats;
  children: TopologyNode[];
}

export interface ShardRef {
  key: string;
  description: string;
}

export interface ParsedEntryItem {
  name: string;
  target: string;
  location: string;
  resolved: boolean;
}

export interface ParsedEntryGroup {
  label: string;
  items: ParsedEntryItem[];
}

export interface ParsedSignatureItem {
  symbolId: string;
  signature: string;
  line: number | null;
}

export interface ParsedSignatureFileGroup {
  file: string;
  items: ParsedSignatureItem[];
}

export interface CodemapSection {
  id: string;
  title: string;
  rawBody: string;
}

export interface ParsedCodemap {
  metadata: CodemapMetadata;
  sections: CodemapSection[];
  topology: {
    tree: TopologyNode[];
    folderCount: number;
    fileCount: number;
    fileStatsByPath: Record<string, CodemapFileStats>;
    shardRefs: ShardRef[];
    hasTree: boolean;
  };
  entries: {
    groups: ParsedEntryGroup[];
    shardRefs: ShardRef[];
  };
  signatures: {
    files: ParsedSignatureFileGroup[];
    shardRefs: ShardRef[];
  };
  otherSections: Record<
    string,
    {
      shardRefs: ShardRef[];
      lines: string[];
    }
  >;
}

export function sectionSlug(title: string): string {
  return title
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
}

function stripBackticks(value: string): string {
  const trimmed = value.trim();
  if (trimmed.startsWith("`") && trimmed.endsWith("`") && trimmed.length >= 2) {
    return trimmed.slice(1, -1);
  }
  return trimmed;
}

function parseShardRefs(lines: string[]): { shardRefs: ShardRef[]; rest: string[] } {
  const shardRefs: ShardRef[] = [];
  const rest: string[] = [];
  const shardRegex = /^-\s+Graph Shard\s+`([^`]+)`:\s*(.+)$/;
  for (const line of lines) {
    const m = line.trim().match(shardRegex);
    if (m) {
      shardRefs.push({ key: m[1], description: m[2] });
    } else if (line.trim()) {
      rest.push(line);
    }
  }
  return { shardRefs, rest };
}

function parseFileStatsTable(lines: string[]): Record<string, CodemapFileStats> {
  const map: Record<string, CodemapFileStats> = {};
  for (const line of lines) {
    const trimmed = line.trim();
    if (!trimmed.startsWith("|")) continue;
    const cells = trimmed
      .split("|")
      .slice(1, -1)
      .map((c) => c.trim());
    if (cells.length < 5) continue;
    if (cells[0] === "Path" || cells[0].startsWith("---")) continue;
    const path = stripBackticks(cells[0]);
    const language = cells[1];
    const lineCount = Number.parseInt(cells[2], 10);
    const symbolCount = Number.parseInt(cells[3], 10);
    const opaque = cells[4].toLowerCase() === "yes";
    if (path) {
      map[path] = {
        path,
        language,
        lines: Number.isFinite(lineCount) ? lineCount : 0,
        symbols: Number.isFinite(symbolCount) ? symbolCount : 0,
        opaque,
      };
    }
  }
  return map;
}

function parseAsciiTree(
  lines: string[],
  fileStatsByPath: Record<string, CodemapFileStats>
): { tree: TopologyNode[]; folderCount: number; fileCount: number; hasTree: boolean } {
  const rootIndex = lines.findIndex((l) => l.trim() === ".");
  if (rootIndex === -1) {
    return { tree: [], folderCount: 0, fileCount: 0, hasTree: false };
  }

  const rootChildren: TopologyNode[] = [];
  const stack: TopologyNode[][] = [rootChildren];
  const pathStack: string[] = [];
  let folderCount = 0;
  let fileCount = 0;

  const branchRegex = /^([| ]*)(?:`-- |\|-- )(.+)$/;

  for (let i = rootIndex + 1; i < lines.length; i++) {
    const line = lines[i];
    if (!line.trim()) break;
    const match = line.match(branchRegex);
    if (!match) break;

    const prefix = match[1];
    const depth = Math.floor(prefix.length / 4);
    let rawLabel = match[2].trim();
    let badge: string | undefined;

    if (rawLabel.endsWith(" (binary)")) {
      rawLabel = rawLabel.slice(0, -" (binary)".length);
      badge = "binary";
    }

    const isDir = rawLabel.endsWith("/");
    const name = isDir ? rawLabel.slice(0, -1) : rawLabel;

    pathStack.length = depth;
    pathStack[depth] = name;
    const fullPath = pathStack.join("/");

    const node: TopologyNode = {
      name,
      path: fullPath,
      isDir,
      badge,
      stats: !isDir ? fileStatsByPath[fullPath] : undefined,
      children: [],
    };

    if (isDir) folderCount += 1;
    else fileCount += 1;

    const targetList = stack[depth] ?? rootChildren;
    targetList.push(node);
    stack.length = depth + 1;
    if (isDir) {
      stack[depth + 1] = node.children;
    }
  }

  return {
    tree: rootChildren,
    folderCount,
    fileCount,
    hasTree: rootChildren.length > 0,
  };
}

function parseEntriesSection(body: string): {
  groups: ParsedEntryGroup[];
  shardRefs: ShardRef[];
} {
  const lines = body.split(/\r?\n/);
  const groups: ParsedEntryGroup[] = [];
  const shardRefs: ShardRef[] = [];
  let current: ParsedEntryGroup | null = null;

  const itemRegex = /^-\s+`([^`]+)`\s*->\s*(.+?)\s+\(`([^`]+)`\)\s*$/;
  const shardRegex = /^-\s+Graph Shard\s+`([^`]+)`:\s*(.+)$/;

  for (const line of lines) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    if (trimmed.startsWith("### ")) {
      current = { label: trimmed.slice(4).trim(), items: [] };
      groups.push(current);
      continue;
    }
    const shardMatch = trimmed.match(shardRegex);
    if (shardMatch) {
      shardRefs.push({ key: shardMatch[1], description: shardMatch[2] });
      continue;
    }
    const itemMatch = trimmed.match(itemRegex);
    if (itemMatch) {
      const targetRaw = itemMatch[2].trim();
      const target = stripBackticks(targetRaw);
      const resolved = target !== "(unresolved)";
      if (!current) {
        current = { label: "Entries", items: [] };
        groups.push(current);
      }
      current.items.push({
        name: itemMatch[1],
        target,
        location: itemMatch[3],
        resolved,
      });
    }
  }

  return { groups, shardRefs };
}

function parseSignaturesSection(body: string): {
  files: ParsedSignatureFileGroup[];
  shardRefs: ShardRef[];
} {
  const lines = body.split(/\r?\n/);
  const files: ParsedSignatureFileGroup[] = [];
  const shardRefs: ShardRef[] = [];
  let current: ParsedSignatureFileGroup | null = null;

  const sigRegex = /^-\s+`([^`]+)`\s+[—-]\s+`(.+?)`(?:\s+\(line\s+(\d+)\))?\s*$/;
  const shardRegex = /^-\s+Graph Shard\s+`([^`]+)`:\s*(.+)$/;

  for (const line of lines) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    if (trimmed.startsWith("### ")) {
      current = { file: stripBackticks(trimmed.slice(4)), items: [] };
      files.push(current);
      continue;
    }
    const shardMatch = trimmed.match(shardRegex);
    if (shardMatch) {
      shardRefs.push({ key: shardMatch[1], description: shardMatch[2] });
      continue;
    }
    const sigMatch = trimmed.match(sigRegex);
    if (sigMatch) {
      if (!current) {
        current = { file: "Signatures", items: [] };
        files.push(current);
      }
      current.items.push({
        symbolId: sigMatch[1],
        signature: sigMatch[2],
        line: sigMatch[3] ? Number.parseInt(sigMatch[3], 10) : null,
      });
    }
  }

  return { files, shardRefs };
}

export function parseCodemap(markdown: string): ParsedCodemap {
  const normalized = markdown.replace(/\r\n/g, "\n");
  const lines = normalized.split("\n");

  const metadata: CodemapMetadata = {
    sourceSha: "",
    graphHash: "",
    atlasVersion: "",
    coverage: "",
  };

  const sections: CodemapSection[] = [];
  let currentTitle: string | null = null;
  let buffer: string[] = [];

  for (const line of lines) {
    if (line.startsWith("## ")) {
      if (currentTitle !== null) {
        sections.push({
          id: sectionSlug(currentTitle),
          title: currentTitle,
          rawBody: buffer.join("\n").trim(),
        });
      }
      currentTitle = line.slice(3).trim();
      buffer = [];
    } else if (currentTitle === null) {
      const m = line.match(/^-\s+([^:]+):\s*(.+)$/);
      if (m) {
        const key = m[1].trim().toLowerCase();
        const val = stripBackticks(m[2]);
        if (key === "source sha") metadata.sourceSha = val;
        else if (key === "graph hash") metadata.graphHash = val;
        else if (key === "atlas version") metadata.atlasVersion = val;
        else if (key === "coverage") metadata.coverage = val;
      }
    } else {
      buffer.push(line);
    }
  }

  if (currentTitle !== null) {
    sections.push({
      id: sectionSlug(currentTitle),
      title: currentTitle,
      rawBody: buffer.join("\n").trim(),
    });
  }

  const topologySection = sections.find((s) => s.title.toLowerCase() === "topology");
  const topologyLines = topologySection ? topologySection.rawBody.split("\n") : [];
  const fileStatsByPath = parseFileStatsTable(topologyLines);
  const { shardRefs: topoShards } = parseShardRefs(topologyLines);
  const treeResult = parseAsciiTree(topologyLines, fileStatsByPath);

  const entriesSection = sections.find((s) => s.title.toLowerCase() === "entries");
  const entries = entriesSection
    ? parseEntriesSection(entriesSection.rawBody)
    : { groups: [], shardRefs: [] };

  const signaturesSection = sections.find((s) => s.title.toLowerCase() === "signatures");
  const signatures = signaturesSection
    ? parseSignaturesSection(signaturesSection.rawBody)
    : { files: [], shardRefs: [] };

  const otherSections: ParsedCodemap["otherSections"] = {};
  for (const sec of sections) {
    const lower = sec.title.toLowerCase();
    if (lower === "topology" || lower === "entries" || lower === "signatures") continue;
    const parsed = parseShardRefs(sec.rawBody.split("\n"));
    otherSections[sec.id] = {
      shardRefs: parsed.shardRefs,
      lines: parsed.rest,
    };
  }

  return {
    metadata,
    sections,
    topology: {
      ...treeResult,
      fileStatsByPath,
      shardRefs: topoShards,
    },
    entries,
    signatures,
    otherSections,
  };
}

import type { ArchiveEntry } from "@/lib/api/client";

export type ArchiveTreeNode = { name: string; path: string; entry?: ArchiveEntry; children?: ArchiveTreeNode[] };

export function buildArchiveTree(entries: ArchiveEntry[]) {
  const roots: ArchiveTreeNode[] = [];
  const directories = new Map<string, ArchiveTreeNode>();
  for (const entry of entries) {
    const parts = entry.path.split("/");
    let parent: ArchiveTreeNode | undefined;
    for (let index = 0; index < parts.length - 1; index++) {
      const path = parts.slice(0, index + 1).join("/");
      let directory = directories.get(path);
      if (!directory) {
        directory = { name: parts[index], path, children: [] };
        directories.set(path, directory);
        (parent ? parent.children! : roots).push(directory);
      }
      parent = directory;
    }
    const leaf: ArchiveTreeNode = { name: parts.at(-1) ?? entry.path, path: entry.path, entry };
    (parent ? parent.children! : roots).push(leaf);
  }
  const sort = (nodes: ArchiveTreeNode[]) => {
    nodes.sort((left, right) => Number(!!right.children) - Number(!!left.children) || left.name.localeCompare(right.name));
    nodes.forEach((node) => node.children && sort(node.children));
  };
  sort(roots);
  return roots;
}

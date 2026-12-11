import type { Root, RootContent } from "mdast";

export function remarkCleanEmptyCitations() {
  function clean(node: Root | RootContent) {
    if (node.type === "paragraph" || node.type === "heading") {
      node.children = node.children.filter((child) => (
        child.type !== "link" || child.url !== "" || child.children.length > 0
      ));
      const last = node.children.at(-1);
      if (last?.type === "text") {
        last.value = last.value.replace(/(?<=[\p{L}\p{N}]{2}|[.!?。！？])[ \t]+\(\)(?=[.!?。！？]?[ \t]*$)/u, "");
      }
    } else if ("children" in node) {
      node.children.forEach(clean);
    }
  }
  return clean;
}

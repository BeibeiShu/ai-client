import type { Element, Root } from "hast";
import type { Extension as MarkdownExtension } from "mdast-util-from-markdown";
import type { Code, Extension as SyntaxExtension, State, Tokenizer } from "micromark-util-types";
import type { Plugin } from "unified";

declare module "micromark-util-types" {
  interface TokenTypeMap {
    latexDelimitedMath: "latexDelimitedMath";
    latexMathFence: "latexMathFence";
    latexMathData: "latexMathData";
  }
}

declare module "unified" {
  interface Data {
    micromarkExtensions?: SyntaxExtension[];
    fromMarkdownExtensions?: MarkdownExtension[];
  }
}

const backslash = "\\".charCodeAt(0);
const openParen = "(".charCodeAt(0);
const closeParen = ")".charCodeAt(0);
const openBracket = "[".charCodeAt(0);
const closeBracket = "]".charCodeAt(0);

const tokenizeLatexMath: Tokenizer = (effects, ok, nok) => {
  let delimiter: number;

  return start;

  function start(code: Code) {
    effects.enter("latexDelimitedMath");
    effects.enter("latexMathFence");
    effects.consume(code);
    return open;
  }

  function open(code: Code) {
    if (code !== openParen && code !== openBracket) return nok(code);
    delimiter = code === openParen ? closeParen : closeBracket;
    effects.consume(code);
    effects.exit("latexMathFence");
    return body;
  }

  function body(code: Code): ReturnType<State> {
    if (code === null) return nok(code);
    // Micromark represents CR, LF and CRLF as -5, -4 and -3.
    if (code >= -5 && code <= -3) {
      effects.enter("lineEnding");
      effects.consume(code);
      effects.exit("lineEnding");
      return body;
    }
    effects.enter("latexMathData");
    return data(code);
  }

  function data(code: Code): ReturnType<State> {
    if (code === null || (code >= -5 && code <= -3)) {
      effects.exit("latexMathData");
      return body(code);
    }
    effects.consume(code);
    return code === backslash ? escape : data;
  }

  function escape(code: Code) {
    if (code === delimiter) {
      effects.consume(code);
      effects.exit("latexMathData");
      effects.exit("latexDelimitedMath");
      return ok;
    }
    if (code !== backslash) return data(code);
    effects.consume(code);
    return data;
  }
};

export const remarkLatexDelimiters: Plugin = function () {
  const data = this.data();
  (data.micromarkExtensions ??= []).push({ text: { [backslash]: { tokenize: tokenizeLatexMath } } });
  (data.fromMarkdownExtensions ??= []).push({
    enter: {
      latexDelimitedMath() {
        this.buffer();
      },
    },
    exit: {
      latexDelimitedMath(token) {
        this.resume();
        const raw = this.sliceSerialize(token);
        const value = raw.slice(2, -2).trim();
        const display = raw.startsWith("\\[");
        this.enter({
          type: "inlineMath", value,
          data: {
            hName: "code",
            hProperties: { className: ["language-math", display ? "math-display" : "math-inline"] },
            hChildren: [{ type: "text", value }],
          },
        }, token);
        this.exit(token);
      },
    },
  });
};

export function prepareMath({ streaming }: { streaming: boolean }) {
  return (tree: Root, file: { toString(): string }) => {
    const source = file.toString();

    function visit(parent: Root | Element) {
      for (const node of parent.children) {
        if (node.type !== "element") continue;
        const start = node.position?.start.offset;
        const end = node.position?.end.offset;
        const classes = node.properties.className;
        if (node.tagName === "code" && Array.isArray(classes) &&
            classes.includes("math-inline") && start !== undefined && source.startsWith("$$", start)) {
          node.properties.className = ["language-math", "math-display"];
        } else if (streaming && node.tagName === "pre" && start !== undefined && end !== undefined) {
          const code = node.children[0];
          const codeClasses = code?.type === "element" && code.properties.className;
          if (Array.isArray(codeClasses) && codeClasses.includes("math-display")) {
            const raw = source.slice(start, end);
            const opening = /^\${2,}/.exec(raw);
            const closing = /(?:\r\n?|\n)[ \t>]*(\${2,})[ \t]*$/.exec(raw);
            const content = code.type === "element" && code.children[0];
            const body = content && content.type === "text" ? content.value : "";
            // An indented would-be closer can be part of the formula rather than a fence.
            const lastLineIsBody = body && body.split(/\r\n?|\n/).length >= raw.split(/\r\n?|\n/).length - 1;
            if (opening && (!closing || closing[1].length < opening[0].length || lastLineIsBody)) {
              node.tagName = "p";
              node.properties.className = ["whitespace-pre-wrap"];
              node.children = [{ type: "text", value: raw }];
              continue;
            }
          }
        }
        visit(node);
      }
    }

    visit(tree);
  };
}

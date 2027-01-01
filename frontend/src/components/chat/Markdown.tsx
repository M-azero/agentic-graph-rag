import bash from "highlight.js/lib/languages/bash";
import json from "highlight.js/lib/languages/json";
import python from "highlight.js/lib/languages/python";
import sql from "highlight.js/lib/languages/sql";
import typescript from "highlight.js/lib/languages/typescript";
import xml from "highlight.js/lib/languages/xml";
import yaml from "highlight.js/lib/languages/yaml";
import { memo } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import rehypeHighlight from "rehype-highlight";
import remarkGfm from "remark-gfm";

import { FIGURES, type FigureName } from "../../lib/figures";
import { markAnswer, readMark } from "../../lib/marks";
import { Figure } from "../figures/Figure";
import { Blank } from "./Blank";
import { Maths } from "./Maths";

// highlight.js registers ~190 languages by default, which is most of a
// megabyte for grammars nobody in this app will use. These cover what a
// document-grounded assistant actually emits; anything else renders as plain
// monospace, which is a fine outcome.
const LANGUAGES = { python, typescript, javascript: typescript, bash, json, yaml, sql, xml };

const COMPONENTS: Components = {
  // Links from a model can point anywhere: open them in a new tab and strip
  // the opener reference.
  a: ({ node, ...props }) => <a {...props} target="_blank" rel="noopener noreferrer" />,
  // Formulas and citations arrive as marked code spans (lib/marks).
  code: ({ node, children, ...props }) => {
    const mark = typeof children === "string" ? readMark(children) : null;
    if (mark?.kind === "maths") return <Maths tex={mark.tex} display={mark.display} />;
    if (mark?.kind === "source") return <span className="source-note">[{mark.name}]</span>;
    if (mark?.kind === "blank") return <Blank index={mark.index} />;
    return <code {...props}>{children}</code>;
  },
  // A block that describes a figure is drawn.
  pre: ({ node, children, ...props }) => {
    const code = node?.children[0];
    if (code?.type === "element") {
      const classes = code.properties.className;
      const kind = FIGURES.find((f) => Array.isArray(classes) && classes.includes(`language-${f}`));
      const text = code.children[0];
      if (kind && text?.type === "text") return <Figure kind={kind as FigureName} text={text.value} />;
    }
    return <pre {...props}>{children}</pre>;
  },
};

const INLINE: Components = { ...COMPONENTS, p: ({ children }) => <>{children}</> };

/** A line of it inside something else: an option, the face of a card. */
export const Inline = memo(function Inline({ children }: { children: string }) {
  return (
    <span className="prose-answer" dir="auto">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={INLINE}>
        {markAnswer(children)}
      </ReactMarkdown>
    </span>
  );
});

/** Renders an answer's markdown, with its maths and its figures.
 *
 *  Memoized on the text because streaming re-renders this on every token, and
 *  re-parsing the whole document each time is what makes a stream feel slow.
 *  GFM adds the tables the agent is told it may use. */
export const Markdown = memo(function Markdown({ children }: { children: string }) {
  return (
    <div className="prose-answer" dir="auto">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[
          [rehypeHighlight, { languages: LANGUAGES, detect: true, plainText: FIGURES }],
        ]}
        components={COMPONENTS}
      >
        {markAnswer(children)}
      </ReactMarkdown>
    </div>
  );
});

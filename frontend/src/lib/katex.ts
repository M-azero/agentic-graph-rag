// KaTeX and its fonts, in a chunk of their own: only an answer with maths in
// it fetches them.

import katex from "katex";
import "katex/dist/katex.min.css";

export function drawMaths(tex: string, display: boolean): string {
  return katex.renderToString(tex, {
    displayMode: display,
    throwOnError: false, // shows the source instead
    errorColor: "currentColor",
    strict: "ignore", // "Ω" and "μ" are typed as they are
    maxSize: 20,
    maxExpand: 200,
  });
}

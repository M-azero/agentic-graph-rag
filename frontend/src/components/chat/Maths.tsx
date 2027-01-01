import { memo, useEffect, useMemo, useState } from "react";

type Draw = (tex: string, display: boolean) => string;

// Fetched once, by the first formula on the page.
let ready: Draw | null = null;
let fetching: Promise<Draw> | null = null;

/** Resolves when every formula on the page so far can be drawn. */
export const mathsReady = async (): Promise<void> => void (await fetching);

function useDraw(): Draw | null {
  const [draw, setDraw] = useState<Draw | null>(() => ready);
  useEffect(() => {
    if (draw) return;
    let here = true;
    fetching ??= import("../../lib/katex").then((m) => (ready = m.drawMaths));
    fetching.then(
      (d) => here && setDraw(() => d),
      () => (fetching = null), // offline: the next formula tries again
    );
    return () => {
      here = false;
    };
  }, [draw]);
  return draw;
}

/** A formula, set by KaTeX. Until that has arrived, or if it never does, its
 *  source is shown. */
export const Maths = memo(function Maths({ tex, display }: { tex: string; display: boolean }) {
  const draw = useDraw();
  const html = useMemo(() => draw?.(tex, display), [draw, tex, display]);
  const frame = display ? "maths-display" : undefined;
  if (!html) return <span className={frame}>{tex}</span>;
  // KaTeX escapes everything it is given and is not asked to trust links.
  return <span className={frame} dangerouslySetInnerHTML={{ __html: html }} />;
});

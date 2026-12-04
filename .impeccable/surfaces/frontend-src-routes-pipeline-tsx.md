---
version: 1
slug: "frontend-src-routes-pipeline-tsx"
primary_target: "frontend/src/routes/Pipeline.tsx"
related_targets: ["frontend/src/components/pipeline/Sky.tsx","frontend/src/lib/runtree.ts"]
---

# Pipeline inspector: the run as a star cluster

Mode: Experience inside an Operate app. The visitor is inside the run itself: they explore it, then act on it (ask, replay, open a past run). Code-led: no image generation in this harness.

Audience and job: developers and recruiters who want to see how a graph-RAG agent works inside, and users checking why an answer came out as it did. Task: trace a question or open a past run, watch it ignite, explore every stage down to the passages each search found, replay it.

Constraints: the tree is real data only: trace steps nested by `parent_id`, passages from each search's `output.top`. Before a run, the designed pipeline shows faint. Steps stream live on query runs and on a running ingest. Tracing may be off (404): the page says so. Reduced motion: no camera flights, no spikes or travelling light, children appear without growing. Touch: one-finger pan, pinch zoom.

Memorable moment: a run igniting ring by ring around the question, each search's passages spilling outward as a cluster of small stars in that search's emission colour, then replaying it on the scrubber.

## Direction contract

THESIS: A run is a star cluster. The question is the core; everything the pipeline did radiates outward as a tree of stars, one ring per level of depth, time running clockwise from the top. Refuses the category default: a left-to-right flowchart of rounded boxes inside a card, with panels stacked under it.

OWN-WORLD: The Narrowband world, unchanged. Stars on a star-chart graticule (hairline rings named stages, calls, searches, passages), gas clouds in OIII, H-alpha and SII for the three searches, starlight for everything that joins or judges. Labels in ink at constant screen size, revealed by zoom. Controls are solid plates floating over the sky; no glass.

STORY: The visitor asks a question or opens a past run, watches the cluster ignite ring by ring, then explores it: drag, zoom, select a star to read what it received and returned, open a branch down to the passages, replay the run on the scrubber.

FIRST VIEWPORT: The sky fills the whole route under the app header. Top left: title, pipeline switch, Recent runs. Centre: the cluster fitted to the free area. Bottom centre: the dock, replay strip above the question field, Run as the one starlight action. Mid-right: zoom, fit, open or fold all. Right: the detail plate slides in when a star is selected.

FORM: seed: none (pinned) "it most be as a nebula and stars also it cover the page as a tree graph and can be explored with interactive and animtion way"; structure answers: the real run, radial galaxy, controls floating over the sky. Signature interaction: ignition in rings. A star flares with spikes while it works, its gas brightens, and its children grow outward from it. Motion grammar: grow (children emerge from the parent, ease-out, staggered), fly (the camera glides to a selected star), slide (plates), replay (time scrubs the whole cluster).

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance

VERDICT (2026-12-03, inline finish review against the craft floor, not the separate reviewer agent): ships. Checked at 1440x900 and 390x844 in both themes, live, finished, folded, selected, replay and drawer states, with keyboard (Enter, Left/Right, Escape) and pointer. Detector: clean. No rasters ship; the page is code-led. Known limits: a run past 64 passages opens folded; on a phone the deeper rings start off-screen and are reached by dragging.

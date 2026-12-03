---
version: 1
slug: "frontend-src-routes-chat-tsx"
primary_target: "frontend/src/routes/Chat.tsx"
related_targets: ["frontend/src/routes/Pipeline.tsx","frontend/src/components/DocumentsPanel.tsx","frontend/src/routes/Account.tsx"]
---

# App surfaces: chat, pipeline, documents, account

Mode: Operate (chat, pipeline inspector, documents panel, account dashboard). The landing page is a separate Persuade surface with its own brief.

Audience and job: learners, professionals and developers asking their own documents questions and watching how the answer is built. Task: ask, read a streamed answer, check sources, upload documents and see them ingested, inspect a run.

Constraints: answers stream as provisional drafts; the `final` event wins and may retract (blocked) or rewrite (redacted, revised) the draft. Steps stream on chat and inspector runs; ingest progress streams from `/ingest/{id}/events`. Tracing may be off: chat must work without steps. Reduced motion collapses the nebula to a still frame.

Memorable moment: the run strip above each answer, where every stage the question passes through ignites in sequence, and the three retrieval legs light in their own emission colours before compositing to white at fusion.

## Direction contract

THESIS: The answer is an exposure. A question is a photon passing through the pipeline; each stage it touches ignites like a young star lighting the gas around it, and the text develops on the plate until the guard fixes it. Refuses the category default: a chat column with a spinner, and a boxes-and-arrows flowchart.

OWN-WORLD: Narrowband astrophotography. Ground is a generated, slowly drifting emission nebula over deep space (dark "exposure" theme) or its glass-plate negative (light "plate" theme). Three emission channels do real work: OIII teal = vector leg (meaning), H-alpha amber = graph leg (relationships), SII rose = keyword leg (exact terms); fusion composites them to white starlight. The running stage alone carries JWST-style 6+2 diffraction spikes. Archivo variable, expanded width for headings, normal width for UI; mono only for code and ids. Solid plate panels with hairline borders, no glass.

STORY: The visitor understands that the answer is built in visible stages, believes it because the stages are real and the guard's verdict is shown, and asks, uploads and inspects without leaving the flow.

FIRST VIEWPORT: Chat. Left: shelf and threads rail (collapsible). Centre: observation log, max 46rem, each turn = question, run strip (stage stars on a filament, live), answer developing below it, source catalogue entries tinted by channel. Bottom: composer docked to the log width, mode and model pickers inside it. Right: documents and run-inspector panels slide over from the edge. Nebula field visible in the gutters, dimmed under the log.

FORM: seed: none (pinned) — "the them will be insperid from the nebula all will be interactive and slide and can be as streaiming ... the digram will be in another form as nebula also in another creative shipe and most be streaimg also it will light on in each step and can be interacivte"

Signature interaction: ignition. A stage star flares with diffraction spikes while running, the gas around it brightens, then it settles to a steady point with its catalogue readout. Motion grammar: develop (blur-to-sharp, dim-to-bright, exponential ease-out), slide for panels, fix (draft text brightens to full contrast when `final` confirms it; fades out when retracted).

FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance

// The shelf's documents, and every upload into it as it happens.
//
// An upload is told in two parts, both live: the bytes going up (a bar, from
// the browser's own upload progress), then the ingest itself — read, chunk,
// embed, store, extract, connect — lit stage by stage from the server's event
// stream, in the same stars and emission colours as a chat answer's run.

import clsx from "clsx";
import {
  Activity,
  CloudDownload,
  FileText,
  Trash2,
  TriangleAlert,
  Upload as UploadIcon,
  X,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import {
  ApiError,
  deleteFile,
  drivePickerConfig,
  followIngest,
  ingestStatus,
  listFiles,
  shelves as shelvesApi,
  uploadFile,
  type DrivePickerConfig,
  type IngestJob,
  type LimitDetail,
  type StoredFile,
  type TraceStep,
} from "../api";
import { chooseFromDrive, DriveError, prepareDrive } from "../lib/drive";
import { pulse } from "../lib/nebula";
import { ingestStations } from "../lib/run";
import { QuotaBanner } from "./chat/QuotaBanner";
import { Star } from "./chat/RunStrip";
import { Alert, Button, Skeleton, Spinner } from "./ui";

const POLL_MS = 1500;
// ~3 minutes. Past that a document still reading "uploaded" is not slow, it is
// a job that died with the process that owned it — and polling for it forever
// is the needless-request problem, not a fix for it.
const MAX_STALE_POLLS = 120;
// Mirrors the loader registry in `graphrag/ingestion/loaders/__init__.py`.
// This list only filters the file picker — the server decides for real, and
// returns 415 for anything no loader claims. Keep them in step.
const SUFFIXES = [
  ".pdf",
  ".docx", ".pptx",
  ".txt", ".md", ".markdown", ".rst",
  ".html", ".htm",
  ".csv", ".tsv", ".xlsx", ".xlsm",
  ".json", ".jsonl", ".ndjson",
  ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tiff",
];
const ACCEPT = SUFFIXES.join(",");

type Phase = "uploading" | "queued" | "running" | "done" | "partial" | "error";

interface Job {
  key: string;
  jobId?: string;
  name: string;
  // "partial": stored and searchable, but entity extraction failed for some
  // chunks so the knowledge graph is incomplete. A degraded success.
  phase: Phase;
  /** Upload progress, 0–1, while the bytes are going up. */
  sent: number;
  steps: TraceStep[];
  detail?: string;
  chunks?: number;
  entities?: number;
}

const SETTLED: Phase[] = ["done", "partial", "error"];

export function DocumentsPanel({
  onClose,
  shelfId,
  shelfName,
  onChanged,
  examMode,
  className,
}: {
  onClose: () => void;
  /** Which shelf's documents to show and upload into. Null is the default shelf. */
  shelfId: string | null;
  shelfName: string;
  /** An exam shelf: past papers are read for their lecturer, year and
   *  questions as they are added. */
  examMode?: boolean;
  /** Fires after an upload finishes or a document is deleted, so the shelf
   *  picker's per-shelf counts stay honest. */
  onChanged?: () => void;
  className?: string;
}) {
  const [files, setFiles] = useState<StoredFile[]>([]);
  const [used, setUsed] = useState(0);
  const [limit, setLimit] = useState(0);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState("");
  const [quota, setQuota] = useState<LimitDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [leaving, setLeaving] = useState(false);
  // Google Drive import: null when the server has no Google project for it.
  const [drive, setDrive] = useState<DrivePickerConfig | null>(null);
  const [driveBusy, setDriveBusy] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);
  // Live streams per job, so closing the panel or switching shelf stops them.
  const streams = useRef(new Map<string, AbortController>());
  // The jobs as of the last render, for effects that must not re-run on every
  // job update; and the ingests already re-attached, so each one is once.
  const jobsRef = useRef<Job[]>([]);
  jobsRef.current = jobs;
  const resumed = useRef(new Set<string>());

  const refresh = useCallback(async () => {
    try {
      const data = await listFiles(shelfId);
      setFiles(data.files);
      // Account-wide, not per shelf — the file quota is held once across all of
      // them, so "3 of 10" has to mean the same thing on every shelf.
      setUsed(data.used);
      setLimit(data.limit);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load documents.");
    } finally {
      setLoading(false);
    }
  }, [shelfId]);

  // Re-reads when the shelf changes, and drops the previous shelf's in-flight
  // jobs — those belong to documents this panel no longer shows.
  useEffect(() => {
    setLoading(true);
    setJobs([]);
    setError("");
    void refresh();
    const live = streams.current;
    const seen = resumed.current;
    return () => {
      live.forEach((c) => c.abort());
      live.clear();
      seen.clear();
    };
  }, [refresh]);

  // Re-attach to ingests still running that this panel holds no job for. The
  // panel's jobs live in memory, so leaving the page — the pipeline inspector,
  // say — or reloading drops them while the server keeps reading. Seen in
  // production: five uploads, a visit to the inspector, and every one came
  // back as a bare spinner. `job_id` is on the row, and the event stream
  // replays the steps so far, so the stations pick up where the ingest is.
  useEffect(() => {
    const held = new Set(jobsRef.current.map((j) => j.jobId));
    // An upload whose response has not landed yet has a row but no job id on
    // its card: the upload flow will follow it, so leave it alone.
    const arriving = new Set(jobsRef.current.filter((j) => !j.jobId).map((j) => j.name));
    const pending = files.filter(
      (f) =>
        f.status === "uploaded" &&
        f.job_id &&
        !held.has(f.job_id) &&
        !resumed.current.has(f.job_id) &&
        !arriving.has(f.name),
    );
    if (!pending.length) return;
    const fresh: Job[] = pending.map((f) => ({
      key: `resume-${f.job_id}`,
      jobId: f.job_id!,
      name: f.name,
      phase: "running",
      sent: 1,
      steps: [],
    }));
    for (const job of fresh) resumed.current.add(job.jobId!);
    setJobs((prev) => [...fresh, ...prev]);
    for (const job of fresh) void follow(job.key, job.jobId!);
    // follow and setJobs only touch state setters and refs.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [files]);

  // A document the server is still ingesting that this browser holds no job
  // for — reopened panel, reloaded page, another device. Bounded, because an
  // ingest killed by a restart leaves the row "uploaded" permanently.
  const stalePolls = useRef(0);
  useEffect(() => {
    if (!files.some((f) => f.status === "uploaded")) {
      stalePolls.current = 0;
      return;
    }
    if (stalePolls.current >= MAX_STALE_POLLS) return;
    const timer = setInterval(() => {
      stalePolls.current += 1;
      void refresh();
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [files, refresh]);

  const patch = (key: string, change: Partial<Job> | ((j: Job) => Partial<Job>)) =>
    setJobs((prev) =>
      prev.map((j) => (j.key === key ? { ...j, ...(typeof change === "function" ? change(j) : change) } : j)),
    );

  function settle(key: string, job: IngestJob) {
    const phase = (job.status as Phase) ?? "running";
    patch(key, { phase, detail: job.detail, chunks: job.chunks, entities: job.entities });
    if (phase === "done" || phase === "partial") {
      pulse("star", 0.8);
      void refresh();
      onChanged?.();
    }
  }

  /** Follow one ingest live; fall back to polling if the stream is refused
   *  (an older server, or a proxy that buffers event streams). */
  async function follow(key: string, jobId: string) {
    const controller = new AbortController();
    streams.current.set(key, controller);
    let last: IngestJob | null = null;
    try {
      await followIngest(
        jobId,
        {
          onStatus: (job) => {
            last = job;
            settle(key, job);
          },
          onStep: (step) => {
            if (step.status === "running") {
              pulse(step.name.includes("embed") ? "oiii" : step.name.includes("extract") || step.name.includes("graph_write") ? "halpha" : "star", 0.5);
            }
            patch(key, (j) => {
              const i = j.steps.findIndex((s) => s.id === step.id);
              const steps = i < 0 ? [...j.steps, step] : j.steps.map((s, k) => (k === i ? step : s));
              return { steps, phase: j.phase === "queued" ? "running" : j.phase };
            });
          },
        },
        controller.signal,
      );
    } catch {
      if (controller.signal.aborted) return;
    } finally {
      streams.current.delete(key);
    }
    const finalStatus = (last as IngestJob | null)?.status as Phase | undefined;
    if (finalStatus && SETTLED.includes(finalStatus)) return;
    // The stream ended without a settled status: poll until it settles.
    for (let i = 0; i < MAX_STALE_POLLS; i++) {
      await new Promise((r) => setTimeout(r, POLL_MS));
      try {
        const job = await ingestStatus(jobId);
        settle(key, job);
        if (SETTLED.includes(job.status as Phase)) return;
      } catch {
        /* a transient failure resolves on the next tick */
      }
    }
  }

  useEffect(() => {
    drivePickerConfig().then(setDrive, () => setDrive(null));
  }, []);

  /** `problems`: files that never made it this far (from Drive), told
   *  alongside whatever the uploads themselves run into. */
  async function upload(fileList: globalThis.FileList | File[] | null, problems: string[] = []) {
    if (!fileList?.length && problems.length === 0) return;
    setError(problems.join(" "));
    setQuota(null);
    const tell = (message: string) => setError((prev) => (prev ? `${prev} ${message}` : message));

    for (const file of Array.from(fileList ?? [])) {
      const key = `${Date.now()}-${file.name}`;
      setJobs((prev) => [{ key, name: file.name, phase: "uploading", sent: 0, steps: [] }, ...prev]);
      try {
        const { job_id } = await uploadFile(file, shelfId, (sent) => patch(key, { sent }));
        patch(key, { jobId: job_id, phase: "queued", sent: 1 });
        void follow(key, job_id);
      } catch (err) {
        setJobs((prev) => prev.filter((j) => j.key !== key));
        if (err instanceof ApiError && err.limit) setQuota(err.limit);
        else tell(err instanceof Error ? err.message : `Could not upload ${file.name}.`);
      }
    }
  }

  async function fromDrive() {
    if (!drive) return;
    setError("");
    setDriveBusy("Waiting for Google…");
    try {
      const { files: picked, problems } = await chooseFromDrive(drive, SUFFIXES, (count) =>
        setDriveBusy(count === 1 ? "Getting 1 file from Drive…" : `Getting ${count} files from Drive…`),
      );
      // From here each file has its own row, as if it had been dropped in.
      setDriveBusy("");
      await upload(picked, problems);
    } catch (err) {
      // An empty message: the user closed Google's window themselves.
      if (!(err instanceof DriveError && !err.message)) {
        setError(err instanceof Error && err.message ? err.message : "Couldn't add files from Drive.");
      }
    } finally {
      setDriveBusy("");
    }
  }

  // Google's libraries load when the user reaches for the button, not before:
  // nothing is fetched from Google for anyone who never uses it.
  const warmDrive = () => void prepareDrive().catch(() => undefined);

  async function remove(file: StoredFile) {
    try {
      await deleteFile(file.file_id);
      await refresh();
      onChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not delete the document.");
    }
  }

  const atLimit = limit > 0 && used >= limit;
  // A file the live list already shows does not need a second row below.
  const followed = new Set(jobs.filter((j) => !SETTLED.includes(j.phase)).map((j) => j.jobId));

  return (
    <aside
      aria-label={`Documents on ${shelfName}`}
      className={clsx(
        "plate flex w-[22rem] shrink-0 flex-col overflow-hidden",
        leaving ? "animate-slide-out-right" : "animate-slide-in-right",
        className,
      )}
      onAnimationEnd={(e) => {
        if (leaving && e.target === e.currentTarget) onClose();
      }}
    >
      <header className="flex items-start justify-between gap-3 border-b border-line/10 px-4 py-3">
        {/* Named, because an upload here lands on this shelf and nowhere else. */}
        <div className="min-w-0">
          <h2 className="truncate text-base font-semibold text-strong [font-stretch:110%]" title={shelfName}>
            {shelfName}
          </h2>
          {limit > 0 && (
            <p className="tabular text-xs text-muted" title="Counted across all your shelves">
              {used} of {limit} documents used
            </p>
          )}
        </div>
        <button
          type="button"
          onClick={() => setLeaving(true)}
          aria-label="Close documents"
          className="-mr-1 rounded-md p-1.5 text-muted transition-colors hover:bg-line/[0.07] hover:text-strong"
        >
          <X className="h-4 w-4" />
        </button>
      </header>

      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
        {quota && <QuotaBanner detail={quota} />}
        {error && <Alert>{error}</Alert>}

        <button
          type="button"
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragging(false);
            void upload(e.dataTransfer.files);
          }}
          onClick={() => inputRef.current?.click()}
          disabled={atLimit}
          className={clsx(
            "flex w-full flex-col items-center rounded-lg border border-dashed px-4 py-6 text-center transition-[border-color,background-color] duration-200",
            "disabled:pointer-events-none disabled:opacity-50",
            dragging
              ? "border-star/70 bg-star/[0.06]"
              : "border-line/25 hover:border-line/45 hover:bg-line/[0.03]",
          )}
        >
          <UploadIcon className="mb-2 h-4 w-4 text-muted" />
          <span className="text-sm font-medium text-strong">
            {atLimit ? "Document limit reached" : dragging ? "Drop to add" : "Drop files or choose them"}
          </span>
          <span className="mt-0.5 text-xs text-muted">PDF, Word, slides, text, spreadsheets, images</span>
        </button>
        {drive && (
          <Button
            className="w-full"
            disabled={atLimit}
            loading={driveBusy !== ""}
            onPointerEnter={warmDrive}
            onFocus={warmDrive}
            onClick={() => void fromDrive()}
          >
            {driveBusy === "" && <CloudDownload className="h-4 w-4" />}
            {driveBusy || "Add from Google Drive"}
          </Button>
        )}
        {examMode && <ExamNote shelfId={shelfId} hasFiles={files.length > 0} />}
        <input
          ref={inputRef}
          type="file"
          multiple
          accept={ACCEPT}
          className="hidden"
          onChange={(e) => {
            void upload(e.target.files);
            e.target.value = "";
          }}
        />

        {jobs.length > 0 && (
          <ul className="space-y-2" aria-label="Uploads" aria-live="polite">
            {jobs.map((job) => (
              <JobRow
                key={job.key}
                job={job}
                onDismiss={() => setJobs((prev) => prev.filter((j) => j.key !== job.key))}
              />
            ))}
          </ul>
        )}

        <section aria-label="Documents">
          {loading ? (
            <div className="space-y-2">
              {[0, 1, 2].map((i) => (
                <Skeleton key={i} className="h-7 w-full" />
              ))}
            </div>
          ) : files.length === 0 ? (
            <p className="px-1 py-2 text-sm text-muted">
              Nothing on this shelf yet. Add a document and it can be asked about as soon
              as it has been read.
            </p>
          ) : (
            <ul className="-mx-1 space-y-px">
              {files
                .filter((f) => !followed.has(f.job_id ?? undefined))
                .map((file) => (
                  <FileRow key={file.file_id} file={file} onDelete={() => void remove(file)} />
                ))}
            </ul>
          )}
        </section>
      </div>
    </aside>
  );
}

function JobRow({ job, onDismiss }: { job: Job; onDismiss: () => void }) {
  const finished = SETTLED.includes(job.phase);
  const stages = ingestStations(job.steps, finished);
  const current = stages.find((s) => s.state === "running");

  const status =
    job.phase === "uploading"
      ? `Uploading, ${Math.round(job.sent * 100)}%`
      : job.phase === "queued"
        ? "Waiting for a worker"
        : job.phase === "running"
          ? current
            ? `${current.label}: ${current.about.replace(/\.$/, "")}`
            : "Reading"
          : job.phase === "done"
            ? `Ready${job.chunks ? `, ${job.chunks} passages` : ""}${job.entities ? `, ${job.entities} entities` : ""}`
            : job.phase === "partial"
              ? "Searchable, but the graph is incomplete"
              : "Could not be read";

  return (
    <li className="rounded-lg bg-plate-2 px-3 py-2.5 animate-slide-in-up">
      <div className="flex items-center gap-2">
        <span className="min-w-0 flex-1 truncate text-sm font-medium text-strong" title={job.name}>
          {job.name}
        </span>
        {finished && job.jobId && (
          <Link
            to={`/pipeline?run=${encodeURIComponent(job.jobId)}`}
            className="shrink-0 text-xs text-muted underline decoration-line/30 underline-offset-[3px] hover:text-strong"
          >
            Inspect
          </Link>
        )}
        {finished && (
          <button
            type="button"
            onClick={onDismiss}
            aria-label={`Dismiss ${job.name}`}
            className="shrink-0 rounded p-0.5 text-muted hover:text-strong"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        )}
      </div>

      {job.phase === "uploading" ? (
        <div className="mt-2.5 h-1 overflow-hidden rounded-full bg-line/10">
          <div
            className="h-full origin-left rounded-full bg-star transition-transform duration-200 ease-out"
            style={{ transform: `scaleX(${Math.max(0.02, job.sent)})` }}
          />
        </div>
      ) : (
        <ol className="mt-2.5 grid grid-cols-6 gap-1" aria-label="Ingest stages">
          {stages.map((s) => (
            <li key={s.id} className="flex flex-col items-center gap-1" title={s.about}>
              <Star state={s.state} channel={s.channel} size="sm" />
              <span
                className={clsx(
                  "text-2xs",
                  s.state === "ok" || s.state === "running" ? "text-body" : s.state === "error" ? "text-danger" : "text-muted",
                )}
              >
                {s.label}
              </span>
            </li>
          ))}
        </ol>
      )}

      <p
        className={clsx(
          "mt-2 text-xs",
          job.phase === "error" ? "text-danger" : job.phase === "partial" ? "text-caution" : "text-muted",
        )}
      >
        {status}
      </p>
      {(job.phase === "error" || job.phase === "partial") && job.detail && (
        <p className="mt-1 text-xs text-muted">{job.detail}</p>
      )}
    </li>
  );
}

function FileRow({ file, onDelete }: { file: StoredFile; onDelete: () => void }) {
  return (
    <li className="group flex items-center gap-2.5 rounded-md px-1 py-1.5 hover:bg-line/[0.04]">
      {/* The durable outcome, read from the row itself — the live list above
          is component state and is gone as soon as this panel closes. */}
      {file.status === "uploaded" ? (
        <Spinner className="h-3.5 w-3.5 shrink-0 text-muted" />
      ) : file.status === "error" ? (
        <TriangleAlert className="h-3.5 w-3.5 shrink-0 text-danger" />
      ) : (
        <FileText className="h-3.5 w-3.5 shrink-0 text-muted" />
      )}
      <span
        className={clsx(
          "min-w-0 flex-1 truncate text-sm",
          file.status === "error" ? "text-muted line-through" : "text-body",
        )}
        title={file.name}
      >
        {file.name}
      </span>
      <span className="tabular shrink-0 text-xs text-muted">
        {file.status === "uploaded"
          ? "reading"
          : file.status === "error"
            ? "failed"
            : file.chunks
              ? `${file.chunks} passages`
              : ""}
      </span>
      {/* An ingest is traced under its job id, so this is the run — the only
          way to reach it once the upload's own live row has gone. */}
      {file.job_id && file.status !== "uploaded" && (
        <Link
          to={`/pipeline?run=${encodeURIComponent(file.job_id)}`}
          aria-label={`Inspect how ${file.name} was read`}
          title="Inspect how this document was read"
          className="rounded p-1 text-muted opacity-0 transition-opacity hover:text-strong focus-visible:opacity-100 group-hover:opacity-100"
        >
          <Activity className="h-3.5 w-3.5" />
        </Link>
      )}
      <button
        type="button"
        onClick={onDelete}
        aria-label={`Delete ${file.name}`}
        className="rounded p-1 text-muted opacity-0 transition-opacity hover:text-danger focus-visible:opacity-100 group-hover:opacity-100"
      >
        <Trash2 className="h-3.5 w-3.5" />
      </button>
    </li>
  );
}

/** On an exam shelf: what happens to the papers, and a way to read the ones
 *  added before the shelf was in exam mode. */
function ExamNote({ shelfId, hasFiles }: { shelfId: string | null; hasFiles: boolean }) {
  const [state, setState] = useState<"idle" | "busy" | "done" | "error">("idle");
  const [message, setMessage] = useState("");

  async function read() {
    setState("busy");
    try {
      const { files } = await shelvesApi.readPapers(shelfId ?? "default");
      setMessage(
        files === 0
          ? "Every paper here has been read."
          : `Reading ${files} ${files === 1 ? "file" : "files"}. This takes a minute or two.`,
      );
      setState("done");
    } catch (err) {
      setMessage(err instanceof Error ? err.message : "Could not start reading the papers.");
      setState("error");
    }
  }

  return (
    <div className="rounded-lg border border-line/15 px-3 py-2.5 text-xs text-muted">
      <p>
        <span className="font-medium text-body">Exam mode.</span> Past papers added here are read
        for their lecturer, year and questions. Then ask <span className="font-mono">/exam</span>,{" "}
        <span className="font-mono">/predict</span> or <span className="font-mono">/mock</span>.
      </p>
      {hasFiles && state !== "done" && (
        <button
          type="button"
          onClick={() => void read()}
          disabled={state === "busy"}
          className="mt-1.5 font-medium text-body underline-offset-2 hover:text-strong hover:underline disabled:opacity-50"
        >
          {state === "busy" ? "Starting…" : "Read papers added earlier"}
        </button>
      )}
      {message && (
        <p role="status" className={clsx("mt-1.5", state === "error" && "text-danger")}>
          {message}
        </p>
      )}
    </div>
  );
}

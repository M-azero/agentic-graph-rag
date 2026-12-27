// Google Drive import, done in the browser.
//
// Google's picker shows the user's Drive and the user picks files. A token
// from Google Identity Services with the `drive.file` scope then reads exactly
// those files and nothing else in the Drive. Each is downloaded here (Google
// Docs, Sheets and Slides exported to Word, Excel and PowerPoint) and handed
// to the ordinary upload. So the server holds no Google credentials, and a
// Drive file meets the same quotas and checks as any other upload.
//
// Nothing loads from Google until the user reaches for the button.

import type { DrivePickerConfig } from "../api";

const SCOPE = "https://www.googleapis.com/auth/drive.file";
const FILES = "https://www.googleapis.com/drive/v3/files";

/** Google's own formats, and what each is exported as. */
const EXPORTS: Record<string, { mime: string; ext: string }> = {
  "application/vnd.google-apps.document": {
    mime: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ext: ".docx",
  },
  "application/vnd.google-apps.spreadsheet": {
    mime: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ext: ".xlsx",
  },
  "application/vnd.google-apps.presentation": {
    mime: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ext: ".pptx",
  },
};

/** Files a loader reads, by type, with the suffix to add when a name has none:
 *  the server decides what a file is by its suffix. */
const SUFFIX_FOR: Record<string, string> = {
  "application/pdf": ".pdf",
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
  "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
  "application/vnd.ms-excel.sheet.macroEnabled.12": ".xlsm",
  "text/plain": ".txt",
  "text/markdown": ".md",
  "text/x-markdown": ".md",
  "text/x-rst": ".rst",
  "text/html": ".html",
  "text/csv": ".csv",
  "text/tab-separated-values": ".tsv",
  "application/json": ".json",
  "application/x-ndjson": ".ndjson",
  "image/png": ".png",
  "image/jpeg": ".jpg",
  "image/webp": ".webp",
  "image/gif": ".gif",
  "image/bmp": ".bmp",
  "image/tiff": ".tiff",
};

const PICKABLE = [...Object.keys(EXPORTS), ...Object.keys(SUFFIX_FOR)].join(",");

// -- Google's globals, as much of them as this file touches ---------------------

interface TokenResponse {
  access_token?: string;
  expires_in?: number | string;
  error?: string;
}

interface GoogleAccounts {
  oauth2: {
    initTokenClient(config: {
      client_id: string;
      scope: string;
      callback: (response: TokenResponse) => void;
      error_callback?: (error: { type?: string }) => void;
    }): { requestAccessToken(overrides?: { prompt?: string }): void };
  };
}

type PickerData = Record<string, unknown>;

interface DocsView {
  setIncludeFolders(on: boolean): DocsView;
  setSelectFolderEnabled(on: boolean): DocsView;
  setMode(mode: unknown): DocsView;
  setMimeTypes(types: string): DocsView;
  setEnableDrives?(on: boolean): DocsView;
}

interface PickerBuilder {
  addView(view: DocsView): PickerBuilder;
  enableFeature(feature: unknown): PickerBuilder;
  setOAuthToken(token: string): PickerBuilder;
  setDeveloperKey(key: string): PickerBuilder;
  setAppId(id: string): PickerBuilder;
  setTitle(title: string): PickerBuilder;
  setCallback(callback: (data: PickerData) => void): PickerBuilder;
  build(): { setVisible(on: boolean): void };
}

interface GooglePicker {
  PickerBuilder: new () => PickerBuilder;
  DocsView: new (viewId?: unknown) => DocsView;
  ViewId: { DOCS: unknown };
  DocsViewMode: { LIST: unknown };
  Feature: { MULTISELECT_ENABLED: unknown; SUPPORT_DRIVES?: unknown };
  Response: { ACTION: string; DOCUMENTS: string };
  Action: { PICKED: string; CANCEL: string };
  Document: { ID: string; NAME: string; MIME_TYPE: string };
}

declare global {
  interface Window {
    gapi?: {
      load(
        library: string,
        options: { callback: () => void; onerror: () => void; timeout?: number; ontimeout?: () => void },
      ): void;
    };
    google?: { accounts?: GoogleAccounts; picker?: GooglePicker };
  }
}

/** Something to tell the user. An empty message means they stopped it
 *  themselves, which needs no telling. */
export class DriveError extends Error {}

// -- loading ----------------------------------------------------------------------

const scripts = new Map<string, Promise<void>>();

function script(src: string): Promise<void> {
  let loading = scripts.get(src);
  if (!loading) {
    loading = new Promise<void>((resolve, reject) => {
      const el = document.createElement("script");
      el.src = src;
      el.async = true;
      el.onload = () => resolve();
      el.onerror = () => {
        scripts.delete(src);
        el.remove();
        reject(new DriveError("Couldn't reach Google. Check your connection, or a blocker, and try again."));
      };
      document.head.appendChild(el);
    });
    scripts.set(src, loading);
  }
  return loading;
}

let ready: Promise<void> | null = null;

/** Load Google's two libraries, once. Call it when the user reaches for the
 *  button: a browser lets a page open a sign-in window only right after a
 *  click, so the click itself should not have to wait for a download. */
export function prepareDrive(): Promise<void> {
  ready ??= Promise.all([
    script("https://accounts.google.com/gsi/client"),
    script("https://apis.google.com/js/api.js").then(
      () =>
        new Promise<void>((resolve, reject) => {
          if (!window.gapi) {
            reject(new DriveError("Couldn't load Google's file picker."));
            return;
          }
          window.gapi.load("picker", {
            callback: resolve,
            onerror: () => reject(new DriveError("Couldn't load Google's file picker.")),
            timeout: 15000,
            ontimeout: () => reject(new DriveError("Google's file picker took too long to load.")),
          });
        }),
    ),
  ]).then(
    () => undefined,
    (err) => {
      ready = null;
      throw err;
    },
  );
  return ready;
}

// -- signing in and picking -------------------------------------------------------

let token: { value: string; expires: number } | null = null;

function signIn(clientId: string): Promise<string> {
  if (token && token.expires > Date.now() + 60_000) return Promise.resolve(token.value);
  const accounts = window.google?.accounts;
  if (!accounts) return Promise.reject(new DriveError("Google's sign-in didn't load."));
  return new Promise((resolve, reject) => {
    accounts.oauth2
      .initTokenClient({
        client_id: clientId,
        scope: SCOPE,
        callback: (response) => {
          if (!response.access_token) {
            reject(new DriveError(response.error === "access_denied" ? "" : "Google didn't allow access to Drive."));
            return;
          }
          const seconds = Number(response.expires_in) || 3600;
          token = { value: response.access_token, expires: Date.now() + seconds * 1000 };
          resolve(response.access_token);
        },
        error_callback: (error) => {
          reject(
            new DriveError(
              error.type === "popup_failed_to_open"
                ? "Your browser blocked Google's sign-in window. Allow pop-ups for this site and try again."
                : "",
            ),
          );
        },
      })
      // Google asks for consent the first time only.
      .requestAccessToken({ prompt: "" });
  });
}

interface Picked {
  id: string;
  name: string;
  mimeType: string;
}

function pick(config: DrivePickerConfig, accessToken: string): Promise<Picked[]> {
  const picker = window.google?.picker;
  if (!picker) return Promise.reject(new DriveError("Google's file picker didn't load."));
  return new Promise((resolve) => {
    // LIST, not thumbnails: `drive.file` grants no access to them.
    const view = (shared: boolean) => {
      const v = new picker.DocsView(picker.ViewId.DOCS)
        .setIncludeFolders(true)
        .setSelectFolderEnabled(false)
        .setMode(picker.DocsViewMode.LIST)
        .setMimeTypes(PICKABLE);
      return shared && v.setEnableDrives ? v.setEnableDrives(true) : v;
    };
    let builder = new picker.PickerBuilder()
      .addView(view(false))
      .addView(view(true))
      .enableFeature(picker.Feature.MULTISELECT_ENABLED)
      .setOAuthToken(accessToken)
      .setDeveloperKey(config.api_key)
      // Required for `drive.file`: it is what lets this project read the files picked.
      .setAppId(config.app_id)
      .setTitle("Add files from Google Drive")
      .setCallback((data) => {
        const action = data[picker.Response.ACTION];
        if (action === picker.Action.CANCEL) resolve([]);
        if (action !== picker.Action.PICKED) return; // "loaded" and the like
        const docs = (data[picker.Response.DOCUMENTS] as Record<string, unknown>[] | undefined) ?? [];
        resolve(
          docs.map((doc) => ({
            id: String(doc[picker.Document.ID]),
            name: String(doc[picker.Document.NAME] ?? "Untitled"),
            mimeType: String(doc[picker.Document.MIME_TYPE] ?? ""),
          })),
        );
      });
    if (picker.Feature.SUPPORT_DRIVES) builder = builder.enableFeature(picker.Feature.SUPPORT_DRIVES);
    builder.build().setVisible(true);
  });
}

// -- downloading --------------------------------------------------------------------

async function why(res: Response, name: string): Promise<string> {
  let reason = "";
  try {
    const body = await res.json();
    reason = body?.error?.errors?.[0]?.reason ?? body?.error?.status ?? "";
  } catch {
    /* not JSON */
  }
  if (res.status === 401) {
    token = null;
    return "Google's sign-in has expired. Try again.";
  }
  if (reason === "exportSizeLimitExceeded") {
    return `${name} is too large for Google to convert (10 MB). Download it from Drive and upload the file instead.`;
  }
  if (res.status === 404) return `${name} couldn't be found in your Drive.`;
  return `Couldn't get ${name} from Drive.`;
}

async function download(file: Picked, accessToken: string, maxBytes: number, suffixes: string[]): Promise<File> {
  const auth = { Authorization: `Bearer ${accessToken}` };
  const id = encodeURIComponent(file.id);
  const limit = `the ${Math.round(maxBytes / (1024 * 1024))} MB limit`;
  const exported = EXPORTS[file.mimeType];
  let url: string;
  let type = file.mimeType;
  let suffix = SUFFIX_FOR[file.mimeType];

  if (exported) {
    url = `${FILES}/${id}/export?mimeType=${encodeURIComponent(exported.mime)}`;
    type = exported.mime;
    suffix = exported.ext;
  } else if (file.mimeType.startsWith("application/vnd.google-apps.")) {
    throw new DriveError(`${file.name}: this kind of Google file can't be added.`);
  } else {
    // Ask the size first, so a file over the limit is not downloaded to be refused.
    const meta = await fetch(`${FILES}/${id}?fields=size&supportsAllDrives=true`, { headers: auth });
    if (!meta.ok) throw new DriveError(await why(meta, file.name));
    const { size } = (await meta.json()) as { size?: string };
    if (size && Number(size) > maxBytes) throw new DriveError(`${file.name} is larger than ${limit}.`);
    url = `${FILES}/${id}?alt=media&supportsAllDrives=true`;
  }

  const res = await fetch(url, { headers: auth });
  if (!res.ok) throw new DriveError(await why(res, file.name));
  const blob = await res.blob();
  if (blob.size > maxBytes) throw new DriveError(`${file.name} is larger than ${limit}.`);

  // A converted Google file always gets its new suffix: a Doc titled
  // "Report.pdf" arrives as Word, not as a PDF.
  const lower = file.name.toLowerCase();
  const named = exported
    ? !lower.endsWith(suffix ?? "")
    : !suffixes.some((s) => lower.endsWith(s)) && suffix !== undefined;
  return new File([blob], named ? file.name + suffix : file.name, { type: blob.type || type });
}

/** Sign in to Google if needed, let the user pick files, and download them.
 *  `onFetching` hears how many were picked, before the downloads start.
 *  Files that can't be fetched are reported in `problems`, not thrown. */
export async function chooseFromDrive(
  config: DrivePickerConfig,
  suffixes: string[],
  onFetching?: (count: number) => void,
): Promise<{ files: File[]; problems: string[] }> {
  await prepareDrive();
  const accessToken = await signIn(config.client_id);
  const picked = await pick(config, accessToken);
  if (picked.length === 0) return { files: [], problems: [] };
  onFetching?.(picked.length);

  const maxBytes = config.max_file_mb * 1024 * 1024;
  const results = await Promise.allSettled(
    picked.map((file) => download(file, accessToken, maxBytes, suffixes)),
  );
  const files: File[] = [];
  const problems: string[] = [];
  results.forEach((result, i) => {
    if (result.status === "fulfilled") files.push(result.value);
    else
      problems.push(
        result.reason instanceof DriveError && result.reason.message
          ? result.reason.message
          : `Couldn't get ${picked[i].name} from Drive.`,
      );
  });
  return { files, problems };
}

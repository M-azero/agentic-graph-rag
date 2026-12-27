import { FilePlus2, MessageSquareText, Search } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { connectedApps, type ConsentRequest } from "../api";
import { Alert, Button, Skeleton } from "../components/ui";
import { AuthLayout } from "./AuthLayout";

/** The consent page an AI app (Claude, ChatGPT, Claude Code…) sends the user to
 *  when it asks to use their shelves. Nothing reaches the account until this
 *  page is answered, and what it shows is chosen for the one decision it asks
 *  for: which app, which account, what it may do, and where it will go next.
 *
 *  The return host is spelled out because it is the part of a request that a
 *  lookalike app name cannot fake: a link sent by someone else, rather than
 *  started from the app, is the attack this page exists to stop. */
export default function Connect() {
  const [params] = useSearchParams();
  const requestId = params.get("request") ?? "";
  const [info, setInfo] = useState<ConsentRequest | null>(null);
  const [error, setError] = useState("");
  const [allowWrite, setAllowWrite] = useState(false);
  const [busy, setBusy] = useState<"" | "approve" | "deny">("");
  const [sent, setSent] = useState(false);

  useEffect(() => {
    if (!requestId) {
      setError("This link is incomplete. Start connecting again from the app.");
      return;
    }
    connectedApps
      .consent(requestId)
      .then(setInfo)
      .catch((err) =>
        setError(err instanceof Error ? err.message : "This request could not be loaded."),
      );
  }, [requestId]);

  async function answer(kind: "approve" | "deny") {
    setBusy(kind);
    setError("");
    try {
      const reply =
        kind === "approve"
          ? await connectedApps.approve(requestId, allowWrite)
          : await connectedApps.deny(requestId);
      setSent(kind === "approve");
      // Back to the app. A desktop app's own scheme (cursor://…) leaves this
      // page in place, which is why `sent` has something to say.
      window.location.assign(reply.redirect_to);
    } catch (err) {
      setError(err instanceof Error ? err.message : "That didn't work. Try again.");
      setBusy("");
    }
  }

  if (sent && info) {
    return (
      <AuthLayout title={`${info.client_name} is connected`}>
        <Alert tone="positive">Return to {info.client_name} to carry on. You can close this tab.</Alert>
        <p className="text-sm text-muted">
          Disconnect it any time from your <Link
            to="/account"
            className="font-medium text-strong underline decoration-line/30 underline-offset-[3px] hover:decoration-star"
          >
            account page
          </Link>.
        </p>
      </AuthLayout>
    );
  }

  if (!info) {
    return (
      <AuthLayout title="Connect an app">
        {error ? (
          <>
            <Alert>{error}</Alert>
            <Link to="/chat" className="text-sm text-muted hover:text-strong">
              Go to your chats
            </Link>
          </>
        ) : (
          <div className="space-y-3" aria-busy="true">
            <Skeleton className="h-5 w-3/4" />
            <Skeleton className="h-16 w-full" />
            <Skeleton className="h-9 w-full" />
          </div>
        )}
      </AuthLayout>
    );
  }

  return (
    <AuthLayout
      title={`Connect ${info.client_name}?`}
      subtitle={info.account ? `It will use your documents as ${info.account}.` : undefined}
      footer={<>You can disconnect it any time from your account page.</>}
    >
      <ul className="space-y-2.5 text-sm">
        <Can icon={<Search className="h-4 w-4" />}>Search your shelves and read passages</Can>
        <Can icon={<MessageSquareText className="h-4 w-4" />}>
          Ask questions answered from your documents. These count toward your usage.
        </Can>
      </ul>

      {info.wants_write && (
        <label className="flex cursor-pointer items-start gap-2.5 rounded-md border border-line/15 bg-plate-2 px-3 py-2.5 text-sm">
          <input
            type="checkbox"
            className="mt-0.5 h-4 w-4 accent-[rgb(var(--star))]"
            checked={allowWrite}
            onChange={(e) => setAllowWrite(e.target.checked)}
          />
          <span>
            <span className="flex items-center gap-1.5 font-medium text-strong">
              <FilePlus2 className="h-4 w-4" /> Also let it add documents
            </span>
            <span className="mt-0.5 block text-muted">
              Notes and web pages it saves go onto your shelves and count toward your file limit.
            </span>
          </span>
        </label>
      )}

      <ReturnNote info={info} />

      {error && <Alert>{error}</Alert>}

      <div className="flex gap-2 pt-1">
        <Button
          variant="primary"
          className="flex-1"
          loading={busy === "approve"}
          disabled={busy !== ""}
          onClick={() => void answer("approve")}
        >
          Allow
        </Button>
        <Button
          className="flex-1"
          loading={busy === "deny"}
          disabled={busy !== ""}
          onClick={() => void answer("deny")}
        >
          Cancel
        </Button>
      </div>
    </AuthLayout>
  );
}

/** Where the result goes, said plainly. A program on this computer gets the
 *  stronger warning: approving one you did not just start hands it your
 *  documents. */
function ReturnNote({ info }: { info: ConsentRequest }) {
  const target = <span className="font-medium text-strong">{info.redirect_host}</span>;
  if (info.redirect_kind === "local") {
    return (
      <Alert tone="caution">
        This sends access to a program on this computer ({target}). Only allow it if you just
        started connecting from an app on this device, such as Claude Code.
      </Alert>
    );
  }
  return (
    <p className="rounded-md bg-line/[0.06] px-3 py-2.5 text-sm text-muted">
      {info.redirect_kind === "app" ? (
        <>Afterwards it opens the app that handles {target} links.</>
      ) : (
        <>Afterwards you go back to {target}.</>
      )}{" "}
      Only allow this if you started connecting from that app yourself.
    </p>
  );
}

function Can({ icon, children }: { icon: ReactNode; children: ReactNode }) {
  return (
    <li className="flex items-start gap-2.5">
      <span className="mt-0.5 text-positive">{icon}</span>
      <span>{children}</span>
    </li>
  );
}

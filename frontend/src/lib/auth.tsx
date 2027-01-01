import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { Navigate, useLocation } from "react-router-dom";

import { ApiError, auth, type Me } from "../api";
import { answersOf, forgetAnswers } from "./answers";
import { forgetAll } from "./conversations";

/** What was typed at sign-up, or at a sign-in that turned out to be unverified,
 *  for the code step to send along with the code. In memory only: router state
 *  and browser storage are both written to disk. */
export interface PendingSignup {
  email: string;
  password: string;
}

interface AuthValue {
  me: Me | null;
  loading: boolean;
  refresh: () => Promise<void>;
  signIn: (email: string, password: string) => Promise<void>;
  signOut: () => Promise<void>;
  setMe: (me: Me) => void;
  pending: PendingSignup | null;
  setPending: (pending: PendingSignup | null) => void;
}

const AuthContext = createContext<AuthValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, putMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);
  const [pending, setPending] = useState<PendingSignup | null>(null);
  const signedIn = useRef<string | null>(null);

  // Conversations are held outside the page (lib/conversations.ts). When the
  // account changes, nothing of the last one may stay, and it goes before
  // anything is drawn for the next.
  const setMe = useCallback((next: Me | null) => {
    const id = next?.user_id ?? null;
    if (id !== signedIn.current) forgetAll();
    if (id) answersOf(id);
    signedIn.current = id;
    putMe(next);
  }, []);

  const refresh = useCallback(async () => {
    try {
      setMe(await auth.me());
    } catch (err) {
      // A 401 is the normal signed-out answer, not a failure worth surfacing.
      if (!(err instanceof ApiError && err.status === 401)) {
        console.warn("session check failed", err);
      }
      setMe(null);
    } finally {
      setLoading(false);
    }
  }, [setMe]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const signIn = async (email: string, password: string) => {
    setMe(await auth.login(email, password));
    setPending(null);
  };

  const signOut = async () => {
    try {
      await auth.logout();
    } finally {
      forgetAnswers();
      setMe(null);
    }
  };

  return (
    <AuthContext.Provider
      value={{ me, loading, refresh, signIn, signOut, setMe, pending, setPending }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth must be used inside AuthProvider");
  return value;
}

function Loading() {
  return (
    <div className="flex h-full items-center justify-center">
      <div className="h-5 w-5 animate-spin rounded-full border-[1.5px] border-line/20 border-t-strong" />
    </div>
  );
}

export function RequireAuth({ children }: { children: ReactNode }) {
  const { me, loading } = useAuth();
  const location = useLocation();

  if (loading) return <Loading />;
  // Remember where they were headed so sign-in can return them there — the
  // query included: the consent page's `?request=` is the whole point of it.
  if (!me) {
    return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />;
  }
  return <>{children}</>;
}

/**
 * Where to send someone after signing in.
 *
 * `?next=` takes precedence over the remembered location because it is how the
 * admin console hands off: it lives at /admin in a *different* bundle, so a
 * 401 there leaves this app entirely and comes back with `?next=/admin/`.
 *
 * Only same-origin paths are honoured. Without that check, `?next=https://…`
 * turns the login page into an open redirect — a phisher links to the real
 * sign-in form and collects the user on the way out.
 */
export function safeNext(search: string): string | null {
  const next = new URLSearchParams(search).get("next");
  if (!next) return null;
  // Backslashes refused outright: browsers read `/\evil.com` as `//evil.com`,
  // which is another host, and a prefix check alone lets it through.
  if (!next.startsWith("/") || next.startsWith("//") || next.includes("\\")) return null;
  // Then resolved the way the browser will, which also catches what URL
  // parsing strips (a tab or newline inside `//`).
  try {
    if (new URL(next, window.location.origin).origin !== window.location.origin) return null;
  } catch {
    return null;
  }
  return next;
}

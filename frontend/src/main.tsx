import React, { lazy, Suspense } from "react";
import ReactDOM from "react-dom/client";
import { createBrowserRouter, Navigate, RouterProvider } from "react-router-dom";

import { AppShell } from "./components/AppShell";
import { Spinner } from "./components/ui";
import "./index.css";
import { AuthProvider, RequireAuth } from "./lib/auth";
import { ThemeProvider } from "./lib/theme";
import ForgotPassword from "./routes/ForgotPassword";
import Landing from "./routes/Landing";
import Login from "./routes/Login";
import ResetPassword from "./routes/ResetPassword";
import Signup from "./routes/Signup";
import Verify from "./routes/Verify";

// Chat carries react-markdown and highlight.js — around two thirds of the
// bundle, and none of it is needed to render a sign-in form. Split so the
// first page an unauthenticated visitor sees is not the heaviest one.
const Chat = lazy(() => import("./routes/Chat"));
const Account = lazy(() => import("./routes/Account"));
// Split for the same reason Chat is: the inspector carries the diagram and
// nothing about signing in needs it.
const Pipeline = lazy(() => import("./routes/Pipeline"));
// The consent page AI apps send people to. Signed-in, but outside the app
// shell: it asks one question and should look like it.
const Connect = lazy(() => import("./routes/Connect"));
// Public, read before signing up (and by Google, checking the app's policy).
const Privacy = lazy(() => import("./routes/Legal").then((m) => ({ default: m.Privacy })));
const Terms = lazy(() => import("./routes/Legal").then((m) => ({ default: m.Terms })));

function Loading() {
  return (
    <div className="flex h-full items-center justify-center" role="status" aria-label="Loading">
      <Spinner className="h-5 w-5 text-muted" />
    </div>
  );
}

/** Wraps a page in the signed-in shell. */
const app = (element: React.ReactNode) => (
  <RequireAuth>
    <AppShell>
      <Suspense fallback={<Loading />}>{element}</Suspense>
    </AppShell>
  </RequireAuth>
);

// /admin is deliberately absent. The console is a separate app served from
// /admin by the proxy, so navigating there is a full page load, not a route —
// which is what keeps its bundle, its dependencies and its route names out of
// this one entirely.
const router = createBrowserRouter([
  { path: "/login", element: <Login /> },
  { path: "/signup", element: <Signup /> },
  { path: "/verify", element: <Verify /> },
  { path: "/forgot-password", element: <ForgotPassword /> },
  { path: "/reset-password", element: <ResetPassword /> },

  // The page before sign-in: what this is, how to reach us, where the code
  // lives. Public — a signed-in visitor sees "Open the app" instead.
  { path: "/", element: <Landing /> },
  {
    path: "/privacy",
    element: (
      <Suspense fallback={<Loading />}>
        <Privacy />
      </Suspense>
    ),
  },
  {
    path: "/terms",
    element: (
      <Suspense fallback={<Loading />}>
        <Terms />
      </Suspense>
    ),
  },
  { path: "/chat", element: app(<Chat />) },
  // The same component for both: the thread id is a route param, so opening a
  // conversation is a navigation rather than a state change — which makes the
  // back button and a shared link both work.
  { path: "/chat/:threadId", element: app(<Chat />) },
  { path: "/account", element: app(<Account />) },
  { path: "/pipeline", element: app(<Pipeline />) },
  {
    path: "/connect",
    element: (
      <RequireAuth>
        <Suspense fallback={<Loading />}>
          <Connect />
        </Suspense>
      </RequireAuth>
    ),
  },

  { path: "*", element: <Navigate to="/chat" replace /> },
]);

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ThemeProvider>
      <AuthProvider>
        <RouterProvider router={router} />
      </AuthProvider>
    </ThemeProvider>
  </React.StrictMode>,
);

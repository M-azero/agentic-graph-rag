import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";

import { auth } from "../api";
import { Alert, Button, Field, Input } from "../components/ui";
import { useAuth } from "../lib/auth";
import { AuthLayout } from "./AuthLayout";

const RESEND_SECONDS = 45;

export default function Verify() {
  const navigate = useNavigate();
  const location = useLocation();
  const { setMe, pending, setPending } = useAuth();
  const passedEmail = (location.state as { email?: string } | null)?.email ?? "";
  // Still in memory right after sign-up. A reload forgets it, and the form asks
  // for it again.
  const [remembered] = useState(pending?.email === passedEmail ? pending.password : "");

  const [email, setEmail] = useState(passedEmail);
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [cooldown, setCooldown] = useState(RESEND_SECONDS);
  const codeRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    codeRef.current?.focus();
  }, []);

  // A countdown rather than an always-live button: resending invalidates the
  // previous code, so an impatient double-click would otherwise void the code
  // the user is about to type.
  useEffect(() => {
    if (cooldown <= 0) return;
    const timer = setTimeout(() => setCooldown((s) => s - 1), 1000);
    return () => clearTimeout(timer);
  }, [cooldown]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      setMe(await auth.verify(email, code, remembered || password));
      setPending(null);
      navigate("/chat", { replace: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : "That code is not valid.");
      setCode("");
      codeRef.current?.focus();
    } finally {
      setBusy(false);
    }
  }

  async function resend() {
    setError("");
    setNotice("");
    try {
      await auth.resend(email);
      // Never "it's on its way": mail to an address that does not exist
      // bounces, and the provider then drops everything sent to it. The server
      // cannot say so here without revealing who has an account.
      setNotice(
        `New code requested for ${email}. The previous one no longer works. Nothing after ` +
          "a few minutes? Check the address for a typo, look in spam, or sign in if you " +
          "already have an account.",
      );
      setCooldown(RESEND_SECONDS);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not send a new code.");
    }
  }

  return (
    <AuthLayout
      title="Check your email"
      subtitle={
        passedEmail ? (
          <>
            Enter the 6-digit code sent to{" "}
            <strong className="break-words font-medium text-strong">{passedEmail}</strong>.{" "}
            <Link
              to="/signup"
              state={{ email: passedEmail }}
              className="whitespace-nowrap underline decoration-line/30 underline-offset-[3px] hover:text-strong"
            >
              Wrong address?
            </Link>
          </>
        ) : (
          "Enter your email and the 6-digit code we sent."
        )
      }
      footer={
        <Link to="/login" className="font-medium text-strong underline decoration-line/30 underline-offset-[3px] hover:decoration-star">
          Back to sign in
        </Link>
      }
    >
      <form onSubmit={submit} className="space-y-4">
        {error && <Alert>{error}</Alert>}
        {notice && <Alert tone="positive">{notice}</Alert>}

        {!passedEmail && (
          <Field label="Email">
            <Input
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              autoComplete="email"
              required
            />
          </Field>
        )}

        <Field label="Verification code">
          <Input
            ref={codeRef}
            value={code}
            // Digits only, capped at six: the field can't hold anything the
            // server would reject.
            onChange={(e) => setCode(e.target.value.replace(/\D/g, "").slice(0, 6))}
            inputMode="numeric"
            autoComplete="one-time-code"
            placeholder="000000"
            className="text-center font-mono text-lg tracking-[0.4em]"
            required
          />
        </Field>

        {!remembered && (
          <Field label="Password" hint="At least 10 characters. You'll sign in with it.">
            <Input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete="new-password"
              minLength={10}
              required
            />
          </Field>
        )}

        <Button
          type="submit"
          variant="primary"
          loading={busy}
          disabled={code.length !== 6}
          className="w-full"
        >
          Verify
        </Button>

        <div className="text-center text-sm text-muted">
          {cooldown > 0 ? (
            <span>Didn't get it? You can resend in {cooldown}s.</span>
          ) : (
            <button
              type="button"
              onClick={resend}
              className="font-medium text-strong underline decoration-line/30 underline-offset-[3px] hover:decoration-star"
            >
              Send a new code
            </button>
          )}
        </div>
      </form>
    </AuthLayout>
  );
}

import type { ReactNode } from "react";
import { Link } from "react-router-dom";

import { NebulaField } from "../components/NebulaField";
import { Wordmark } from "../components/ui";

/** The frame around sign-in, sign-up and verification: one plate on the open
 *  nebula, no marketing panel. The sky is the welcome; the plate is the task. */
export function AuthLayout({
  title,
  subtitle,
  children,
  footer,
}: {
  title: string;
  subtitle?: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
}) {
  return (
    <div className="flex min-h-full items-center justify-center px-4 py-12">
      <NebulaField calm={0.35} gain={1.15} />
      <div className="w-full max-w-sm animate-develop">
        <Link to="/" className="mb-8 flex justify-center rounded-md" aria-label={`${__APP_NAME__}, home`}>
          <Wordmark />
        </Link>

        <div className="plate p-7 shadow-lift">
          <h1 className="display text-2xl">{title}</h1>
          {subtitle && <p className="mt-2 text-sm text-muted">{subtitle}</p>}

          <div className="mt-6 space-y-4">{children}</div>
        </div>

        {footer && <div className="mt-5 text-center text-sm text-muted">{footer}</div>}
      </div>
    </div>
  );
}

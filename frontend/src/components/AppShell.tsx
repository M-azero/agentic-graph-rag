import clsx from "clsx";
import { LogOut, Monitor, Moon, Sun, UserRound } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, NavLink, useNavigate } from "react-router-dom";

import { NebulaField } from "./NebulaField";
import { Wordmark } from "./ui";
import { useAuth } from "../lib/auth";
import { useTheme } from "../lib/theme";

const THEMES = [
  { value: "dark", icon: Moon, label: "Exposure (dark)" },
  { value: "light", icon: Sun, label: "Plate (light)" },
  { value: "system", icon: Monitor, label: "Match the system" },
] as const;

export function ThemeToggle() {
  const { theme, setTheme } = useTheme();
  return (
    <div className="flex rounded-full bg-line/[0.07] p-0.5" role="radiogroup" aria-label="Colour theme">
      {THEMES.map(({ value, icon: Icon, label }) => (
        <button
          key={value}
          type="button"
          role="radio"
          aria-checked={theme === value}
          aria-label={label}
          title={label}
          onClick={() => setTheme(value)}
          className={clsx(
            "rounded-full p-1.5 transition-colors duration-150",
            theme === value ? "bg-plate text-strong shadow-panel" : "text-muted hover:text-strong",
          )}
        >
          <Icon className="h-3.5 w-3.5" />
        </button>
      ))}
    </div>
  );
}

function NavItem({ to, children }: { to: string; children: ReactNode }) {
  return (
    <NavLink
      to={to}
      className={({ isActive }) =>
        clsx(
          "rounded-full px-3 py-1.5 text-sm font-medium transition-colors duration-150",
          isActive ? "bg-line/[0.09] text-strong" : "text-muted hover:text-strong",
        )
      }
    >
      {children}
    </NavLink>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const { me, signOut } = useAuth();
  const navigate = useNavigate();
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!menuOpen) return;
    const onDown = (e: PointerEvent) => {
      if (!menuRef.current?.contains(e.target as Node)) setMenuOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setMenuOpen(false);
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [menuOpen]);

  async function handleSignOut() {
    await signOut();
    navigate("/login", { replace: true });
  }

  return (
    <div className="flex h-full flex-col gap-2 p-2 sm:p-3">
      <NebulaField calm={0.7} />

      <header className="relative z-30 flex h-12 shrink-0 items-center gap-2 px-1 sm:gap-4 sm:px-2">
        <Link to="/chat" aria-label={`${__APP_NAME__}, home`} className="rounded-md">
          <Wordmark className="[&>span:last-child]:hidden sm:[&>span:last-child]:inline" />
        </Link>

        {/* No link to the admin console here: it is a separate app at /admin,
            and advertising it in the end-user chrome serves nobody. */}
        <nav aria-label="Main" className="flex items-center gap-0.5">
          <NavItem to="/chat">Chat</NavItem>
          <NavItem to="/pipeline">Pipeline</NavItem>
          <NavItem to="/account">Account</NavItem>
        </nav>

        <div className="ml-auto flex items-center gap-2">
          <div className="hidden sm:block">
            <ThemeToggle />
          </div>
          <div ref={menuRef} className="relative">
            <button
              type="button"
              onClick={() => setMenuOpen((v) => !v)}
              className="flex h-8 items-center gap-2 rounded-full px-2 text-sm text-muted transition-colors hover:bg-line/[0.07] hover:text-strong"
              aria-haspopup="menu"
              aria-expanded={menuOpen}
              aria-label="Your account"
            >
              <UserRound className="h-4 w-4" />
              <span className="hidden max-w-[18ch] truncate lg:block">{me?.email}</span>
            </button>

            {menuOpen && (
              <div
                role="menu"
                className="absolute right-0 top-full z-50 mt-1.5 w-60 origin-top-right rounded-lg border border-line/15 bg-plate p-1 shadow-lift animate-slide-in-up"
              >
                <p className="truncate px-2.5 pb-2 pt-1.5 text-xs text-muted">{me?.email}</p>
                <div className="px-2.5 pb-2 sm:hidden">
                  <ThemeToggle />
                </div>
                <Link
                  role="menuitem"
                  to="/account"
                  onClick={() => setMenuOpen(false)}
                  className="flex items-center gap-2 rounded-md px-2.5 py-2 text-sm text-body hover:bg-line/[0.06] hover:text-strong"
                >
                  <UserRound className="h-4 w-4" />
                  Usage and settings
                </Link>
                <button
                  type="button"
                  role="menuitem"
                  onClick={handleSignOut}
                  className="flex w-full items-center gap-2 rounded-md px-2.5 py-2 text-left text-sm text-body hover:bg-line/[0.06] hover:text-strong"
                >
                  <LogOut className="h-4 w-4" />
                  Sign out
                </button>
              </div>
            )}
          </div>
        </div>
      </header>

      <main className="relative min-h-0 flex-1">{children}</main>
    </div>
  );
}

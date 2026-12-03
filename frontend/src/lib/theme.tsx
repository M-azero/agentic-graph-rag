import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

type Theme = "light" | "dark" | "system";

interface ThemeValue {
  theme: Theme;
  resolved: "light" | "dark";
  setTheme: (t: Theme) => void;
}

const KEY = "graphrag_theme";
const ThemeContext = createContext<ThemeValue | null>(null);

const prefersDark = () =>
  window.matchMedia?.("(prefers-color-scheme: dark)").matches ?? false;

function resolve(theme: Theme): "light" | "dark" {
  return theme === "system" ? (prefersDark() ? "dark" : "light") : theme;
}

/** Applied synchronously, before React re-renders: children's effects run
 *  before this provider's, and the nebula reads the theme's colours from CSS
 *  variables in its own effect — so the class must already be on <html>. */
function apply(resolved: "light" | "dark") {
  document.documentElement.classList.toggle("dark", resolved === "dark");
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [theme, setThemeState] = useState<Theme>(
    () => (localStorage.getItem(KEY) as Theme) || "system",
  );
  const [resolved, setResolved] = useState<"light" | "dark">(() => {
    const r = resolve(theme);
    apply(r);
    return r;
  });

  useEffect(() => {
    // Only follow the OS while the user hasn't chosen for themselves.
    if (theme !== "system") return;
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const follow = () => {
      const next = resolve("system");
      apply(next);
      setResolved(next);
    };
    media.addEventListener("change", follow);
    return () => media.removeEventListener("change", follow);
  }, [theme]);

  const setTheme = (next: Theme) => {
    localStorage.setItem(KEY, next);
    const r = resolve(next);
    apply(r);
    setThemeState(next);
    setResolved(r);
  };

  return (
    <ThemeContext.Provider value={{ theme, resolved, setTheme }}>
      {children}
    </ThemeContext.Provider>
  );
}

export function useTheme(): ThemeValue {
  const value = useContext(ThemeContext);
  if (!value) throw new Error("useTheme must be used inside ThemeProvider");
  return value;
}

"use client";

import { useEffect } from "react";

import { isTheme, systemThemeQuery, themeStorageKey, type Theme } from "@/lib/theme";

export function currentTheme(): Theme {
  const theme = document.documentElement.dataset.theme;
  return isTheme(theme) ? theme : "system";
}

function applyTheme(theme: Theme, systemDark: boolean) {
  const root = document.documentElement;
  const resolvedTheme = theme === "system" ? (systemDark ? "dark" : "light") : theme;
  root.dataset.theme = theme;
  root.classList.toggle("dark", resolvedTheme === "dark");
  root.style.colorScheme = resolvedTheme;
}

export function ThemeSync() {
  useEffect(() => {
    const media = window.matchMedia(systemThemeQuery);
    const sync = () => applyTheme(currentTheme(), media.matches);
    sync();
    media.addEventListener("change", sync);
    return () => media.removeEventListener("change", sync);
  }, []);
  return null;
}

export function rememberTheme(theme: Theme) {
  applyTheme(theme, window.matchMedia(systemThemeQuery).matches);
  try {
    localStorage.setItem(themeStorageKey, theme);
  } catch {
    // The theme still applies when storage is unavailable.
  }
}

export function ThemePreference({ theme, saving, error, onChange }: {
  theme: Theme;
  saving: boolean;
  error: string;
  onChange: (theme: Theme) => void;
}) {
  return (
    <>
      <label className="flex items-center justify-between gap-3 text-sm font-medium">
        Theme
        <select className="rounded-md border bg-background px-2 py-1 text-sm text-foreground any-pointer-coarse:text-base"
          value={theme} disabled={saving} onChange={(event) => {
            const value = event.target.value;
            if (isTheme(value)) onChange(value);
          }}>
          <option value="light">Light</option>
          <option value="dark">Dark</option>
          <option value="system">System</option>
        </select>
      </label>
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
    </>
  );
}

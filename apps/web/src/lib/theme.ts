export type Theme = "light" | "dark" | "system";

export function isTheme(value: unknown): value is Theme {
  return value === "light" || value === "dark" || value === "system";
}

export const themeStorageKey = "ai-client-theme";
export const systemThemeQuery = "(prefers-color-scheme: dark)";

// Runs in the document head before the first paint.
export const themeBootstrap = `(() => {
  let theme;
  try { theme = localStorage.getItem(${JSON.stringify(themeStorageKey)}); } catch {}
  if (theme !== "light" && theme !== "dark") theme = "system";
  const root = document.documentElement;
  const dark = theme === "dark" || (theme === "system" && matchMedia(${JSON.stringify(systemThemeQuery)}).matches);
  root.dataset.theme = theme;
  root.classList.toggle("dark", dark);
  root.style.colorScheme = dark ? "dark" : "light";
})();`;

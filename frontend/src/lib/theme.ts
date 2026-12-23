export type Theme = "light" | "dark" | "system";

const KEY = "hedgedoc.theme"; // also read by public/theme.js, before the first paint
const system = matchMedia("(prefers-color-scheme: dark)");

export const savedTheme = () => (localStorage.getItem(KEY) ?? "system") as Theme;

function show() {
  const root = document.documentElement;
  const theme = savedTheme();
  root.classList.add("switching-theme"); // everything changes at once instead of fading piece by piece
  root.classList.toggle("dark", theme === "system" ? system.matches : theme === "dark");
  setTimeout(() => root.classList.remove("switching-theme"), 50);
}

export function setTheme(theme: Theme) {
  if (theme === "system") localStorage.removeItem(KEY);
  else localStorage.setItem(KEY, theme);
  show();
}

system.addEventListener("change", show);

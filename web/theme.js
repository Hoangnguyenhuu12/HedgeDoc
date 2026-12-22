// Before the first paint, so that the page does not flash in the wrong theme.
// A file of its own, because the page's security policy allows no scripts inside the HTML.
const saved = localStorage.getItem("hedgedoc.theme");
const dark = saved ? saved === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
document.documentElement.classList.toggle("dark", dark);

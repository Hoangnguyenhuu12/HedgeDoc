import type { Usage } from "./api";

/** How much of the day's questions are used, from 0 to 1; null when there is no limit. */
export const partUsed = ({ used, limits }: Usage) =>
  limits.questions === null ? null : Math.min(used.questions / limits.questions, 1);

/** When the daily counts start again, by the reader's clock. */
export const resetTime = ({ resets }: Usage) =>
  new Date(resets * 1000).toLocaleTimeString("vi", { hour: "2-digit", minute: "2-digit" });

export function timeLeft({ resets }: Usage) {
  const minutes = Math.max(1, Math.ceil((resets * 1000 - Date.now()) / 60_000));
  return minutes < 60 ? `${minutes} phút` : `${Math.round(minutes / 60)} giờ`;
}

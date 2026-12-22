import type { ComponentProps } from "react";

/** The same drawing as public/favicon.svg, in the colour of the text around it. */
export const LogoMark = (props: ComponentProps<"svg">) => (
  <svg viewBox="0 0 32 32" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" aria-hidden {...props}>
    <path d="M3 27.5H29.5M3 27.5L28.7 21.1M3 27.5L26.4 15.1M3 27.5L22.7 9.8M3 27.5L17.8 5.5" />
  </svg>
);

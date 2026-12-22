import type { ComponentProps } from "react";

/** The same drawing as public/favicon.svg, in the colour of the text around it. */
export const LogoMark = (props: ComponentProps<"svg">) => (
  <svg viewBox="0 0 32 32" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" aria-hidden {...props}>
    <path d="M3 28L28.4 18.8M3 28L25.6 13.3M3 28L21.8 8.6M3 28L16.9 4.9" />
    {/* On whole pixels, so that the baseline stays level and sharp */}
    <path d="M2 29H31" strokeLinecap="butt" shapeRendering="crispEdges" />
  </svg>
);

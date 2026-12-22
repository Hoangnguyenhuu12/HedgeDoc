import { CornerDownLeft } from "lucide-react";
import type { ReactNode } from "react";
import { Markdown } from "@/components/markdown";
import { cn } from "@/lib/utils";

type Citation = { id: string; index: number; title: string; detail: string };

type StreamingTextProps = {
  /** Markdown. A link to "#cite-2" becomes the small number of citation 2. */
  text: string;
  /** Shows a caret at the end and holds back everything below the text. */
  streaming?: boolean;
  citations?: Citation[];
  activeCitation?: string;
  onCitation?: (citation: Citation) => void;
  followUps?: string[];
  onFollowUp?: (prompt: string) => void;
  /** Buttons between the citations and the follow-ups. */
  actions?: ReactNode;
  className?: string;
};

const LABEL = "mb-1.5 text-[0.6875rem] font-medium tracking-[0.07em] text-muted-foreground uppercase";
const FOCUS = "outline-none focus-visible:ring-2 focus-visible:ring-ring";
const ENTER = "motion-safe:animate-in-up";
const CHIP = "grid shrink-0 place-items-center rounded bg-foreground/[0.08] font-mono font-semibold transition-colors";
const CHIP_ACTIVE = "bg-primary text-primary-foreground";

export function StreamingText({
  text, streaming = false, citations = [], activeCitation, onCitation, followUps = [], onFollowUp, actions, className,
}: StreamingTextProps) {
  const cite = (index: number) => {
    const citation = citations.find((c) => c.index === index);
    if (!citation) return null;
    return (
      <sup className="ml-1 inline-block align-super leading-none">
        <button
          type="button"
          title={`${citation.title}\n${citation.detail}`}
          aria-label={`Nguồn ${index}: ${citation.title}`}
          onClick={() => onCitation?.(citation)}
          className={cn(
            CHIP, FOCUS,
            // The invisible border makes the small number easier to hit
            "relative h-4 min-w-4 px-1 text-[0.625rem] after:absolute after:-inset-1.5 hover:bg-foreground/[0.16]",
            citation.id === activeCitation && [CHIP_ACTIVE, "hover:bg-primary"],
          )}
        >
          {index}
        </button>
      </sup>
    );
  };

  return (
    <div className={cn("w-full", className)}>
      <Markdown className={streaming ? "with-caret" : undefined} cite={cite}>{text}</Markdown>

      {!streaming && citations.length > 0 && (
        <section className={cn("@container mt-5", ENTER)}>
          <h3 className={LABEL}>Nguồn</h3>
          <ul className="-mx-2">
            {citations.map((citation) => {
              const active = citation.id === activeCitation;
              return (
                <li key={citation.id}>
                  <button
                    type="button"
                    aria-pressed={active}
                    onClick={() => onCitation?.(citation)}
                    className={cn(
                      "flex min-h-9 w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-left text-sm transition-colors hover:bg-muted pointer-coarse:min-h-11",
                      FOCUS, active && "bg-muted",
                    )}
                  >
                    <span className={cn(CHIP, "size-[1.125rem] text-[0.625rem]", active && CHIP_ACTIVE)}>{citation.index}</span>
                    <span className="flex min-w-0 flex-col @lg:flex-row @lg:items-baseline @lg:gap-2.5">
                      <span className="truncate font-medium">{citation.title}</span>
                      <span className="truncate text-xs text-muted-foreground @lg:max-w-[45%] @lg:shrink-0">{citation.detail}</span>
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        </section>
      )}

      {!streaming && actions}

      {!streaming && followUps.length > 0 && (
        <section className="mt-4">
          <h3 className={LABEL}>Hỏi tiếp</h3>
          <ul>
            {followUps.map((prompt, index) => (
              <li key={prompt} className={cn("border-b last:border-b-0", ENTER)} style={{ animationDelay: `${Math.min(index, 4) * 50}ms` }}>
                <button
                  type="button"
                  onClick={() => onFollowUp?.(prompt)}
                  className={cn(
                    "group flex w-full items-center gap-2.5 rounded-sm py-2.5 text-left text-sm text-muted-foreground transition-[color,transform] duration-150 hover:text-foreground active:scale-[0.99]",
                    FOCUS,
                  )}
                >
                  <CornerDownLeft
                    aria-hidden
                    className="size-3.5 shrink-0 transition-transform duration-150 ease-[cubic-bezier(0.23,1,0.32,1)] group-hover:translate-x-0.5"
                  />
                  {prompt}
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

import type { ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import remarkBreaks from "remark-breaks";
import remarkGfm from "remark-gfm";
import { cn } from "@/lib/utils";

const PLUGINS = [remarkGfm, remarkBreaks];
// A picture in an answer would load from another website
const NOT_ALLOWED = ["img"];

type Props = { children: string; className?: string; /** What to show for a link to "#cite-<number>". */ cite?: (index: number) => ReactNode };

/** Shared by the answers and by text taken from a document. */
export function Markdown({ children, className, cite }: Props) {
  return (
    <div className={cn("prose-doc", className)}>
      <ReactMarkdown
        remarkPlugins={PLUGINS}
        disallowedElements={NOT_ALLOWED}
        components={{
          // In an answer a link shows where it really goes: a document may have put it there to mislead
          a: ({ node: _, href, ...props }) => {
            const index = cite && href?.match(/^#cite-(\d+)$/)?.[1];
            return index ? cite(Number(index)) : <a target="_blank" rel="noreferrer" {...props} href={href}>{cite ? href : props.children}</a>;
          },
        }}
      >
        {/* Word and PDF text often uses a real bullet character */}
        {children.replace(/^(\s*)[•▪●]\s*/gm, "$1- ")}
      </ReactMarkdown>
    </div>
  );
}

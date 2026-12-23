import { MessagePrimitive, useAuiState } from "@assistant-ui/react";
import { CheckIcon, CopyIcon, RotateCwIcon } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { Markdown } from "@/components/markdown";
import { Tip } from "@/components/tip";
import { Button } from "@/components/ui/button";
import { StreamingText } from "@/components/ui/streaming-text";
import { PulseDots } from "@/components/ui/xevrion-loader-set";
import { docKey, type Doc, type Source } from "@/lib/api";
import { withCitations } from "@/lib/cite";
import { askAgain, askFollowUp, currentDoc, useStore, type Message } from "@/lib/store";

const NO_SOURCES: Source[] = [];
const citationId = (source: Source) => `${docKey(source)} ${source.location}`;
const useMessage = () => useAuiState((s) => s.message.metadata.custom.message as Message);

export function UserMessage() {
  const { scopeTitle, summary } = useMessage();
  return (
    <MessagePrimitive.Root className="flex animate-in-up flex-col items-end gap-1.5 pt-8">
      {summary && (
        <details className="mb-6 w-full border-t pt-3 text-sm text-muted-foreground">
          <summary className="mx-auto w-fit rounded outline-none focus-visible:ring-2 focus-visible:ring-ring">Phần trước đã được thu gọn</summary>
          <div className="mt-3 rounded-xl bg-muted px-4 py-3"><Markdown>{summary}</Markdown></div>
        </details>
      )}
      <div className="max-w-[85%] rounded-3xl bg-muted px-5 py-2.5 leading-7 break-words whitespace-pre-wrap">
        <MessagePrimitive.Parts />
      </div>
      {scopeTitle && <p className="px-2 text-xs text-muted-foreground">Tìm trong {scopeTitle}</p>}
    </MessagePrimitive.Root>
  );
}

/** The dots play their finish once the first words are there; the text follows. */
function useIntro(waiting: boolean) {
  const [intro, setIntro] = useState(waiting);
  useEffect(() => {
    if (waiting || !intro) return;
    const timer = setTimeout(() => setIntro(false), 280);
    return () => clearTimeout(timer);
  }, [waiting, intro]);
  return intro;
}

export function AssistantMessage() {
  const message = useMessage();
  const isLast = useAuiState((s) => s.message.isLast);
  const waiting = message.state === "active" && !message.content;
  const intro = useIntro(waiting);
  const panel = useStore((s) => s.panel);
  const sources = message.sources ?? NO_SOURCES;
  const text = useMemo(() => withCitations(message.content, sources), [message.content, sources]);
  const citations = sources.map((s, i) => ({ id: citationId(s), index: i + 1, title: s.location, detail: s.title }));
  const finished = message.state !== "active" && !intro;

  return (
    <MessagePrimitive.Root className="animate-in-up pt-6" aria-label="Câu trả lời">
      {intro ? (
        <div className="flex h-7 items-center gap-3 text-[0.9375rem] text-muted-foreground">
          <PulseDots done={!waiting} label="Đang trả lời" doneLabel="Bắt đầu có câu trả lời" />
          <span aria-hidden>{message.compacting ? "Đang thu gọn phần trò chuyện trước" : message.writing ? "Đang viết câu trả lời" : "Đang tìm trong tài liệu"}</span>
        </div>
      ) : (
        message.content && (
          <StreamingText
            text={text}
            streaming={message.state === "active"}
            citations={citations}
            activeCitation={panel?.source && citationId(panel.source)}
            onCitation={({ id }) => {
              const source = sources.find((s) => citationId(s) === id)!;
              useStore.setState({ panel: panel?.source === source ? null : { doc: currentDoc(source) as Doc, source } });
            }}
            followUps={isLast ? message.followups : undefined}
            onFollowUp={askFollowUp}
            actions={message.state === "done" && <Actions content={message.content} canRetry={isLast} />}
          />
        )
      )}
      {finished && message.state === "stopped" && <Notice text="Bạn đã dừng câu trả lời này." retry={isLast} />}
      {finished && message.state === "failed" && <Notice text={message.error!} retry={isLast} failed />}
    </MessagePrimitive.Root>
  );
}

function Notice({ text, retry, failed }: { text: string; retry: boolean; failed?: boolean }) {
  return (
    <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-sm" role={failed ? "alert" : undefined}>
      <p className={failed ? "text-destructive" : "text-muted-foreground"}>{text}</p>
      {retry && (
        <Button variant="outline" size="sm" className="rounded-full" onClick={askAgain}>
          <RotateCwIcon /> Hỏi lại
        </Button>
      )}
    </div>
  );
}

function Actions({ content, canRetry }: { content: string; canRetry: boolean }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(content.replace(/\*\*/g, ""));
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      toast.error("Trình duyệt không cho sao chép", { description: "Bạn hãy bôi đen rồi nhấn Ctrl+C." });
    }
  };
  const copyLabel = copied ? "Đã sao chép" : "Sao chép";
  return (
    <div className="mt-2 -ml-2 flex text-muted-foreground">
      <Tip label={copyLabel}>
        <Button variant="ghost" size="icon" aria-label={copyLabel} onClick={copy}>
          {copied ? <CheckIcon /> : <CopyIcon />}
        </Button>
      </Tip>
      {canRetry && (
        <Tip label="Trả lời lại">
          <Button variant="ghost" size="icon" aria-label="Trả lời lại" onClick={askAgain}>
            <RotateCwIcon />
          </Button>
        </Tip>
      )}
    </div>
  );
}

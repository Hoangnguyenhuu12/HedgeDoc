import {
  AssistantRuntimeProvider, ThreadPrimitive, useExternalStoreRuntime, type ThreadMessageLike,
} from "@assistant-ui/react";
import { ArrowDownIcon, FilePlusIcon } from "lucide-react";
import { useState, type ReactNode } from "react";
import { toast } from "sonner";
import { DocIcon } from "@/components/doc-icon";
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/xevrion-loader-set";
import { ask, askAgain, checkStatus, currentConversation, loadDocuments, stop, useStore, type Message } from "@/lib/store";
import { Composer, DraftKeeper } from "./composer";
import { AssistantMessage, UserMessage } from "./messages";

const NO_MESSAGES: Message[] = [];

const STATUS = {
  active: { type: "running" },
  done: { type: "complete", reason: "stop" },
  stopped: { type: "incomplete", reason: "cancelled" },
  failed: { type: "incomplete", reason: "error" },
} as const;

const convertMessage = (message: Message): ThreadMessageLike => ({
  id: message.id,
  role: message.role,
  content: [{ type: "text", text: message.content }],
  status: message.role === "assistant" ? STATUS[message.state] : undefined,
  metadata: { custom: { message } },
});

/** Connects the chat library to our own store and server. */
export function ChatRuntime({ children }: { children: ReactNode }) {
  const messages = useStore((s) => currentConversation(s)?.messages) ?? NO_MESSAGES;
  const runtime = useExternalStoreRuntime({
    messages,
    convertMessage,
    isRunning: messages.at(-1)?.state === "active",
    onNew: async ({ content }) => {
      const [part] = content;
      if (part?.type === "text") void ask(part.text);
    },
    onReload: async () => askAgain(),
    onCancel: async () => stop(),
  });
  return <AssistantRuntimeProvider runtime={runtime}><DraftKeeper />{children}</AssistantRuntimeProvider>;
}

export function Thread({ onAddFiles }: { onAddFiles: () => void }) {
  const opening = useStore((s) => { const c = currentConversation(s); return !!c && !c.messages; });
  const empty = useStore((s) => !currentConversation(s)?.messages?.length);
  const currentId = useStore((s) => s.currentId);
  const answered = useStore((s) => currentConversation(s)?.messages?.at(-1)?.state === "done");

  if (opening) return <div className="grid flex-1 place-items-center"><Spinner label="Đang mở cuộc trò chuyện" /></div>;
  if (empty)
    return (
      <div className="flex min-h-0 flex-1 flex-col overflow-y-auto px-4">
        <div className="m-auto flex w-full max-w-3xl flex-col gap-6 py-8">
          <Welcome onAddFiles={onAddFiles} composer={<><Problem /><Composer onAddFiles={onAddFiles} /></>} />
        </div>
      </div>
    );

  return (
    <ThreadPrimitive.Root className="flex min-h-0 flex-1 flex-col">
      <p className="sr-only" aria-live="polite">{answered && "Đã có câu trả lời."}</p>
      {/* A new key opens each conversation at its end */}
      <ThreadPrimitive.Viewport key={currentId} className="relative flex min-h-0 flex-1 flex-col overflow-y-auto px-4">
        <div className="mx-auto w-full max-w-3xl flex-1 pb-10">
          <ThreadPrimitive.Messages>
            {({ message }) => (message.role === "user" ? <UserMessage /> : <AssistantMessage />)}
          </ThreadPrimitive.Messages>
        </div>
        <div className="sticky bottom-0 z-10 mx-auto w-full max-w-3xl bg-background pb-2">
          <ThreadPrimitive.ScrollToBottom asChild>
            <Button
              variant="outline"
              size="icon"
              aria-label="Tới cuối cuộc trò chuyện"
              className="absolute -top-12 left-1/2 -translate-x-1/2 rounded-full bg-background disabled:invisible dark:bg-card"
            >
              <ArrowDownIcon />
            </Button>
          </ThreadPrimitive.ScrollToBottom>
          <Problem />
          <Composer onAddFiles={onAddFiles} />
          <p className="pt-2 text-center text-xs text-balance text-muted-foreground">
            Câu trả lời có thể sai. Với việc quan trọng, hãy bấm vào nguồn để xem trang gốc.
          </p>
        </div>
      </ThreadPrimitive.Viewport>
    </ThreadPrimitive.Root>
  );
}

function Welcome({ composer, onAddFiles }: { composer: ReactNode; onAddFiles: () => void }) {
  const documents = useStore((s) => s.documents);
  const local = useStore((s) => s.local);
  const newest = documents?.at(-1);
  if (documents && !documents.length)
    return (
      <>
        <div className="space-y-3 text-center">
          <h2 className="text-3xl font-semibold tracking-tight text-balance">Hỏi đáp trên tài liệu của bạn</h2>
          <p className="mx-auto max-w-xl leading-7 text-pretty text-muted-foreground">
            Thêm một tài liệu rồi đặt câu hỏi như đang nói chuyện. HedgeDoc trả lời và chỉ ra trang chứa thông tin đó.
            {local && " Tài liệu không rời khỏi máy này."}
          </p>
        </div>
        <button
          type="button"
          onClick={onAddFiles}
          className="flex flex-col items-center gap-3 rounded-3xl border border-dashed border-input px-6 py-12 outline-none transition-colors hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring"
        >
          <FilePlusIcon className="size-7" aria-hidden />
          <span className="font-medium">Chọn hoặc kéo thả tài liệu vào đây</span>
          <span className="text-sm text-muted-foreground">PDF, Word (.docx), Excel và ảnh chụp</span>
        </button>
      </>
    );
  return (
    <>
      <div className="space-y-2 text-center">
        <h2 className="text-3xl font-semibold tracking-tight text-balance">Bạn muốn tìm gì trong tài liệu?</h2>
        <p className="text-pretty text-muted-foreground">Mỗi câu trả lời đều kèm nguồn để bạn mở trang gốc và kiểm tra.</p>
      </div>
      {composer}
      {/* The height is kept free, so that nothing moves when the list of documents arrives */}
      <div className="-mt-2 min-h-10 px-2">
        {newest && (
          <button
            type="button"
            title={newest.name}
            onClick={() => void ask(`Tóm tắt ${newest.title}`, newest)}
            className="flex min-h-10 max-w-full animate-in-up items-center gap-1 rounded-full pr-3 text-left text-sm text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
          >
            {/* As wide as the button above it, so that the texts line up */}
            <span className="grid w-9 shrink-0 place-items-center"><DocIcon kind={newest.kind} className="size-4" /></span>
            <span className="truncate px-1">Tóm tắt {newest.title}</span>
          </button>
        )}
      </div>
    </>
  );
}

function Problem() {
  const problem = useStore((s) => s.problem);
  const [checking, setChecking] = useState(false);
  if (!problem) return null;
  const retry = async () => {
    setChecking(true);
    if (await checkStatus()) {
      toast.success("Đã kết nối lại");
      if (!useStore.getState().documents) void loadDocuments();
    }
    setChecking(false);
  };
  return (
    <div role="alert" className="mb-3 flex items-center justify-between gap-4 rounded-2xl border border-destructive/40 px-4 py-3 text-sm">
      <p>{problem}</p>
      <Button variant="outline" size="sm" className="rounded-full" onClick={retry} disabled={checking}>
        {checking && <Spinner label="Đang kết nối lại" className="[&_svg]:size-4" />}
        Thử lại
      </Button>
    </div>
  );
}

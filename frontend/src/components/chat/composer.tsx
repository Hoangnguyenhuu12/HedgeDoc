import { ComposerPrimitive, ThreadPrimitive, useAui, useAuiState } from "@assistant-ui/react";
import { ArrowUpIcon, ChevronDownIcon, FileSearchIcon, PlusIcon, SquareIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { DocIcon } from "@/components/doc-icon";
import { Tip } from "@/components/tip";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuLabel, DropdownMenuRadioGroup, DropdownMenuRadioItem, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { useStore } from "@/lib/store";
import { cn } from "@/lib/utils";

const DRAFT = "hedgedoc.draft";

/** Keeps the unsent question across a reload. Mounted once, as the composer itself moves when a chat starts. */
export function DraftKeeper() {
  const aui = useAui();
  const text = useAuiState((s) => s.composer.text);
  const [draft] = useState(() => localStorage.getItem(DRAFT));
  useEffect(() => {
    if (draft) aui.composer().setText(draft);
  }, [aui, draft]);
  useEffect(() => localStorage.setItem(DRAFT, text), [text]);
  return null;
}

function ScopePicker() {
  const documents = useStore((s) => s.documents);
  const scope = useStore((s) => s.scope);
  const chosen = documents?.find((d) => d.name === scope);
  if (!documents?.length) return null;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          variant="ghost"
          className={cn("h-9 min-w-0 shrink rounded-full px-3 font-normal text-muted-foreground", chosen && "bg-accent text-foreground")}
          aria-label={`Tìm trong: ${chosen?.title ?? "tất cả tài liệu"}`}
        >
          <FileSearchIcon />
          <span className="truncate">{chosen?.title ?? "Tất cả tài liệu"}</span>
          <ChevronDownIcon className="size-3.5" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="max-h-80 w-72 rounded-xl">
        <DropdownMenuLabel className="font-normal text-muted-foreground">Tìm câu trả lời trong</DropdownMenuLabel>
        <DropdownMenuRadioGroup value={scope ?? ""} onValueChange={(name) => useStore.setState({ scope: name || null })}>
          <DropdownMenuRadioItem value="">Tất cả tài liệu</DropdownMenuRadioItem>
          {documents.map((d) => (
            <DropdownMenuRadioItem key={d.name} value={d.name}>
              <DocIcon kind={d.kind} />
              <span className="truncate">{d.title}</span>
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export function Composer({ onAddFiles }: { onAddFiles: () => void }) {
  return (
    <ComposerPrimitive.Root className="flex w-full flex-col rounded-[1.75rem] border bg-card p-2.5 shadow-[0_2px_12px_rgb(0_0_0/0.05)] transition-colors focus-within:border-muted-foreground/60">
      <ComposerPrimitive.Input
        id="question"
        rows={1}
        maxRows={8}
        maxLength={4000}
        autoFocus={matchMedia("(min-width: 768px)").matches}
        placeholder="Hỏi về tài liệu của bạn"
        aria-label="Câu hỏi của bạn"
        className="w-full resize-none bg-transparent px-3 pt-2 pb-3 text-base leading-6 outline-none placeholder:text-muted-foreground"
      />
      <div className="flex items-center gap-1">
        <Tip label="Thêm tài liệu">
          <Button type="button" variant="ghost" size="icon" className="rounded-full" aria-label="Thêm tài liệu" onClick={onAddFiles}>
            <PlusIcon className="size-5" />
          </Button>
        </Tip>
        <ScopePicker />
        <div className="ml-auto">
          <ThreadPrimitive.If running={false}>
            <ComposerPrimitive.Send asChild>
              <Button size="icon" className="rounded-full" aria-label="Gửi câu hỏi">
                <ArrowUpIcon className="size-5" />
              </Button>
            </ComposerPrimitive.Send>
          </ThreadPrimitive.If>
          <ThreadPrimitive.If running>
            <ComposerPrimitive.Cancel asChild>
              <Button size="icon" className="rounded-full" aria-label="Dừng trả lời">
                <SquareIcon className="size-3.5 fill-current" />
              </Button>
            </ComposerPrimitive.Cancel>
          </ThreadPrimitive.If>
        </div>
      </div>
    </ComposerPrimitive.Root>
  );
}

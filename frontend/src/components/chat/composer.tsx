import { ComposerPrimitive, ThreadPrimitive, useAui, useAuiState } from "@assistant-ui/react";
import { ArrowUpIcon, ChevronDownIcon, FileSearchIcon, PlusIcon, SquareIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { DocIcon } from "@/components/doc-icon";
import { Tip } from "@/components/tip";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuLabel, DropdownMenuRadioGroup, DropdownMenuRadioItem, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { docKey } from "@/lib/api";
import { scopeDoc, storageKey, useStore } from "@/lib/store";
import { cn } from "@/lib/utils";


/** Keeps the unsent question across a reload. Mounted once, as the composer itself moves when a chat starts. */
export function DraftKeeper() {
  const aui = useAui();
  const text = useAuiState((s) => s.composer.text);
  const [draft] = useState(() => localStorage.getItem(storageKey("draft")));
  useEffect(() => {
    if (draft) aui.composer().setText(draft);
  }, [aui, draft]);
  useEffect(() => localStorage.setItem(storageKey("draft"), text), [text]);
  return null;
}

function ScopePicker() {
  const documents = useStore((s) => s.documents);
  const scope = useStore((s) => s.scope);
  const chosen = useStore(scopeDoc);
  if (!documents?.length) return null;
  return (
    // In a narrow window a chosen document gets a row of its own, above the question
    <div className={cn("shrink-0", chosen && "@max-lg:order-first @max-lg:w-full")}>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            variant="ghost"
            className={cn("h-9 shrink-0 rounded-full px-2.5 font-normal text-muted-foreground", chosen && "bg-accent text-foreground")}
            aria-label={`Tìm trong: ${chosen?.title ?? "tất cả tài liệu"}`}
          >
            <FileSearchIcon />
            {/* In a narrow window the icon says enough, unless one document is chosen */}
            <span className={cn("max-w-56 truncate @lg:max-w-48", !chosen && "hidden @lg:inline")}>
              {chosen?.title ?? "Tất cả tài liệu"}
            </span>
            <ChevronDownIcon className="size-3.5" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="max-h-80 w-72 rounded-xl">
          <DropdownMenuLabel className="font-normal text-muted-foreground">Tìm câu trả lời trong</DropdownMenuLabel>
          <DropdownMenuRadioGroup value={scope ?? ""} onValueChange={(key) => useStore.setState({ scope: key || null })}>
            <DropdownMenuRadioItem value="">Tất cả tài liệu</DropdownMenuRadioItem>
            {documents.map((d) => (
              <DropdownMenuRadioItem key={docKey(d)} value={docKey(d)}>
                <DocIcon kind={d.kind} />
                <span className="truncate">{d.title}</span>
              </DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}

export function Composer({ onAddFiles }: { onAddFiles: () => void }) {
  return (
    <ComposerPrimitive.Root className="@container w-full rounded-[1.75rem] border bg-card p-2 shadow-[0_2px_12px_rgb(0_0_0/0.05)] transition-colors focus-within:border-muted-foreground/60">
      {/* One row; the buttons stay at the bottom while a long question grows */}
      <div className="flex flex-wrap items-end gap-1">
        <Tip label="Thêm tài liệu">
          <Button type="button" variant="ghost" size="icon" className="rounded-full" aria-label="Thêm tài liệu" onClick={onAddFiles}>
            <PlusIcon className="size-5" />
          </Button>
        </Tip>
        <ComposerPrimitive.Input
          id="question"
          rows={1}
          maxRows={8}
          maxLength={4000}
          autoFocus={matchMedia("(min-width: 768px)").matches}
          placeholder="Hỏi về tài liệu của bạn"
          aria-label="Câu hỏi của bạn"
          className="min-w-0 flex-1 resize-none bg-transparent px-1 py-1.5 text-base leading-6 outline-none placeholder:text-muted-foreground"
        />
        <ScopePicker />
        <div className="shrink-0">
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

import { FilePlusIcon, PanelLeftOpenIcon, SquarePenIcon } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { FirstPassword, KeepRecoveryCode, PasswordDialog, RecoveryDialog, SignIn } from "@/components/account";
import { ChatRuntime, Thread } from "@/components/chat/thread";
import { DocumentPanel } from "@/components/document-panel";
import { SettingsDialog } from "@/components/settings";
import { ShareDialog } from "@/components/share-dialog";
import { Sidebar } from "@/components/sidebar";
import { Tip } from "@/components/tip";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetTitle } from "@/components/ui/sheet";
import { Toaster } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { useMediaQuery } from "@/hooks/use-media-query";
import { addFiles, currentConversation, openConversation, start, useStore } from "@/lib/store";

const ACCEPTED = ".pdf,.docx,.xlsx,.xls,.png,.jpg,.jpeg";
const closePanel = () => useStore.setState({ panel: null });
const closeWindow = () => useStore.setState({ open: null });

function OpenWindow() {
  const open = useStore((s) => s.open);
  if (open?.what === "settings") return <SettingsDialog tab={open.tab} onClose={closeWindow} />;
  if (open?.what === "password") return <PasswordDialog onClose={closeWindow} />;
  if (open?.what === "recovery") return <RecoveryDialog onClose={closeWindow} />;
  if (open?.what === "sharing") return <ShareDialog doc={open.doc} onClose={closeWindow} />;
  return null;
}

export default function App() {
  const user = useStore((s) => s.user);
  const problem = useStore((s) => s.problem);
  const recovery = useStore((s) => s.recovery);
  useEffect(() => void start(), []);
  if (user?.must_change) return <FirstPassword />;
  if (user) return recovery ? <KeepRecoveryCode code={recovery} /> : <Workspace />;
  if (user === null) return <SignIn />;
  return problem && (
    <main role="alert" className="grid min-h-dvh place-content-center justify-items-center gap-4 px-6 text-center">
      <p>{problem}</p>
      <Button variant="outline" onClick={start}>Thử lại</Button>
    </main>
  );
}

function Workspace() {
  const roomForSidebar = useMediaQuery("(min-width: 768px)");
  const roomForPanel = useMediaQuery("(min-width: 1180px)");
  const [sidebar, setSidebar] = useState(() => localStorage.getItem("hedgedoc.sidebar") !== "closed");
  const [drawer, setDrawer] = useState(false);
  const panel = useStore((s) => s.panel);
  const title = useStore((s) => currentConversation(s)?.title);
  const input = useRef<HTMLInputElement>(null);
  const pickFiles = useCallback(() => input.current?.click(), []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // Dialogs, menus and sheets handle Escape themselves
      if (e.key === "Escape" && !e.defaultPrevented && !e.isComposing) closePanel();
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, []);

  const toggleSidebar = (open: boolean) => {
    if (!roomForSidebar) return setDrawer(open);
    setSidebar(open);
    localStorage.setItem("hedgedoc.sidebar", open ? "open" : "closed");
  };
  const add = (files: Iterable<File>) => {
    void addFiles(files);
    toggleSidebar(true); // where the progress shows
  };

  const sidebarContent = (
    <Sidebar onAddFiles={pickFiles} onCollapse={() => toggleSidebar(false)} onNavigate={() => setDrawer(false)} />
  );
  const showSidebar = roomForSidebar && sidebar;

  return (
    <TooltipProvider delayDuration={400}>
      <ChatRuntime>
        <div className="flex h-dvh overflow-hidden">
          {showSidebar ? (
            <aside aria-label="Tài liệu và lịch sử" className="w-72 shrink-0 border-r">{sidebarContent}</aside>
          ) : (
            <Sheet open={drawer && !roomForSidebar} onOpenChange={setDrawer}>
              <SheetContent
                side="left"
                showCloseButton={false}
                className="w-[min(20rem,85vw)] gap-0 p-0 outline-none"
                onOpenAutoFocus={(e) => {
                  // Focusing the first button would pop up its tooltip
                  e.preventDefault();
                  (e.currentTarget as HTMLElement).focus();
                }}
              >
                <SheetTitle className="sr-only">Tài liệu và lịch sử</SheetTitle>
                <SheetDescription className="sr-only">Tài liệu đã thêm và các câu đã hỏi</SheetDescription>
                {sidebarContent}
              </SheetContent>
            </Sheet>
          )}

          <main className="flex min-w-0 flex-1 flex-col">
            <header className="flex h-14 shrink-0 items-center gap-1 px-3">
              {!showSidebar && (
                <>
                  <Tip label="Mở thanh bên">
                    <Button variant="ghost" size="icon" aria-label="Mở thanh bên" onClick={() => toggleSidebar(true)}>
                      <PanelLeftOpenIcon className="size-5" />
                    </Button>
                  </Tip>
                  <Tip label="Cuộc trò chuyện mới">
                    <Button variant="ghost" size="icon" aria-label="Cuộc trò chuyện mới" onClick={() => openConversation(null)}>
                      <SquarePenIcon className="size-5" />
                    </Button>
                  </Tip>
                </>
              )}
              <p className="truncate px-2 text-sm font-medium">{title}</p>
            </header>
            <Thread onAddFiles={pickFiles} />
          </main>

          {roomForPanel ? (
            panel && (
              <aside aria-label="Tài liệu gốc" className="w-[min(44vw,46rem)] shrink-0 animate-in border-l duration-200 fade-in slide-in-from-right-4">
                <DocumentPanel {...panel} covers={false} onClose={closePanel} />
              </aside>
            )
          ) : (
            <Sheet open={!!panel} onOpenChange={(open) => !open && closePanel()}>
              <SheetContent side="right" showCloseButton={false} className="w-full gap-0 p-0 sm:max-w-xl">
                <SheetTitle className="sr-only">{panel?.doc.title}</SheetTitle>
                <SheetDescription className="sr-only">Nội dung tài liệu gốc</SheetDescription>
                {panel && <DocumentPanel {...panel} covers onClose={closePanel} />}
              </SheetContent>
            </Sheet>
          )}
        </div>
        <input
          ref={input}
          type="file"
          multiple
          hidden
          accept={ACCEPTED}
          onChange={(e) => {
            add([...e.target.files!]);
            e.target.value = "";
          }}
        />
        <DropOverlay onDrop={add} />
        <OpenWindow />
        <Toaster />
      </ChatRuntime>
    </TooltipProvider>
  );
}

function DropOverlay({ onDrop }: { onDrop: (files: Iterable<File>) => void }) {
  const [dragging, setDragging] = useState(false);
  const latest = useRef(onDrop);
  latest.current = onDrop;
  useEffect(() => {
    let depth = 0;
    const controller = new AbortController();
    const on = <K extends "dragenter" | "dragleave" | "dragover" | "drop">(type: K, run: (e: DragEvent) => void) =>
      addEventListener(type, (e) => e.dataTransfer?.types.includes("Files") && run(e), { signal: controller.signal });
    on("dragenter", () => { depth++; setDragging(true); });
    on("dragleave", () => { if (--depth <= 0) { depth = 0; setDragging(false); } });
    on("dragover", (e) => e.preventDefault());
    on("drop", (e) => {
      e.preventDefault();
      depth = 0;
      setDragging(false);
      latest.current([...e.dataTransfer!.files]);
    });
    return () => controller.abort();
  }, []);
  if (!dragging) return null;
  return (
    <div className="pointer-events-none fixed inset-0 z-50 grid animate-in place-items-center bg-background/85 backdrop-blur-sm duration-150 fade-in">
      <p className="flex flex-col items-center gap-4 text-xl font-semibold"><FilePlusIcon className="size-10" aria-hidden /> Thả file vào đây để thêm</p>
    </div>
  );
}

import { ChevronLeftIcon, ChevronRightIcon, DownloadIcon, FileSearchIcon, ListXIcon, SparklesIcon, Trash2Icon, UploadIcon, UsersIcon, XIcon } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { Markdown } from "@/components/markdown";
import { Tip } from "@/components/tip";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter,
  AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { SkeletonLines, Spinner } from "@/components/ui/xevrion-loader-set";
import { api, docKey, docUrl, isAbort, messageOf, postJson, ROLES, type Doc } from "@/lib/api";
import { ask, leaveDocument, removeDocument, replaceDocument, useStore, type Panel } from "@/lib/store";

type Props = Panel & { onClose: () => void; /** The panel covers the chat, so using the chat closes it. */ covers: boolean };

export function DocumentPanel({ doc, source, onClose, covers }: Props) {
  const title = useRef<HTMLHeadingElement>(null);
  useEffect(() => title.current?.focus(), [doc, source]);
  return (
    <div className="flex h-full min-h-0 flex-col bg-background">
      <header className="flex shrink-0 items-start gap-3 py-3 pr-2 pl-5">
        <div className="min-w-0 flex-1 pt-1">
          <h2 ref={title} tabIndex={-1} className="truncate font-semibold outline-none">{doc.title}</h2>
          <p className="truncate text-sm text-muted-foreground">
            {source?.location ?? (doc.host ? `${doc.host} chia sẻ · ${ROLES[doc.role === "editor" ? "editor" : "viewer"].label}` : doc.name)}
          </p>
        </div>
        <Button variant="ghost" size="icon" aria-label="Đóng tài liệu" onClick={onClose}>
          <XIcon className="size-5" />
        </Button>
      </header>
      {!source && <DocumentActions doc={doc} leave={() => covers && onClose()} />}
      {doc.has_pages ? (
        <Pages key={docKey(doc) + (source?.location ?? "")} doc={doc} first={source?.page ?? 1} texts={source?.texts} />
      ) : source ? (
        <div className="min-h-0 flex-1 overflow-y-auto px-5 pb-6">
          <Passages texts={source.texts} />
        </div>
      ) : (
        <FullText key={docKey(doc)} doc={doc} />
      )}
    </div>
  );
}

function DocumentActions({ doc, leave }: { doc: Doc; leave: () => void }) {
  const [removing, setRemoving] = useState(false);
  const newVersion = useRef<HTMLInputElement>(null);
  const user = useStore((s) => s.user);
  const owner = user?.owner;
  const mine = !doc.share;
  const remove = async () => {
    setRemoving(true);
    try {
      await removeDocument(doc);
    } catch (error) {
      toast.error(`Chưa xóa được ${doc.title}`, { description: messageOf(error) });
      setRemoving(false);
    }
  };
  return (
    <div className="flex shrink-0 flex-wrap items-center gap-2 px-5 pb-3">
      <Button size="sm" className="rounded-full" onClick={() => { leave(); void ask(`Tóm tắt ${doc.title}`, doc); }}>
        <SparklesIcon /> Tóm tắt
      </Button>
      <Button
        size="sm"
        variant="outline"
        className="rounded-full"
        onClick={() => {
          useStore.setState({ scope: docKey(doc) });
          leave();
          setTimeout(() => document.getElementById("question")?.focus());
        }}
      >
        <FileSearchIcon /> Chỉ hỏi tài liệu này
      </Button>
      <div className="ml-auto flex">
        {/* Without accounts there is nobody to share with */}
        {mine && user?.name && (
          <Tip label="Chia sẻ">
            <Button size="icon-sm" variant={doc.is_shared ? "secondary" : "ghost"} aria-label="Chia sẻ" onClick={() => useStore.setState({ open: { what: "sharing", doc } })}>
              <UsersIcon />
            </Button>
          </Tip>
        )}
        {doc.role !== "viewer" && (
          <Tip label="Thay bằng bản mới">
            <Button size="icon-sm" variant="ghost" aria-label="Thay bằng bản mới" onClick={() => newVersion.current?.click()}><UploadIcon /></Button>
          </Tip>
        )}
        <input
          ref={newVersion}
          type="file"
          hidden
          accept={doc.name.slice(doc.name.lastIndexOf("."))}
          onChange={(e) => {
            if (e.target.files?.[0]) replaceDocument(doc, e.target.files[0]);
            e.target.value = "";
          }}
        />
        {doc.has_original && (
          <Tip label="Tải file gốc">
            <Button size="icon-sm" variant="ghost" asChild>
              <a href={docUrl(doc, "/file")} download={doc.name} aria-label="Tải file gốc"><DownloadIcon /></a>
            </Button>
          </Tip>
        )}
        {!mine && (
          <Tip label="Bỏ khỏi danh sách">
            <Button
              size="icon-sm" variant="ghost" aria-label="Bỏ khỏi danh sách"
              onClick={() => leaveDocument(doc).catch((e) => toast.error("Chưa bỏ được", { description: messageOf(e) }))}
            >
              <ListXIcon />
            </Button>
          </Tip>
        )}
        {mine && <AlertDialog>
          <Tip label="Xóa tài liệu">
            <AlertDialogTrigger asChild>
              <Button size="icon-sm" variant="ghost" aria-label="Xóa tài liệu" disabled={removing}>
                {removing ? <Spinner label="Đang xóa" className="[&_svg]:size-4" /> : <Trash2Icon />}
              </Button>
            </AlertDialogTrigger>
          </Tip>
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>Xóa {doc.title}?</AlertDialogTitle>
              <AlertDialogDescription>
                HedgeDoc sẽ không trả lời {doc.is_shared && "bất kỳ ai "}từ tài liệu này nữa.
                {doc.has_original && (owner ? " File gốc vẫn còn trong thư mục data/raw_docs." : " File gốc trên máy chủ cũng bị xóa.")}
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel>Giữ lại</AlertDialogCancel>
              <AlertDialogAction variant="destructive" onClick={remove}>Xóa tài liệu</AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>}
      </div>
    </div>
  );
}

const Passages = ({ texts }: { texts: string[] }) => (
  <div className="space-y-4">
    {texts.map((text, i) => (
      <div key={i} className="rounded-xl bg-marker/60 px-4 py-3"><Markdown>{text}</Markdown></div>
    ))}
  </div>
);

type Page = { url: string; number: number; marked: boolean };

function Pages({ doc, first, texts }: { doc: Doc; first: number; texts?: string[] }) {
  const [number, setNumber] = useState(first);
  const [count, setCount] = useState(0);
  const [page, setPage] = useState<Page | null>(null);
  const [error, setError] = useState("");
  const body = useRef<HTMLDivElement>(null);
  const marks = number === first ? texts : undefined;

  useEffect(() => {
    api(docUrl(doc, "/pages")).then((r) => r.json()).then((r) => setCount(r.count), () => {});
  }, [doc]);

  useEffect(() => {
    const controller = new AbortController();
    let url = "";
    setError("");
    (async () => {
      try {
        const path = docUrl(doc, `/pages/${number}`);
        const response = await (marks ? postJson(path, { texts: marks }, controller.signal) : api(path, { signal: controller.signal }));
        const blob = await response.blob();
        if (controller.signal.aborted) return;
        url = URL.createObjectURL(blob);
        setPage({ url, number, marked: response.headers.get("X-Marked") === "1" });
        body.current?.scrollTo(0, 0);
      } catch (e) {
        if (!isAbort(e)) setError(messageOf(e));
      }
    })();
    return () => {
      controller.abort();
      if (url) URL.revokeObjectURL(url);
    };
  }, [doc, number, marks]);

  const ready = page?.number === number;
  return (
    <>
      <div ref={body} tabIndex={0} role="region" aria-label="Nội dung tài liệu" className="min-h-0 flex-1 overflow-y-auto bg-muted p-4 outline-none">
        {error ? (
          <p className="text-sm text-destructive" role="alert">{error}</p>
        ) : ready ? (
          <>
            <img src={page.url} alt={`Trang ${number} của ${doc.title}`} className="w-full animate-in rounded-sm shadow-sm duration-200 fade-in" />
            {marks && !page.marked && (
              // A scan cannot be marked on the page itself, so show what was read from it
              <details className="mt-4 text-sm">
                <summary className="mb-3">Đoạn đã dùng để trả lời (máy đọc từ ảnh)</summary>
                <Passages texts={marks} />
              </details>
            )}
          </>
        ) : (
          <div className="grid aspect-[1/1.35] w-full place-items-center rounded-sm bg-background">
            <Spinner label={`Đang mở trang ${number}`} />
          </div>
        )}
      </div>
      {count > 1 && (
        <nav aria-label="Chuyển trang" className="flex shrink-0 items-center justify-between border-t px-2 py-2">
          <Button variant="ghost" disabled={number <= 1} onClick={() => setNumber(number - 1)}><ChevronLeftIcon /> Trang trước</Button>
          <span className="text-sm tabular-nums">{number} / {count}</span>
          <Button variant="ghost" disabled={number >= count} onClick={() => setNumber(number + 1)}>Trang sau <ChevronRightIcon /></Button>
        </nav>
      )}
    </>
  );
}

function FullText({ doc }: { doc: Doc }) {
  const [sections, setSections] = useState<{ location: string; text: string }[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    api(docUrl(doc, "/text")).then((r) => r.json()).then(setSections, (e) => setError(messageOf(e)));
  }, [doc]);
  return (
    <div tabIndex={0} role="region" aria-label="Nội dung tài liệu" className="min-h-0 flex-1 overflow-y-auto border-t px-5 py-5 outline-none">
      {error && <p className="text-sm text-destructive" role="alert">{error}</p>}
      {!sections && !error && (
        <div className="space-y-5">{[0, 1, 2, 3].map((i) => <SkeletonLines key={i} label="Đang mở tài liệu" className="w-full" />)}</div>
      )}
      {sections?.map((s, i) => (
        <section key={i} className="mb-8">
          <h3 className="mb-2 font-semibold">{s.location}</h3>
          <Markdown>{s.text}</Markdown>
        </section>
      ))}
    </div>
  );
}

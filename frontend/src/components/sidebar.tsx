import { ChevronRightIcon, PanelLeftCloseIcon, PlusIcon, SearchIcon, SquarePenIcon, Trash2Icon, UsersIcon } from "lucide-react";
import { useState, type ReactNode } from "react";
import { AccountMenu } from "@/components/account";
import { DocIcon } from "@/components/doc-icon";
import { LogoMark } from "@/components/logo";
import { Tip } from "@/components/tip";
import { Button } from "@/components/ui/button";
import { IndeterminateBar, SkeletonLines } from "@/components/ui/xevrion-loader-set";
import {
  dismissUpload, openConversation, removeConversation, retryUpload, useStore, type Upload,
} from "@/lib/store";
import { docKey, type Doc } from "@/lib/api";
import { cn } from "@/lib/utils";

const SHORT_LIST = 6;

// Lower case without accents, so that "hop dong" finds "Hợp đồng"
const plain = (s: string) => s.toLowerCase().normalize("NFD").replace(/\p{M}/gu, "").replace(/đ/g, "d");

const row =
  "flex min-h-9 pointer-coarse:min-h-11 w-full min-w-0 items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-left text-sm outline-none transition-colors hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring aria-[current=true]:bg-accent";

type Props = { onAddFiles: () => void; onCollapse: () => void; onNavigate: () => void };

export function Sidebar({ onAddFiles, onCollapse, onNavigate }: Props) {
  return (
    <div className="flex h-full min-h-0 flex-col bg-sidebar">
      <div className="flex h-14 shrink-0 items-center justify-between pr-2 pl-5">
        <h1 className="flex items-center gap-2 text-base font-semibold"><LogoMark className="size-5" /> HedgeDoc</h1>
        <Tip label="Ẩn thanh bên">
          <Button variant="ghost" size="icon" aria-label="Ẩn thanh bên" onClick={onCollapse}>
            <PanelLeftCloseIcon className="size-5" />
          </Button>
        </Tip>
      </div>
      <div className="shrink-0 px-2.5 pb-2">
        <button type="button" className={row} onClick={() => { openConversation(null); onNavigate(); }}>
          <SquarePenIcon className="size-4 shrink-0" aria-hidden /> Cuộc trò chuyện mới
        </button>
        <button type="button" className={row} onClick={onAddFiles}>
          <PlusIcon className="size-4 shrink-0" aria-hidden /> Thêm tài liệu
        </button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-2.5 pb-4">
        <Documents onNavigate={onNavigate} />
        <History onNavigate={onNavigate} />
      </div>
      <div className="shrink-0 border-t p-2">
        <AccountMenu />
      </div>
    </div>
  );
}

/** Whether a section is open, remembered by this browser. */
function useFold(name: string) {
  const key = `hedgedoc.closed.${name}`;
  const [open, setOpen] = useState(() => !localStorage.getItem(key));
  const toggle = () => {
    if (open) localStorage.setItem(key, "1");
    else localStorage.removeItem(key);
    setOpen(!open);
  };
  return { id: `${name}-title`, list: `${name}-list`, open, toggle };
}

type HeadingProps = ReturnType<typeof useFold> & { count?: number; children: ReactNode };

const Heading = ({ id, list, open, toggle, count, children }: HeadingProps) => (
  <h2 className="pt-3 pb-0.5">
    <button
      type="button"
      id={id}
      aria-expanded={open}
      aria-controls={list}
      onClick={toggle}
      className="flex min-h-8 w-full items-center gap-1.5 rounded-lg px-2.5 text-xs font-medium text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:min-h-11"
    >
      {children}
      <ChevronRightIcon className={cn("size-3.5 transition-transform", open && "rotate-90")} aria-hidden />
      {!open && !!count && <span className="ml-auto tabular-nums">{count}</span>}
    </button>
  </h2>
);

function Documents({ onNavigate }: { onNavigate: () => void }) {
  const documents = useStore((s) => s.documents);
  const uploads = useStore((s) => s.uploads);
  const own = documents?.filter((d) => !d.share) ?? null;
  const shared = documents?.filter((d) => d.share) ?? [];
  return (
    <>
      <DocumentList name="documents" title="Tài liệu" documents={own} uploads={uploads} onNavigate={onNavigate} />
      {!!shared.length && <DocumentList name="shared" title="Được chia sẻ với bạn" documents={shared} onNavigate={onNavigate} />}
    </>
  );
}

const NO_UPLOADS: Upload[] = [];
type ListProps = { name: string; title: string; documents: Doc[] | null; uploads?: Upload[]; onNavigate: () => void };

function DocumentList({ name, title, documents, uploads = NO_UPLOADS, onNavigate }: ListProps) {
  const fold = useFold(name);
  const openKey = useStore((s) => s.panel && docKey(s.panel.doc));
  const [all, setAll] = useState(false);
  const [filter, setFilter] = useState("");
  const many = (documents?.length ?? 0) > SHORT_LIST;
  const wanted = all ? plain(filter.trim()) : "";
  const found = (documents ?? []).filter((d) => plain(`${d.title} ${d.name} ${d.host ?? ""}`).includes(wanted));
  const shown = all ? found : found.slice(-SHORT_LIST);

  return (
    <section aria-labelledby={fold.id}>
      <Heading {...fold} count={documents?.length}>{title}</Heading>
      {/* Files on their way stay in sight */}
      {!!uploads.length && <ul>{uploads.map((upload) => <UploadRow key={upload.id} upload={upload} />)}</ul>}
      <div id={fold.list} hidden={!fold.open}>
        {all && many && (
          <label className="mx-0.5 mb-1.5 flex h-9 items-center gap-2 rounded-lg border bg-background px-2.5 focus-within:border-muted-foreground">
            <SearchIcon className="size-4 shrink-0 text-muted-foreground" aria-hidden />
            <input
              type="search"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder="Tìm theo tên"
              aria-label="Tìm tài liệu theo tên"
              className="w-full min-w-0 bg-transparent text-sm outline-none placeholder:text-muted-foreground"
            />
          </label>
        )}
        <ul>
          {shown.map((doc) => (
            <li key={docKey(doc)}>
              <button
                type="button"
                title={doc.host ? `${doc.name}, ${doc.host} chia sẻ` : doc.name}
                aria-current={docKey(doc) === openKey}
                className={row}
                onClick={() => { useStore.setState({ panel: { doc } }); onNavigate(); }}
              >
                <DocIcon kind={doc.kind} className="size-4 shrink-0 text-muted-foreground" />
                <span className="min-w-0 flex-1 truncate">{doc.title}</span>
                {!doc.share && doc.is_shared && <UsersIcon className="size-3.5 shrink-0 text-muted-foreground" aria-label="Đang chia sẻ" />}
              </button>
            </li>
          ))}
          {!documents && [0, 1, 2].map((i) => (
            <li key={i} className="px-2.5 py-1.5"><SkeletonLines label="Đang tải danh sách tài liệu" className="w-full" /></li>
          ))}
          {documents && !shown.length && !uploads.length && (
            <li className="px-2.5 py-1.5 text-sm text-muted-foreground">
              {wanted ? "Không có tài liệu nào tên như vậy." : "Chưa có tài liệu nào."}
            </li>
          )}
        </ul>
        {many && (
          <button type="button" className={cn(row, "text-muted-foreground")} aria-expanded={all} onClick={() => { setAll(!all); setFilter(""); }}>
            {all ? "Thu gọn" : `Xem tất cả ${documents!.length} tài liệu`}
          </button>
        )}
      </div>
    </section>
  );
}

function UploadRow({ upload }: { upload: Upload }) {
  const failed = upload.state === "failed";
  return (
    <li className="px-2.5 py-2 text-sm">
      <p className="truncate" title={upload.file.name}>{upload.file.name}</p>
      {failed ? (
        <>
          <p className="mt-1 text-xs leading-5 text-destructive">{upload.text}</p>
          <div className="mt-2 flex gap-2">
            <Button size="xs" variant="outline" onClick={() => retryUpload(upload)}>Thử lại</Button>
            <Button size="xs" variant="ghost" onClick={() => dismissUpload(upload.id)}>Bỏ qua</Button>
          </div>
        </>
      ) : (
        <>
          {upload.state === "waiting" ? (
            <div className="mt-2 h-1 rounded-full bg-foreground/10" />
          ) : (
            <IndeterminateBar
              done={upload.state === "finished"}
              label={`Đang thêm ${upload.file.name}`}
              doneLabel={`Đã thêm ${upload.file.name}`}
              className="mt-2 w-full"
            />
          )}
          <p className="mt-1.5 text-xs text-muted-foreground tabular-nums">{upload.text}</p>
        </>
      )}
    </li>
  );
}

function History({ onNavigate }: { onNavigate: () => void }) {
  const conversations = useStore((s) => s.conversations);
  const currentId = useStore((s) => s.currentId);
  const fold = useFold("history");
  if (!conversations.length) return null;
  return (
    <section aria-labelledby={fold.id}>
      <Heading {...fold} count={conversations.length}>Đã hỏi gần đây</Heading>
      <ul id={fold.list} hidden={!fold.open}>
        {conversations.map((c) => (
          <li key={c.id} className="group relative">
            <button
              type="button"
              title={c.title}
              aria-current={c.id === currentId}
              className={cn(row, "pr-10")}
              onClick={() => { openConversation(c.id); onNavigate(); }}
            >
              <span className="truncate">{c.title}</span>
            </button>
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label={`Xóa cuộc trò chuyện ${c.title}`}
              className="absolute top-1/2 right-0.5 -translate-y-1/2 text-muted-foreground opacity-0 group-hover:opacity-100 focus-visible:opacity-100 pointer-coarse:opacity-100"
              onClick={() => void removeConversation(c.id)}
            >
              <Trash2Icon />
            </Button>
          </li>
        ))}
      </ul>
    </section>
  );
}

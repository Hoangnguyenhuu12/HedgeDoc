import { LinkIcon, XIcon } from "lucide-react";
import { Dialog } from "radix-ui";
import { useEffect, useId, useState, type FormEvent } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { SkeletonLines } from "@/components/ui/xevrion-loader-set";
import { api, docUrl, messageOf, putJson, type Doc } from "@/lib/api";
import { loadDocuments, useStore } from "@/lib/store";

type Role = "viewer" | "editor";
type Access = "restricted" | "everyone" | "link";
type Person = { name: string; role: Role; /** Has never signed in, so has no key for an encrypted document yet */ waiting?: boolean };
type Sharing = { people: Person[]; access: Access; role: Role; link: string | null; known: string[] };

const ACCESS: Record<Access, { label: string; hint: string }> = {
  restricted: { label: "Chỉ những người ở trên", hint: "Không ai khác mở được, kể cả khi có link." },
  link: { label: "Người có link", hint: "Ai có tài khoản HedgeDoc và mở link này thì dùng được." },
  everyone: { label: "Mọi người trong HedgeDoc", hint: "Tài liệu hiện sẵn trong danh sách của mọi tài khoản." },
};
const box =
  "h-10 min-w-0 rounded-lg border border-input bg-card px-2.5 text-base outline-none focus-visible:border-muted-foreground focus-visible:ring-2 focus-visible:ring-ring sm:text-sm";

function RoleSelect({ label, value, onChange }: { label: string; value: Role; onChange: (role: Role) => void }) {
  return (
    <select aria-label={label} value={value} onChange={(e) => onChange(e.target.value as Role)} className={`${box} shrink-0`}>
      <option value="viewer">Chỉ xem</option>
      <option value="editor">Được sửa</option>
    </select>
  );
}

/** Who else may use a document. Every change is saved at once. */
export function ShareDialog({ doc, onClose }: { doc: Doc; onClose: () => void }) {
  const [sharing, setSharing] = useState<Sharing | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [newRole, setNewRole] = useState<Role>("viewer");
  const names = useId();
  const owner = useStore((s) => s.user?.owner);
  const path = docUrl(doc, "/sharing");
  useEffect(() => {
    api(path).then((r) => r.json()).then(setSharing, (e) => setError(messageOf(e)));
  }, [path]);

  const save = async (change: Partial<Sharing>) => {
    const { people, access, role } = { ...sharing!, ...change };
    setBusy(true);
    setError("");
    try {
      setSharing(await (await putJson(path, { people, access, role })).json());
      void loadDocuments();
      return true;
    } catch (e) {
      setError(messageOf(e));
      return false;
    } finally {
      setBusy(false);
    }
  };
  const add = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = e.currentTarget;
    const name = String(new FormData(form).get("person")).trim().toLowerCase();
    const others = sharing!.people.filter((p) => p.name !== name);
    if (name && (await save({ people: [...others, { name, role: newRole }] }))) form.reset();
  };
  const copy = async () => {
    // The link exists once the choices have been saved for the first time
    const link = sharing!.link;
    if (!link) return;
    try {
      await navigator.clipboard.writeText(link);
      toast.success("Đã sao chép link");
    } catch {
      toast.error("Trình duyệt không cho sao chép", { description: link });
    }
  };

  return (
    <Dialog.Root open onOpenChange={(open) => !open && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-black/50 data-[state=open]:animate-in data-[state=open]:fade-in-0" />
        <Dialog.Content
          aria-describedby={undefined}
          className="fixed top-1/2 left-1/2 z-50 max-h-[90dvh] w-[calc(100%-2rem)] max-w-md -translate-1/2 overflow-y-auto rounded-2xl border bg-background p-6 shadow-lg outline-none"
        >
          <div className="mb-5 flex items-start justify-between gap-3">
            <Dialog.Title className="min-w-0 pt-1 text-lg leading-7 font-semibold break-words">Chia sẻ {doc.title}</Dialog.Title>
            <Dialog.Close asChild>
              <Button variant="ghost" size="icon" aria-label="Đóng" className="-mt-0.5 -mr-3 shrink-0"><XIcon className="size-5" /></Button>
            </Dialog.Close>
          </div>
          {!sharing && !error && <SkeletonLines label="Đang mở phần chia sẻ" className="w-full" />}
          {sharing && (
            <fieldset disabled={busy} className="space-y-6">
              <div className="space-y-3">
                <form onSubmit={add} className="flex gap-2">
                  <input
                    name="person" list={names} required maxLength={64} autoCapitalize="none" autoComplete="off" spellCheck={false}
                    placeholder="Tên đăng nhập" aria-label="Tên đăng nhập của người được chia sẻ" className={`${box} flex-1`}
                  />
                  <datalist id={names}>{sharing.known.map((n) => <option key={n} value={n} />)}</datalist>
                  <RoleSelect label="Quyền của người mới" value={newRole} onChange={setNewRole} />
                  <Button type="submit" className="h-10 shrink-0 rounded-lg">Thêm</Button>
                </form>
                {!!sharing.people.length && (
                  <ul className="space-y-1.5">
                    {sharing.people.map((p) => {
                      const others = sharing.people.filter((o) => o !== p);
                      return (
                        <li key={p.name} className="flex items-center gap-2 text-sm">
                          <span className="min-w-0 flex-1">
                            <span className="block truncate">{p.name}</span>
                            {p.waiting && <span className="block text-xs text-muted-foreground">Mở được sau khi họ đăng nhập lần đầu và bạn vào lại HedgeDoc</span>}
                          </span>
                          <RoleSelect
                            label={`Quyền của ${p.name}`} value={p.role}
                            onChange={(role) => void save({ people: sharing.people.map((o) => (o === p ? { ...p, role } : o)) })}
                          />
                          <Button variant="ghost" size="icon-sm" aria-label={`Bỏ ${p.name}`} onClick={() => void save({ people: others })}><XIcon /></Button>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>
              <div className="space-y-2">
                <h3 className="text-sm font-medium">Ai khác dùng được</h3>
                <div className="flex gap-2">
                  <select
                    aria-label="Ai khác dùng được" value={sharing.access} className={`${box} flex-1`}
                    onChange={(e) => void save({ access: e.target.value as Access })}
                  >
                    {(Object.keys(ACCESS) as Access[]).map((a) => <option key={a} value={a}>{ACCESS[a].label}</option>)}
                  </select>
                  {sharing.access !== "restricted" && (
                    <RoleSelect label="Quyền của họ" value={sharing.role} onChange={(role) => void save({ role })} />
                  )}
                </div>
                <p className="text-xs leading-5 text-muted-foreground">{ACCESS[sharing.access].hint}{sharing.access === "everyone" && !owner && " Chủ máy cũng đọc được."}</p>
              </div>
              <p className="border-t pt-4 text-xs leading-5 text-muted-foreground">
                Chỉ xem: hỏi, mở và tải tài liệu. Được sửa: thêm quyền thay bằng bản mới. Chỉ bạn xóa được tài liệu và đổi phần chia sẻ.
              </p>
            </fieldset>
          )}
          {error && <p role="alert" className="mt-4 text-sm leading-6 text-destructive">{error}</p>}
          {sharing && (
            <div className="mt-5 flex justify-between gap-2">
              {sharing.link && (sharing.access !== "restricted" || sharing.people.length > 0)
                ? <Button variant="outline" className="rounded-full" onClick={copy}><LinkIcon /> Sao chép link</Button>
                : <span />}
              <Dialog.Close asChild><Button className="rounded-full">Xong</Button></Dialog.Close>
            </div>
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

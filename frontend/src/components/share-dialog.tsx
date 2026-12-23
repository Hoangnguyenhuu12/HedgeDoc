import { CheckIcon, ChevronDownIcon, GlobeIcon, LinkIcon, LockIcon, UsersIcon, type LucideIcon } from "lucide-react";
import { Dialog } from "radix-ui";
import { useEffect, useId, useState, type FormEvent, type ReactNode } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { SkeletonLines } from "@/components/ui/xevrion-loader-set";
import { api, docUrl, messageOf, putJson, ROLES, type Doc, type Role } from "@/lib/api";
import { loadDocuments, useStore } from "@/lib/store";

type Access = "restricted" | "everyone" | "link";
type Person = { name: string; role: Role; /** Has never signed in, so has no key for an encrypted document yet */ waiting?: boolean };
type Sharing = { people: Person[]; access: Access; role: Role; link: string | null; known: string[] };
type Choices<T extends string> = Record<T, { label: string; hint: string }>;

const ACCESS: Choices<Access> = {
  restricted: { label: "Hạn chế", hint: "Chỉ những người có quyền truy cập mới mở được" },
  link: { label: "Bất kỳ ai có liên kết", hint: "Ai có tài khoản HedgeDoc và mở liên kết này đều dùng được" },
  everyone: { label: "Mọi người trong HedgeDoc", hint: "Hiện sẵn trong danh sách tài liệu của mọi tài khoản" },
};
const ACCESS_ICONS: Record<Access, LucideIcon> = { restricted: LockIcon, link: GlobeIcon, everyone: UsersIcon };
const circle = "grid size-9 shrink-0 place-items-center rounded-full";

/** Shows the choice in use; the others and what they mean are one click away. */
function Picker<T extends string>({ label, value, choices, onChange, children }: {
  label: string; value: T; choices: Choices<T>; onChange: (value: T) => void; /** More menu items */ children?: ReactNode;
}) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="sm" aria-label={`${label}: ${choices[value].label}`} className="-mx-2 max-w-full has-[>svg]:px-2 pointer-coarse:h-11">
          <span className="truncate">{choices[value].label}</span> <ChevronDownIcon className="size-3.5" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-72 rounded-xl p-1.5">
        {(Object.keys(choices) as T[]).map((key) => (
          <DropdownMenuItem key={key} role="menuitemradio" aria-checked={key === value} onSelect={() => key !== value && onChange(key)}>
            <CheckIcon className={key === value ? "" : "invisible"} />
            <span>{choices[key].label}<span className="block text-xs text-muted-foreground">{choices[key].hint}</span></span>
          </DropdownMenuItem>
        ))}
        {children}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function PersonRow({ name, note, children }: { name: string; note?: string; children: ReactNode }) {
  return (
    <li className="flex min-h-11 items-center gap-3 text-sm">
      <span aria-hidden className={`${circle} bg-foreground font-medium text-background uppercase`}>{name[0]}</span>
      <span className="min-w-0 flex-1">
        <span className="block truncate font-medium">{name}</span>
        {note && <span className="block text-xs text-muted-foreground">{note}</span>}
      </span>
      {children}
    </li>
  );
}

/** Who else may use a document. Every change is saved at once. */
export function ShareDialog({ doc, onClose }: { doc: Doc; onClose: () => void }) {
  const [sharing, setSharing] = useState<Sharing | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const names = useId();
  const user = useStore((s) => s.user!);
  const [typed, setTyped] = useState("");
  const [newRole, setNewRole] = useState<Role>("viewer");
  const [removed, setRemoved] = useState<Person | null>(null);
  const path = docUrl(doc, "/sharing");
  useEffect(() => {
    api(path).then((r) => r.json()).then(setSharing, (e) => setError(messageOf(e)));
  }, [path]);

  const save = async (change: Partial<Sharing>) => {
    if (busy) return false;
    const { people, access, role } = { ...sharing!, ...change };
    setBusy(true);
    setError("");
    setRemoved(null);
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
  /** Takes one name or several, so a pasted list works too. */
  const add = async (e: FormEvent) => {
    e.preventDefault();
    const names = [...new Set(typed.toLowerCase().split(/[\s,;]+/).filter(Boolean))];
    const added = names.filter((name) => !sharing!.people.some((p) => p.name === name));
    if (!added.length) setError(names.length ? `${names.join(", ")} đã có quyền truy cập.` : "");
    else if (await save({ people: [...sharing!.people, ...added.map((name) => ({ name, role: newRole }))] })) setTyped("");
  };
  const remove = async (person: Person) => {
    if (await save({ people: sharing!.people.filter((p) => p !== person) })) setRemoved(person);
  };
  const copy = async () => {
    // The link exists once the choices have been saved for the first time
    const link = sharing!.link;
    if (!link) return;
    try {
      await navigator.clipboard.writeText(link);
      toast.success("Đã sao chép liên kết");
    } catch {
      toast.error("Trình duyệt không cho sao chép", { description: link });
    }
  };

  const AccessIcon = ACCESS_ICONS[sharing?.access ?? "restricted"];

  return (
    <Dialog.Root open onOpenChange={(open) => !open && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-black/50 data-[state=open]:animate-in data-[state=open]:fade-in-0" />
        <Dialog.Content
          aria-describedby={undefined}
          aria-busy={busy}
          className="fixed top-1/2 left-1/2 z-50 max-h-[90dvh] w-[calc(100%-2rem)] max-w-lg -translate-1/2 space-y-5 overflow-y-auto rounded-2xl border bg-background p-6 shadow-lg outline-none"
        >
          <Dialog.Title className="text-lg leading-7 font-semibold break-words">Chia sẻ “{doc.title}”</Dialog.Title>
          {!sharing && !error && <SkeletonLines label="Đang mở phần chia sẻ" className="w-full" />}
          {sharing && (
            <form onSubmit={add}>
              <input
                list={names} value={typed} onChange={(e) => { setTyped(e.target.value); setError(""); }}
                autoFocus={matchMedia("(pointer: fine)").matches} autoCapitalize="none" autoComplete="off" spellCheck={false}
                placeholder="Thêm bằng tên đăng nhập" aria-label="Tên đăng nhập của những người được chia sẻ"
                className="h-12 w-full rounded-lg border border-input bg-card px-3.5 text-base outline-none placeholder:text-muted-foreground focus-visible:border-muted-foreground focus-visible:ring-2 focus-visible:ring-ring sm:text-sm [&::-webkit-calendar-picker-indicator]:hidden!"
              />
              {/* Suggestions go on after a comma: each repeats the names before it */}
              <datalist id={names}>
                {sharing.known.filter((n) => !sharing.people.some((p) => p.name === n)).map((n) => <option key={n} value={typed.replace(/[^\s,;]*$/, "") + n} />)}
              </datalist>
              {typed.trim() && (
                <div className="mt-2 flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                  <span className="text-xs text-muted-foreground">Nhiều người: cách nhau bằng dấu phẩy</span>
                  <div className="flex items-center justify-between gap-4 max-sm:w-full">
                    <Picker label="Quyền của người mới" value={newRole} choices={ROLES} onChange={setNewRole} />
                    <Button type="submit" size="sm" className="pointer-coarse:h-11">Thêm</Button>
                  </div>
                </div>
              )}
            </form>
          )}
          {error && <p role="alert" className="text-sm leading-6 text-destructive">{error}</p>}
          {sharing && (
            <div className={`space-y-5 transition-opacity ${busy ? "opacity-60" : ""}`}>
              <section>
                <h3 className="mb-2 text-sm font-semibold">Những người có quyền truy cập</h3>
                <ul className="space-y-1">
                  <PersonRow name={user.name} note="Bạn"><span className="text-muted-foreground">Chủ sở hữu</span></PersonRow>
                  {sharing.people.map((p) => (
                    <PersonRow key={p.name} name={p.name} note={p.waiting ? "Mở được sau khi họ đăng nhập lần đầu và bạn vào lại HedgeDoc" : undefined}>
                      <Picker
                        label={`Quyền của ${p.name}`} value={p.role} choices={ROLES}
                        onChange={(role) => void save({ people: sharing.people.map((o) => (o === p ? { ...p, role } : o)) })}
                      >
                        <DropdownMenuSeparator />
                        <DropdownMenuItem className="pl-8" onSelect={() => void remove(p)}>Xóa quyền truy cập</DropdownMenuItem>
                      </Picker>
                    </PersonRow>
                  ))}
                </ul>
                <p role="status" className="text-sm text-muted-foreground">
                  {removed && (
                    <>
                      Đã xóa quyền của {removed.name}.{" "}
                      <Button variant="link" className="px-1" onClick={() => void save({ people: [...sharing.people, removed] })}>Hoàn tác</Button>
                    </>
                  )}
                </p>
              </section>
              <section>
                <h3 className="mb-2 text-sm font-semibold">Quyền truy cập chung</h3>
                <div className="flex items-center gap-3">
                  <span aria-hidden className={`${circle} bg-muted`}><AccessIcon className="size-4" /></span>
                  <div className="flex min-w-0 flex-1 flex-col items-start sm:flex-row sm:items-center sm:gap-3">
                    <div className="min-w-0 flex-1">
                      <Picker label="Quyền truy cập chung" value={sharing.access} choices={ACCESS} onChange={(access) => void save({ access })} />
                      <p className="text-xs leading-5 text-muted-foreground">{ACCESS[sharing.access].hint}{sharing.access === "everyone" && !user.owner && ". Chủ máy cũng đọc được"}</p>
                    </div>
                    {sharing.access !== "restricted" && <Picker label="Quyền của họ" value={sharing.role} choices={ROLES} onChange={(role) => void save({ role })} />}
                  </div>
                </div>
              </section>
            </div>
          )}
          <div className="flex justify-end gap-2 pt-1">
            {sharing?.link && (sharing.access !== "restricted" || sharing.people.length > 0) && (
              <Button variant="outline" size="lg" className="mr-auto rounded-full" onClick={copy}><LinkIcon /> Sao chép liên kết</Button>
            )}
            <Dialog.Close asChild><Button size="lg" className="rounded-full">Xong</Button></Dialog.Close>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

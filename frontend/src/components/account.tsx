import { ChevronsUpDownIcon, EyeIcon, EyeOffIcon } from "lucide-react";
import { Dialog } from "radix-ui";
import { useId, useState, type ComponentProps, type FormEvent, type ReactNode } from "react";
import { toast } from "sonner";
import { LogoMark } from "@/components/logo";
import { Button } from "@/components/ui/button";
import { AccountMenuContent, UsageRing } from "@/components/account-menu";
import { DropdownMenu, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Toaster } from "@/components/ui/sonner";
import { Spinner } from "@/components/ui/xevrion-loader-set";
import { messageOf } from "@/lib/api";
import { changePassword, newRecoveryCode, signIn, useStore } from "@/lib/store";

const field =
  "h-11 w-full rounded-xl border border-input bg-card px-3.5 text-base outline-none transition-colors focus-visible:border-muted-foreground focus-visible:ring-2 focus-visible:ring-ring";

function Field({ label, hint, ...input }: { label: string; hint?: string } & ComponentProps<"input">) {
  const id = useId();
  const [shown, setShown] = useState(false);
  const secret = input.type === "password";
  return (
    <div className="space-y-1.5">
      <label htmlFor={id} className="block text-sm font-medium">{label}</label>
      <div className="relative">
        <input
          id={id}
          required
          autoCapitalize="none"
          spellCheck={false}
          aria-describedby={hint && `${id}-hint`}
          {...input}
          type={secret && shown ? "text" : input.type}
          className={secret ? `${field} pr-12` : field}
        />
        {secret && (
          <Button
            type="button"
            variant="ghost"
            size="icon"
            aria-label={shown ? "Ẩn mật khẩu" : "Hiện mật khẩu"}
            className="absolute top-1/2 right-1 -translate-y-1/2 text-muted-foreground"
            onClick={() => setShown(!shown)}
          >
            {shown ? <EyeOffIcon /> : <EyeIcon />}
          </Button>
        )}
      </div>
      {hint && <p id={`${id}-hint`} className="text-xs leading-5 text-muted-foreground">{hint}</p>}
    </div>
  );
}

/** A form that shows what went wrong and cannot be sent twice. */
function Form({ action, submit, children }: { action: (data: FormData) => Promise<void>; submit: string; children: ReactNode }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const send = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const data = new FormData(e.currentTarget);
    setBusy(true);
    setError("");
    try {
      await action(data);
    } catch (problem) {
      setError(messageOf(problem));
    }
    setBusy(false);
  };
  return (
    <form onSubmit={send} className="space-y-4">
      {children}
      {error && <p role="alert" className="text-sm leading-6 text-destructive">{error}</p>}
      <Button type="submit" disabled={busy} className="h-11 w-full rounded-xl">
        {busy && <Spinner label="Đang xử lý" className="[&_svg]:size-4" />}
        {submit}
      </Button>
    </form>
  );
}

const Screen = ({ title, text, children }: { title: string; text: string; children: ReactNode }) => (
  <main className="grid min-h-dvh place-items-center px-6 py-10">
    <div className="w-full max-w-sm space-y-7">
      <div className="space-y-2">
        <p className="mb-8 flex items-center gap-2 font-semibold"><LogoMark className="size-5" /> HedgeDoc</p>
        <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
        <p className="leading-6 text-pretty text-muted-foreground">{text}</p>
      </div>
      {children}
    </div>
  </main>
);

export const SignIn = () => (
  <Screen title="Đăng nhập" text="Tài khoản do chủ máy cấp. Bạn quên mật khẩu thì nhờ chủ máy đặt lại.">
    <Form submit="Đăng nhập" action={(data) => signIn(String(data.get("name")), String(data.get("password")))}>
      <Field label="Tên đăng nhập" name="name" type="text" autoComplete="username" maxLength={64} autoFocus />
      <Field label="Mật khẩu" name="password" type="password" autoComplete="current-password" maxLength={256} />
    </Form>
  </Screen>
);

function PasswordForm({ onDone }: { onDone?: () => void }) {
  const name = useStore((s) => s.user?.name);
  const reset = useStore((s) => s.user?.needs_recovery);
  const [startOver, setStartOver] = useState(false);
  const change = async (data: FormData) => {
    const next = String(data.get("new"));
    if (next !== data.get("again")) throw new Error("Hai lần gõ mật khẩu mới không giống nhau.");
    await changePassword(String(data.get("current")), next, reset ? { recovery: String(data.get("recovery") ?? ""), start_over: startOver } : {});
    onDone?.();
  };
  return (
    <Form submit={startOver ? "Xóa hết và bắt đầu lại" : "Đổi mật khẩu"} action={change}>
      {/* Tells password managers which account this is */}
      <input type="text" name="username" autoComplete="username" value={name} readOnly hidden />
      <Field label="Mật khẩu hiện tại" name="current" type="password" autoComplete="current-password" maxLength={256} autoFocus />
      {reset && !startOver && (
        <Field
          label="Mã khôi phục" name="recovery" type="text" autoComplete="off" maxLength={100}
          hint="Mã 8 nhóm chữ và số bạn đã cất khi tạo tài khoản. Có mã này thì tài liệu và lịch sử cũ còn nguyên."
        />
      )}
      <Field
        label="Mật khẩu mới" name="new" type="password" autoComplete="new-password" minLength={10} maxLength={128}
        hint="Ít nhất 10 ký tự. Ghép vài từ không liên quan với nhau là vừa dễ nhớ vừa khó đoán."
      />
      <Field label="Gõ lại mật khẩu mới" name="again" type="password" autoComplete="new-password" maxLength={128} />
      {reset && (
        <label className="flex items-start gap-2.5 text-sm leading-6">
          <input type="checkbox" checked={startOver} onChange={(e) => setStartOver(e.target.checked)} className="mt-1 size-4 shrink-0 accent-destructive" />
          <span>Tôi không còn mã khôi phục. Xóa hết tài liệu và lịch sử cũ để dùng tài khoản trống, không lấy lại được.</span>
        </label>
      )}
    </Form>
  );
}

export function FirstPassword() {
  const reset = useStore((s) => s.user?.needs_recovery);
  return (
    <Screen
      title="Đặt mật khẩu của bạn"
      text={reset
        ? "Chủ máy đã đặt lại mật khẩu của bạn. Tài liệu của bạn được mã hóa nên cần thêm mã khôi phục để mở lại."
        : "Bạn đang dùng mật khẩu tạm. Hãy đổi sang mật khẩu chỉ mình bạn biết để bắt đầu."}
    >
      <PasswordForm />
    </Screen>
  );
}

function RecoveryCode({ code, onDone }: { code: string; onDone: () => void }) {
  const [kept, setKept] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      toast.success("Đã sao chép mã khôi phục");
    } catch {
      toast.error("Trình duyệt không cho sao chép. Bạn hãy chép tay nhé.");
    }
  };
  const groups = code.split("-");
  return (
    <div className="space-y-5">
      <p className="rounded-xl border bg-card p-4 text-center font-mono text-lg leading-8 select-all">
        {groups.slice(0, 4).join("-")}<br />{groups.slice(4).join("-")}
      </p>
      <Button type="button" variant="outline" className="h-11 w-full rounded-xl" onClick={copy}>Sao chép mã</Button>
      <p className="text-sm leading-6 text-muted-foreground">
        Hãy cất ở nơi khác máy này, như giấy hoặc trình quản lý mật khẩu. Nếu quên mật khẩu mà không còn mã, không ai mở lại được tài liệu của bạn, kể cả chủ máy.
      </p>
      <label className="flex items-center gap-2.5 text-sm">
        <input type="checkbox" checked={kept} onChange={(e) => setKept(e.target.checked)} className="size-4 shrink-0 accent-foreground" />
        Tôi đã cất mã này
      </label>
      <Button type="button" disabled={!kept} className="h-11 w-full rounded-xl" onClick={onDone}>Tiếp tục</Button>
    </div>
  );
}

export const KeepRecoveryCode = ({ code }: { code: string }) => (
  <Screen title="Cất mã khôi phục" text="Tài liệu và lịch sử của bạn được mã hóa bằng mật khẩu. Mã này mở lại được chúng khi bạn quên mật khẩu, và chỉ hiện một lần.">
    <RecoveryCode code={code} onDone={() => useStore.setState({ recovery: null })} />
    <Toaster />
  </Screen>
);

/** The account in use, at the bottom of the sidebar, with everything that is about the person or the app. */
export function AccountMenu() {
  const user = useStore((s) => s.user);
  if (!user) return null;
  const name = user.name || "Chủ máy"; // HedgeDoc has no accounts yet
  return (
    <div className="flex items-center gap-1">
      <DropdownMenu>
        <DropdownMenuTrigger className="flex min-h-12 min-w-0 flex-1 items-center gap-2.5 rounded-xl px-2 py-1.5 text-left outline-none transition-colors hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring data-[state=open]:bg-accent">
          <span aria-hidden className="grid size-8 shrink-0 place-items-center rounded-full bg-foreground text-sm font-medium text-background uppercase">
            {name[0]}
          </span>
          <span className="min-w-0 flex-1 truncate text-sm">
            <span className="font-medium">{name}</span>
            {user.name && <span className="text-muted-foreground"> · {user.owner ? "Admin" : "User"}</span>}
          </span>
          <ChevronsUpDownIcon className="size-4 shrink-0 text-muted-foreground" aria-hidden />
        </DropdownMenuTrigger>
        <AccountMenuContent />
      </DropdownMenu>
      <UsageRing />
    </div>
  );
}

function AccountDialog({ title, text, onClose, children }: { title: string; text: string; onClose: () => void; children: ReactNode }) {
  return (
    <Dialog.Root open onOpenChange={(open) => !open && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-black/50 data-[state=open]:animate-in data-[state=open]:fade-in-0" />
        <Dialog.Content className="fixed top-1/2 left-1/2 z-50 max-h-[90dvh] w-[calc(100%-2rem)] max-w-sm -translate-1/2 space-y-5 overflow-y-auto rounded-2xl border bg-background p-6 shadow-lg outline-none">
          <div className="space-y-1.5">
            <Dialog.Title className="text-lg font-semibold">{title}</Dialog.Title>
            <Dialog.Description className="text-sm leading-6 text-muted-foreground">{text}</Dialog.Description>
          </div>
          {children}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

const Later = () => <Dialog.Close asChild><Button variant="ghost" className="h-11 w-full rounded-xl">Để sau</Button></Dialog.Close>;

export const PasswordDialog = ({ onClose }: { onClose: () => void }) => (
  <AccountDialog title="Đổi mật khẩu" text="Các máy khác đang dùng tài khoản này sẽ bị đăng xuất." onClose={onClose}>
    <PasswordForm onDone={() => { onClose(); toast.success("Đã đổi mật khẩu"); }} />
    <Later />
  </AccountDialog>
);

export function RecoveryDialog({ onClose }: { onClose: () => void }) {
  const [code, setCode] = useState("");
  return (
    <AccountDialog
      title="Mã khôi phục" onClose={onClose}
      text={code ? "Mã này chỉ hiện một lần." : "Mã mở lại tài liệu khi bạn quên mật khẩu. Tạo mã mới thì mã cũ hết dùng được."}
    >
      {code ? <RecoveryCode code={code} onDone={onClose} /> : (
        <>
          <Form submit="Tạo mã mới" action={async (data) => setCode(await newRecoveryCode(String(data.get("password"))))}>
            <Field label="Mật khẩu" name="password" type="password" autoComplete="current-password" maxLength={256} autoFocus />
          </Form>
          <Later />
        </>
      )}
    </AccountDialog>
  );
}

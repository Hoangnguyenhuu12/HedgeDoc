import { XIcon } from "lucide-react";
import { Dialog, Tabs } from "radix-ui";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { SkeletonLines, Spinner } from "@/components/ui/xevrion-loader-set";
import { api, messageOf, postJson, putJson, type Amounts, type Limits } from "@/lib/api";
import { loadUsage, useStore } from "@/lib/store";
import { resetTime, timeLeft } from "@/lib/usage";
import { cn } from "@/lib/utils";

type Tuning = {
  temperature: number;
  top_p: number;
  max_tokens: number;
  top_k: number;
  coarse_k: number;
  semantic_share: number;
  chunk_size: number;
  auto_compact: boolean;
  compact_at: number;
};
type Numeric = Exclude<keyof Tuning, "auto_compact">;
type Backup = { folder: string; last: { time: number; size_mb: number; count: number } | null; error: string | null };
type Settings = {
  tuning: Tuning;
  defaults: Tuning;
  model: string | null;
  limits: Limits;
  computer: { backup: Backup; autostart: boolean | null } | null;
};

type SliderInfo = {
  key: Numeric; label: string; term: string; hint: string; min: number; max: number; step: number;
  show?: (value: number) => string;
};
const whole = (value: number) => value.toLocaleString("vi");
const decimal = (value: number) => value.toLocaleString("vi", { minimumFractionDigits: 1, maximumFractionDigits: 2 });

const MAIN: SliderInfo[] = [
  { key: "temperature", label: "Độ sáng tạo", term: "temperature", hint: "Thấp thì bám sát tài liệu. Cao thì diễn đạt đa dạng hơn nhưng dễ sai hơn.", min: 0, max: 1, step: 0.05, show: decimal },
  { key: "top_k", label: "Số đoạn trích", term: "top-k", hint: "Số đoạn tài liệu được đọc để trả lời. Nhiều hơn thì đủ ý hơn nhưng chậm hơn.", min: 1, max: 10, step: 1 },
  { key: "semantic_share", label: "Cách tìm", term: "hybrid search", hint: "Về 0% thì tìm đúng từ khóa. Về 100% thì tìm theo ý nghĩa.", min: 0, max: 1, step: 0.125, show: (v) => `${Math.round(v * 100)}% ý nghĩa` },
  { key: "max_tokens", label: "Độ dài câu trả lời", term: "max tokens", hint: "Câu trả lời dừng lại khi tới mức này.", min: 256, max: 2048, step: 128 },
];
const ADVANCED: SliderInfo[] = [
  { key: "top_p", label: "Độ rộng khi chọn từ", term: "top-p", hint: "Chỉ có tác dụng khi độ sáng tạo lớn hơn 0.", min: 0.1, max: 1, step: 0.05, show: decimal },
  { key: "coarse_k", label: "Số đoạn đem so sánh", term: "candidates", hint: "Số đoạn được xếp hạng trước khi chọn ra các đoạn trích.", min: 10, max: 60, step: 2 },
  { key: "chunk_size", label: "Độ dài mỗi đoạn", term: "chunk size", hint: "Tính bằng ký tự. Chỉ áp dụng cho tài liệu bạn thêm sau khi đổi.", min: 600, max: 2400, step: 200 },
];

const COMPACT: SliderInfo = {
  key: "compact_at", label: "Thu gọn khi dài tới", term: "token", hint: "Thấp thì trả lời nhanh hơn. Cao thì nhớ nguyên văn được lâu hơn.", min: 500, max: 3000, step: 250,
};

export function SettingsDialog({ tab, onClose }: { tab: string; onClose: () => void }) {
  return (
    <Dialog.Root open onOpenChange={(open) => !open && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-black/50 data-[state=open]:animate-in data-[state=open]:fade-in-0" />
        <Dialog.Content
          aria-describedby={undefined}
          onOpenAutoFocus={(e) => {
            e.preventDefault(); // the first control is not what people come for
            (e.currentTarget as HTMLElement).focus();
          }}
          className="fixed top-1/2 left-1/2 z-50 flex h-[min(42rem,90dvh)] w-[calc(100%-2rem)] max-w-lg -translate-1/2 flex-col overflow-hidden rounded-2xl border bg-background shadow-lg outline-none"
        >
          <header className="flex shrink-0 items-center justify-between pt-4 pr-3 pl-6">
            <Dialog.Title className="text-lg font-semibold">Cài đặt</Dialog.Title>
            <Dialog.Close asChild>
              <Button variant="ghost" size="icon" aria-label="Đóng cài đặt"><XIcon className="size-5" /></Button>
            </Dialog.Close>
          </header>
          <Content tab={tab} />
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

function Content({ tab }: { tab: string }) {
  const user = useStore((s) => s.user);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    api("/api/settings").then((r) => r.json()).then(setSettings, (e) => setError(messageOf(e)));
  }, []);
  if (error) return <p role="alert" className="px-6 py-6 text-sm text-destructive">{error}</p>;
  if (!settings) return <div className="px-6 py-6"><SkeletonLines label="Đang mở cài đặt" className="w-full" /></div>;

  const { computer } = settings;
  const tabs = [
    { id: "answers", label: "Trả lời", content: <Answers settings={settings} /> },
    { id: "usage", label: "Mức sử dụng", content: <UsageTab /> },
    ...(computer && user?.name ? [{ id: "people", label: "Người dùng", content: <People first={settings.limits} /> }] : []),
    ...(computer ? [{ id: "computer", label: "Máy này", content: <Computer first={computer} /> }] : []),
  ];
  return (
    <Tabs.Root defaultValue={tab} className="flex min-h-0 flex-1 flex-col">
      <Tabs.List className="mx-6 mt-3 flex shrink-0 gap-5 overflow-x-auto border-b">
        {tabs.map((t) => (
          <Tabs.Trigger
            key={t.id}
            value={t.id}
            className="cursor-pointer whitespace-nowrap border-b-2 border-transparent py-2.5 text-sm text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring data-[state=active]:border-foreground data-[state=active]:font-medium data-[state=active]:text-foreground"
          >
            {t.label}
          </Tabs.Trigger>
        ))}
      </Tabs.List>
      {tabs.map((t) => (
        <Tabs.Content key={t.id} value={t.id} className="min-h-0 flex-1 overflow-y-auto px-6 pt-5 pb-6 outline-none">
          {t.content}
        </Tabs.Content>
      ))}
    </Tabs.Root>
  );
}

function Slider({ info, value, onChange }: { info: SliderInfo; value: number; onChange: (value: number) => void }) {
  const id = useId();
  const shown = (info.show ?? whole)(value);
  return (
    <div>
      <div className="flex items-baseline justify-between gap-3 text-sm">
        <label htmlFor={id} className="font-medium">
          {info.label} <span className="font-normal text-muted-foreground">({info.term})</span>
        </label>
        <output htmlFor={id} className="shrink-0 tabular-nums">{shown}</output>
      </div>
      <input
        id={id}
        type="range"
        min={info.min}
        max={info.max}
        step={info.step}
        value={value}
        aria-valuetext={shown}
        aria-describedby={`${id}-hint`}
        onChange={(e) => onChange(Number(e.target.value))}
        className="my-1.5 h-6 w-full cursor-pointer accent-foreground"
      />
      <p id={`${id}-hint`} className="text-xs leading-5 text-muted-foreground">{info.hint}</p>
    </div>
  );
}

function Answers({ settings }: { settings: Settings }) {
  const [tuning, setTuning] = useState(settings.tuning);
  const [saved, setSaved] = useState(true);
  const waiting = useRef<{ timer: number; run: () => void }>(null);
  const isDefault = (Object.keys(tuning) as (keyof Tuning)[]).every((k) => tuning[k] === settings.defaults[k]);

  // Closing the window right after a change must not lose it
  useEffect(() => () => waiting.current?.run(), []);

  const change = (next: Tuning, store: () => Promise<unknown>, delay: number) => {
    setTuning(next);
    setSaved(false);
    clearTimeout(waiting.current?.timer);
    const run = () => {
      clearTimeout(waiting.current?.timer);
      waiting.current = null;
      settings.tuning = next; // shown when this tab is opened again
      store().then(() => setSaved(!waiting.current), (e) => toast.error("Chưa lưu được cài đặt", { description: messageOf(e) }));
    };
    waiting.current = { timer: window.setTimeout(run, delay), run };
  };
  const slider = (info: SliderInfo) => (
    <Slider
      key={info.key}
      info={info}
      value={tuning[info.key]}
      onChange={(value) => {
        const next = { ...tuning, [info.key]: value };
        change(next, () => putJson("/api/settings", next), 400);
      }}
    />
  );
  return (
    <div className="space-y-6">
      {MAIN.map(slider)}
      <div className="space-y-5 border-t pt-5">
        <Switch
          label="Tự thu gọn cuộc trò chuyện" on={tuning.auto_compact}
          hint="Khi cuộc trò chuyện dài, phần cũ được tóm tắt để câu trả lời nhanh và đúng hơn. Bạn vẫn đọc lại được mọi tin nhắn."
          onChange={(on) => {
            const next = { ...tuning, auto_compact: on };
            change(next, () => putJson("/api/settings", next), 0);
          }}
        />
        {tuning.auto_compact && slider(COMPACT)}
      </div>
      <details className="border-t pt-4">
        <summary className="text-sm font-medium outline-none focus-visible:ring-2 focus-visible:ring-ring">Nâng cao</summary>
        <div className="mt-5 space-y-6">{ADVANCED.map(slider)}</div>
      </details>
      <div className="flex min-h-9 items-center justify-between gap-4 border-t pt-4 text-sm text-muted-foreground">
        <p role="status">{saved ? "Áp dụng từ câu hỏi tiếp theo, chỉ cho riêng bạn." : "Đang lưu…"}</p>
        <Button
          variant="outline" size="sm" className="rounded-full text-foreground" disabled={isDefault}
          onClick={() => change(settings.defaults, () => api("/api/settings", { method: "DELETE" }), 0)}
        >
          Về mặc định
        </Button>
      </div>
      {settings.model && <dl className="border-t pt-4 text-sm"><Row term="Mô hình">{settings.model.replace(/:latest$/, "")}</Row></dl>}
    </div>
  );
}

const AMOUNTS: { key: keyof Amounts; label: string; unit: string }[] = [
  { key: "questions", label: "Câu hỏi hôm nay", unit: "câu" },
  { key: "uploads", label: "File thêm hôm nay", unit: "file" },
  { key: "storage_mb", label: "Dung lượng tài liệu", unit: "MB" },
];

function UsageTab() {
  const usage = useStore((s) => s.usage);
  useEffect(() => void loadUsage(), []);
  if (!usage) return <SkeletonLines label="Đang xem mức sử dụng" className="w-full" />;
  const { used, limits, people, guest_limits } = usage;
  const limited = AMOUNTS.some(({ key }) => limits[key] !== null);
  return (
    <div className="space-y-6">
      {AMOUNTS.map(({ key, label, unit }) => {
        const most = limits[key];
        const part = most === null ? 0 : Math.min(used[key] / most, 1);
        return (
          <div key={key} className="text-sm">
            <div className="flex justify-between gap-4">
              <span className="font-medium">{label}</span>
              <span className="tabular-nums">{used[key].toLocaleString("vi")}{most !== null && ` / ${whole(most)}`} {unit}</span>
            </div>
            {most !== null && (
              <div role="progressbar" aria-label={label} aria-valuenow={Math.round(part * 100)} className="mt-2.5 h-1.5 overflow-hidden rounded-full bg-foreground/10">
                <div className={cn("h-full rounded-full", part >= 0.9 ? "bg-destructive" : "bg-foreground")} style={{ width: `${part * 100}%` }} />
              </div>
            )}
          </div>
        );
      })}
      <p className="border-t pt-4 text-sm leading-6 text-muted-foreground">
        {limited ? "Số câu hỏi và số file" : "Bạn là chủ máy nên không bị giới hạn. Số đếm"} đặt lại lúc {resetTime(usage)}, còn {timeLeft(usage)}.
      </p>
      {!!people?.length && (
        <section className="border-t pt-4">
          <h3 className="mb-2 text-sm font-medium">Người bạn mời</h3>
          <table className="w-full text-sm tabular-nums">
            <thead className="text-xs text-muted-foreground">
              <tr>{["Tên", "Câu hỏi", "File", "MB"].map((h, i) => <th key={h} scope="col" className={cn("py-1.5 font-normal", i ? "text-right" : "text-left")}>{h}</th>)}</tr>
            </thead>
            <tbody>
              {people.map((p) => (
                <tr key={p.name} className="border-t">
                  <th scope="row" className="max-w-32 truncate py-2 text-left font-normal">{p.name}</th>
                  {AMOUNTS.map(({ key }) => (
                    <td key={key} className="py-2 text-right">
                      {p[key].toLocaleString("vi")}{guest_limits?.[key] != null && <span className="text-muted-foreground">/{whole(guest_limits[key])}</span>}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
    </div>
  );
}

function Switch({ label, hint, on, onChange }: { label: string; hint: string; on: boolean; onChange: (on: boolean) => void }) {
  const id = useId();
  return (
    <div className="flex items-center justify-between gap-4">
      <div>
        <h3 id={id} className="text-sm font-medium">{label}</h3>
        <p id={`${id}-hint`} className="text-xs leading-5 text-muted-foreground">{hint}</p>
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={on}
        aria-labelledby={id}
        aria-describedby={`${id}-hint`}
        onClick={() => onChange(!on)}
        className={cn("h-6 w-10 shrink-0 rounded-full p-0.5 outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2", on ? "bg-foreground" : "bg-input")}
      >
        <span className={cn("block size-5 rounded-full bg-background transition-transform", on && "translate-x-4")} />
      </button>
    </div>
  );
}

const Row = ({ term, children }: { term: string; children: ReactNode }) => (
  <div className="flex justify-between gap-4">
    <dt className="shrink-0 text-muted-foreground">{term}</dt>
    <dd className="min-w-0 text-right break-words tabular-nums">{children}</dd>
  </div>
);

const LIMITS: { key: keyof Limits; label: string; unit: string }[] = [
  { key: "questions", label: "Câu hỏi mỗi ngày", unit: "câu" },
  { key: "uploads", label: "File thêm mỗi ngày", unit: "file" },
  { key: "storage_mb", label: "Dung lượng tài liệu", unit: "MB" },
];

function People({ first }: { first: Limits }) {
  const [limits, setLimits] = useState(first);
  const save = async (key: keyof Limits, text: string) => {
    const value = text.trim() ? Math.max(1, Math.round(Number(text))) : null;
    if (value === limits[key]) return;
    const next = { ...limits, [key]: value };
    try {
      await putJson("/api/limits", next);
      Object.assign(first, next);
      setLimits(next);
      toast.success("Đã lưu giới hạn");
    } catch (e) {
      toast.error("Chưa lưu được giới hạn", { description: messageOf(e) });
    }
  };
  return (
    <div className="space-y-5">
      <p className="text-sm leading-6 text-muted-foreground">
        Áp dụng cho từng người bạn mời. Bạn là chủ máy nên không bị giới hạn. Để trống nghĩa là không giới hạn.
      </p>
      {LIMITS.map(({ key, label, unit }) => (
        <label key={key} className="flex items-center justify-between gap-4 text-sm">
          <span className="font-medium">{label}</span>
          <span className="flex items-center gap-2">
            <input
              key={String(limits[key])}
              type="number"
              min={1}
              inputMode="numeric"
              defaultValue={limits[key] ?? ""}
              placeholder="Không"
              onBlur={(e) => void save(key, e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
              className="h-10 w-28 rounded-lg border border-input bg-card px-3 text-right text-base tabular-nums outline-none focus-visible:border-muted-foreground focus-visible:ring-2 focus-visible:ring-ring sm:text-sm"
            />
            <span className="w-8 text-muted-foreground">{unit}</span>
          </span>
        </label>
      ))}
      <p className="border-t pt-4 text-xs leading-5 text-muted-foreground">
        Để thêm người hoặc đặt lại mật khẩu, bấm đúp Manage Accounts.bat trong thư mục HedgeDoc.
      </p>
    </div>
  );
}

function Computer({ first }: { first: NonNullable<Settings["computer"]> }) {
  const [backup, setBackup] = useState(first.backup);
  const [autostart, setAutostart] = useState(first.autostart);
  const [busy, setBusy] = useState(false);
  const backUp = async () => {
    setBusy(true);
    try {
      const next = await (await postJson("/api/backup", {})).json();
      first.backup = next;
      setBackup(next);
      toast.success("Đã sao lưu");
    } catch (e) {
      toast.error("Chưa sao lưu được", { description: messageOf(e) });
    }
    setBusy(false);
  };
  const toggle = async () => {
    try {
      const { on } = await (await putJson("/api/autostart", { on: !autostart })).json();
      first.autostart = on;
      setAutostart(on);
    } catch (e) {
      toast.error("Chưa đổi được", { description: messageOf(e) });
    }
  };
  return (
    <div className="space-y-6">
      <section className="space-y-3">
        <div className="flex items-center justify-between gap-4">
          <h3 className="text-sm font-medium">Sao lưu mỗi ngày</h3>
          <Button variant="outline" size="sm" className="rounded-full" disabled={busy} onClick={backUp}>
            {busy && <Spinner label="Đang sao lưu" className="[&_svg]:size-4" />} Sao lưu ngay
          </Button>
        </div>
        {backup.error && <p role="alert" className="text-sm leading-6 text-destructive">Lần gần nhất chưa sao lưu được: {backup.error}</p>}
        <dl className="space-y-2 text-sm">
          <Row term="Bản mới nhất">
            {backup.last
              ? `${new Date(backup.last.time * 1000).toLocaleString("vi", { dateStyle: "short", timeStyle: "short" })}, ${backup.last.size_mb.toLocaleString("vi")} MB`
              : "Chưa có"}
          </Row>
          <Row term="Thư mục">{backup.folder}</Row>
        </dl>
        <p className="text-xs leading-5 text-muted-foreground">
          Gồm tài liệu, tài khoản và lịch sử của mọi người. Để lấy lại, đóng HedgeDoc rồi bấm đúp Restore Backup.bat.
        </p>
      </section>
      {autostart !== null && (
        <section className="border-t pt-5">
          <Switch label="Tự mở khi đăng nhập Windows" hint="HedgeDoc chạy trong một cửa sổ thu nhỏ. Đóng cửa sổ đó là tắt." on={autostart} onChange={toggle} />
        </section>
      )}
    </div>
  );
}

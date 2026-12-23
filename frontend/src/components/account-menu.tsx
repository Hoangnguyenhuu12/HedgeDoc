import { GaugeIcon, KeyRoundIcon, LifeBuoyIcon, LogOutIcon, MonitorIcon, MoonIcon, Settings2Icon, SunIcon } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { Tip } from "@/components/tip";
import { DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator } from "@/components/ui/dropdown-menu";
import { messageOf } from "@/lib/api";
import { loadUsage, signOut, useStore, type Open } from "@/lib/store";
import { savedTheme, setTheme, type Theme } from "@/lib/theme";
import { partUsed, resetTime, timeLeft } from "@/lib/usage";
import { cn } from "@/lib/utils";

const show = (open: Open) => useStore.setState({ open });
const THEMES = [
  { value: "light", label: "Sáng", Icon: SunIcon },
  { value: "dark", label: "Tối", Icon: MoonIcon },
  { value: "system", label: "Theo máy", Icon: MonitorIcon },
] as const;

export function AccountMenuContent() {
  const user = useStore((s) => s.user);
  const usage = useStore((s) => s.usage);
  const part = usage && partUsed(usage);
  return (
    <DropdownMenuContent align="start" side="top" sideOffset={8} className="w-66 rounded-xl p-1.5">
      <DropdownMenuItem onSelect={() => show({ what: "settings", tab: "answers" })}><Settings2Icon /> Cài đặt</DropdownMenuItem>
      <DropdownMenuItem onSelect={() => show({ what: "settings", tab: "usage" })}>
        <GaugeIcon /> Mức sử dụng
        {usage && (
          <span className="ml-auto text-xs text-muted-foreground tabular-nums">
            {part === null ? `${usage.used.questions.toLocaleString("vi")} câu hôm nay` : `${Math.round(part * 100)}%, đặt lại ${resetTime(usage)}`}
          </span>
        )}
      </DropdownMenuItem>
      <ThemeChoice />
      {user?.name && (
        <>
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={() => show({ what: "password" })}><KeyRoundIcon /> Đổi mật khẩu</DropdownMenuItem>
          {!user.owner && <DropdownMenuItem onSelect={() => show({ what: "recovery" })}><LifeBuoyIcon /> Mã khôi phục</DropdownMenuItem>}
          <DropdownMenuItem onSelect={() => signOut().catch((e) => toast.error(messageOf(e)))}><LogOutIcon /> Đăng xuất</DropdownMenuItem>
        </>
      )}
    </DropdownMenuContent>
  );
}

/** Three menu items side by side; choosing one leaves the menu open to compare. */
function ThemeChoice() {
  const [theme, setChosen] = useState(savedTheme);
  return (
    <div role="group" aria-label="Nền" className="my-1 flex gap-1 rounded-lg bg-muted p-1">
      {THEMES.map(({ value, label, Icon }) => (
        <DropdownMenuItem
          key={value}
          role="menuitemradio"
          aria-checked={theme === value}
          onSelect={(e) => { e.preventDefault(); setTheme(value); setChosen(value as Theme); }}
          className={cn("min-h-8 flex-1 justify-center gap-1.5 rounded-md px-1.5 py-1 text-xs whitespace-nowrap", theme === value && "bg-background shadow-xs")}
        >
          <Icon className="size-3.5!" /> {label}
        </DropdownMenuItem>
      ))}
    </div>
  );
}

const LENGTH = 2 * Math.PI * 8;

export function UsageRing() {
  const usage = useStore((s) => s.usage);
  if (!usage) return null;
  const part = partUsed(usage);
  const label =
    part === null
      ? `Đã hỏi ${usage.used.questions.toLocaleString("vi")} câu hôm nay, không giới hạn`
      : `Đã hỏi ${usage.used.questions.toLocaleString("vi")}/${usage.limits.questions!.toLocaleString("vi")} câu, đặt lại sau ${timeLeft(usage)}`;
  return (
    <Tip label={label}>
      <button
        type="button"
        aria-label={`Mức sử dụng: ${label}`}
        onClick={() => { void loadUsage(); show({ what: "settings", tab: "usage" }); }}
        className="grid size-10 shrink-0 place-items-center rounded-xl outline-none transition-colors hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring"
      >
        <svg viewBox="0 0 20 20" className="size-5 -rotate-90" fill="none" strokeWidth="2.5" aria-hidden>
          <circle cx="10" cy="10" r="8" className="stroke-foreground/15" />
          {!!part && (
            <circle
              cx="10" cy="10" r="8" strokeLinecap="round" strokeDasharray={`${part * LENGTH} ${LENGTH}`}
              className={part >= 0.9 ? "stroke-destructive" : "stroke-foreground"}
            />
          )}
        </svg>
      </button>
    </Tip>
  );
}

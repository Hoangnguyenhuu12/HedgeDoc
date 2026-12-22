import { FileSpreadsheetIcon, FileTextIcon, ImageIcon } from "lucide-react";
import type { Doc } from "@/lib/api";

export function DocIcon({ kind, className }: { kind: Doc["kind"]; className?: string }) {
  const Icon = { excel: FileSpreadsheetIcon, image: ImageIcon, pdf: FileTextIcon, word: FileTextIcon, other: FileTextIcon }[kind];
  return <Icon className={className} aria-hidden />;
}

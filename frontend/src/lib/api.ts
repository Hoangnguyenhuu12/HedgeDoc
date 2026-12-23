export type Role = "viewer" | "editor";
/** What someone may do with a document that is not theirs */
export const ROLES: Record<Role, { label: string; hint: string }> = {
  viewer: { label: "Người xem", hint: "Hỏi, mở và tải tài liệu" },
  editor: { label: "Người chỉnh sửa", hint: "Thêm quyền thay bằng bản mới" },
};

export type Doc = {
  name: string;
  title: string;
  kind: "pdf" | "word" | "excel" | "image" | "other";
  has_original: boolean;
  has_pages: boolean;
  /** For a document of someone else: which share gives access to it. Missing in older conversations. */
  share?: string | null;
  role?: "owner" | Role;
  /** Whose document it is, if it is someone else's. */
  host?: string | null;
  /** Someone besides its owner can use it. */
  is_shared?: boolean;
};

/** Enough to tell two documents apart: other people may use the same name. */
export type DocRef = Pick<Doc, "name" | "share">;
export const docKey = (doc: DocRef) => `${doc.share ?? "own"}/${doc.name}`;

/** A place in a document that an answer draws on. */
export type Source = Doc & { page: number; location: string; texts: string[] };

export type IngestEvent =
  | { type: "progress"; text: string; part: number }
  | { type: "done"; document: Doc; notice: string | null }
  | { type: "error"; text: string };

export type ChatEvent =
  | { type: "compacting" }
  | { type: "compacted"; summary: string; kept: number }
  | { type: "started" }
  | { type: "token"; text: string }
  | { type: "done"; sources: Source[]; followups: string[] }
  | { type: "error"; text: string };

export type User = { id: string; /** Empty while HedgeDoc has no accounts */ name: string; owner: boolean; must_change: boolean; /** The password was reset: only the recovery code opens the documents */ needs_recovery: boolean };

export type Amounts = { questions: number; uploads: number; storage_mb: number };
export type Limits = { [K in keyof Amounts]: number | null };
export type Usage = {
  used: Amounts;
  limits: Limits;
  /** When the daily counts start again, in seconds */
  resets: number;
  /** For the owner of the computer: everyone else */
  people: ({ name: string } & Amounts)[] | null;
  guest_limits: Limits | null;
};

const OFFLINE = ["localhost", "127.0.0.1"].includes(location.hostname)
  ? "HedgeDoc đã tắt. Hãy mở lại HedgeDoc rồi thử lại."
  : "Không kết nối được. Máy chạy HedgeDoc có thể đang tắt.";

/** What to do when the server no longer knows this session; set by the store. */
export const session = { onEnd: () => {} };

export const isAbort = (error: unknown) => error instanceof DOMException && error.name === "AbortError";
export const messageOf = (error: unknown) => (error instanceof Error ? error.message : String(error));
export const docUrl = (doc: DocRef, rest = "") =>
  `/api/documents/${encodeURIComponent(doc.name)}${rest}${doc.share ? `?share=${encodeURIComponent(doc.share)}` : ""}`;

export async function api(path: string, options?: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(path, options);
  } catch (error) {
    throw isAbort(error) ? error : new Error(OFFLINE);
  }
  if (!response.ok) {
    if (response.status === 401) session.onEnd();
    const { detail } = await response.json().catch(() => ({ detail: null }));
    throw new Error(typeof detail === "string" ? detail : "Có lỗi khi xử lý. Bạn thử lại nhé.");
  }
  return response;
}

export const postJson = (path: string, body: unknown, signal?: AbortSignal, method = "POST") =>
  api(path, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal });

export const putJson = (path: string, body: unknown) => postJson(path, body, undefined, "PUT");

/** Events of a streaming response, one JSON object per line. */
export async function* events<T>(response: Response): AsyncGenerator<T> {
  const reader = response.body!.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    let chunk;
    try {
      chunk = await reader.read();
    } catch (error) {
      throw isAbort(error) ? error : new Error(OFFLINE);
    }
    if (chunk.done) return;
    buffer += decoder.decode(chunk.value, { stream: true });
    const lines = buffer.split("\n");
    buffer = lines.pop()!;
    for (const line of lines) if (line) yield JSON.parse(line) as T;
  }
}

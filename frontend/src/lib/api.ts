export type Doc = {
  name: string;
  title: string;
  kind: "pdf" | "word" | "excel" | "image" | "other";
  has_original: boolean;
  has_pages: boolean;
  /** In the library everyone can ask, not in the reader's own store. Missing in older conversations. */
  shared?: boolean;
};

/** Enough to tell two documents apart: a name can be used once in each of the two places. */
export type DocRef = Pick<Doc, "name" | "shared">;
export const docKey = (doc: DocRef) => `${doc.shared ? "shared" : "own"}/${doc.name}`;

/** A place in a document that an answer draws on. */
export type Source = Doc & { page: number; location: string; texts: string[] };

export type IngestEvent =
  | { type: "progress"; text: string; part: number }
  | { type: "done"; document: Doc; notice: string | null }
  | { type: "error"; text: string };

export type ChatEvent =
  | { type: "started" }
  | { type: "token"; text: string }
  | { type: "done"; sources: Source[]; followups: string[] }
  | { type: "error"; text: string };

export type User = { id: string; /** Empty while HedgeDoc has no accounts */ name: string; owner: boolean; must_change: boolean };

const OFFLINE = ["localhost", "127.0.0.1"].includes(location.hostname)
  ? "HedgeDoc đã tắt. Hãy mở lại HedgeDoc rồi thử lại."
  : "Không kết nối được. Máy chạy HedgeDoc có thể đang tắt.";

/** What to do when the server no longer knows this session; set by the store. */
export const session = { onEnd: () => {} };

export const isAbort = (error: unknown) => error instanceof DOMException && error.name === "AbortError";
export const messageOf = (error: unknown) => (error instanceof Error ? error.message : String(error));
export const docUrl = (doc: DocRef, rest = "") =>
  `/api/documents/${encodeURIComponent(doc.name)}${rest}${doc.shared ? "?shared=true" : ""}`;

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

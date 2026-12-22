export type Doc = {
  name: string;
  title: string;
  kind: "pdf" | "word" | "excel" | "image" | "other";
  has_original: boolean;
  has_pages: boolean;
};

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

const OFFLINE = "HedgeDoc đã tắt. Hãy mở lại HedgeDoc rồi thử lại.";

export const isAbort = (error: unknown) => error instanceof DOMException && error.name === "AbortError";
export const messageOf = (error: unknown) => (error instanceof Error ? error.message : String(error));
export const docUrl = (name: string, rest = "") => `/api/documents/${encodeURIComponent(name)}${rest}`;

export async function api(path: string, options?: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(path, options);
  } catch (error) {
    throw isAbort(error) ? error : new Error(OFFLINE);
  }
  if (!response.ok) {
    const { detail } = await response.json().catch(() => ({ detail: null }));
    throw new Error(typeof detail === "string" ? detail : "Có lỗi khi xử lý. Bạn thử lại nhé.");
  }
  return response;
}

export const postJson = (path: string, body: unknown, signal?: AbortSignal) =>
  api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal });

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

import { toast } from "sonner";
import { create } from "zustand";
import { api, docKey, docUrl, events, isAbort, messageOf, postJson, putJson, session } from "./api";
import type { ChatEvent, Doc, DocRef, IngestEvent, Source, Usage, User } from "./api";

export type Message = {
  id: string;
  role: "user" | "assistant";
  content: string;
  state: "active" | "done" | "stopped" | "failed";
  /** True once the passages are found and the model is writing. */
  writing?: boolean;
  compacting?: boolean;
  error?: string;
  sources?: Source[];
  followups?: string[];
  /** Questions only: the one document they were limited to. */
  document?: string;
  share?: string | null;
  scopeTitle?: string;
  /** Questions only: what the model remembers of the turns before the last `kept` ones, once they were too long. */
  summary?: string;
  kept?: number;
};

/** The server keeps them, so they follow the account. The messages are fetched when one is opened. */
export type Conversation = { id: string; title: string; updated: number; messages?: Message[] };

export type Upload = { id: string; file: File; state: "waiting" | "active" | "finished" | "failed"; text: string; /** A new version of this document of someone else */ share?: string | null };

/** The window that is open over the page. */
export type Open = { what: "settings"; tab: string } | { what: "password" } | { what: "recovery" } | { what: "sharing"; doc: Doc };

export type Panel = { doc: Doc; source?: Source };

type State = {
  /** undefined until the server has answered, null when signed out */
  user: User | null | undefined;
  conversations: Conversation[];
  /** null while a new conversation has no question yet */
  currentId: string | null;
  documents: Doc[] | null;
  uploads: Upload[];
  /** Key of the one document to search in */
  scope: string | null;
  panel: Panel | null;
  problem: string | null;
  local: boolean;
  open: Open | null;
  /** A recovery code that was just made and is shown until the person says they have kept it */
  recovery: string | null;
  usage: Usage | null;
};

const SESSION = "hedgedoc.session";
/** People who share a browser are kept apart. The owner keeps the names used before accounts. */
export const storageKey = (what: "conversations" | "draft") => {
  const user = get().user;
  return user && !user.owner ? `hedgedoc.${what}.${user.id}` : `hedgedoc.${what}`;
};
const INTERRUPTED = "Câu trả lời bị ngắt giữa chừng.";
const newId = () => crypto.randomUUID();
const titleOf = (question: string) => question.replace(/\s+/g, " ").trim().slice(0, 80);

/** Conversations that this browser kept itself, before the server did. */
function oldConversations(): (Conversation & { messages: Message[] })[] {
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey("conversations")) ?? "null");
    if (saved) return saved;
    // The interface before that one kept a single conversation
    const old = JSON.parse(localStorage.getItem("hedgedoc.messages") ?? "null") as (Message & { scope?: string })[] | null;
    if (!old?.length || !get().user?.owner) return [];
    const messages = old.map((m) => ({ ...m, id: newId(), state: m.state ?? "done", scopeTitle: m.scope }));
    return [{ id: newId(), title: titleOf(old[0].content), updated: Date.now(), messages }];
  } catch {
    return [];
  }
}

export const useStore = create<State>(() => ({
  user: undefined,
  conversations: [],
  currentId: null,
  documents: null,
  uploads: [],
  scope: null,
  panel: null,
  problem: null,
  local: false,
  open: null,
  recovery: null,
  usage: null,
}));

const { getState: get, setState: set } = useStore;

const conversationUrl = (id: string) => `/api/conversations/${id}`;
let saving = 0;

async function save(id: string) {
  const found = get().conversations.find((c) => c.id === id);
  if (!found?.messages) return;
  const { title, updated, messages } = found;
  saving++;
  try {
    await putJson(conversationUrl(id), { title, updated, messages });
  } catch (error) {
    toast.error("Chưa lưu được cuộc trò chuyện", { id: "save", description: messageOf(error) });
  }
  saving--;
}

async function loadConversations() {
  if (running.size || saving) return; // what is here is newer
  try {
    const list: Conversation[] = await (await api("/api/conversations")).json();
    const known = new Map(get().conversations.map((c) => [c.id, c]));
    if (running.size || saving) return;
    set(({ currentId }) => ({
      conversations: list.map((c) => (known.get(c.id)?.updated === c.updated ? known.get(c.id)! : c)),
      currentId: list.some((c) => c.id === currentId) ? currentId : null,
    }));
    void loadMessages(get().currentId);
  } catch (error) {
    set({ problem: messageOf(error) });
  }
}

async function loadMessages(id: string | null) {
  const found = get().conversations.find((c) => c.id === id);
  if (!found || found.messages) return;
  try {
    const messages: Message[] = await (await api(conversationUrl(found.id))).json();
    // Saved while an answer was being written, by a page that was closed since
    for (const m of messages) if (m.state === "active") Object.assign(m, { state: "failed", error: INTERRUPTED });
    patchConversation(found.id, (c) => ({ ...c, messages: c.messages ?? messages }));
  } catch (error) {
    toast.error("Chưa mở được cuộc trò chuyện", { description: messageOf(error) });
    if (get().currentId === id) set({ currentId: null });
  }
}

/** Hands over to the server what this browser kept; removed here only once all of it is there. */
async function moveOldConversations() {
  const old = oldConversations();
  if (!old.length) return;
  try {
    const known = new Set(((await (await api("/api/conversations")).json()) as Conversation[]).map((c) => c.id));
    for (const { id, title, updated, messages } of old)
      if (!known.has(id)) await putJson(conversationUrl(id), { title: title.slice(0, 200), updated, messages });
    localStorage.removeItem(storageKey("conversations"));
    localStorage.removeItem("hedgedoc.messages");
  } catch (error) {
    console.warn("Old conversations stay in this browser for now:", error);
  }
}

// Another device may have been used meanwhile
addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && get().user && !get().user!.must_change) void loadConversations();
});

// ------------------------------------------------------------- account
/** Finds out who is signed in and opens their documents and history. */
export async function start() {
  try {
    const { user }: { user: User | null } = await (await api("/api/me")).json();
    set({ user, problem: null });
    if (!user || user.must_change) return;
    void checkStatus();
    void loadUsage();
    void loadDocuments().then(openLink);
    await moveOldConversations();
    await loadConversations();
  } catch (error) {
    set({ problem: messageOf(error) });
  }
}

export async function signIn(name: string, password: string) {
  const { recovery } = await (await postJson("/api/login", { name, password })).json();
  set({ recovery });
  localStorage.setItem(SESSION, String(Date.now()));
  await start();
}

export async function signOut() {
  await postJson("/api/logout", {});
  localStorage.setItem(SESSION, String(Date.now()));
  location.reload(); // leaves nothing of this account in memory
}

/** After a reset also the recovery code, or "start over" without what was there. */
export async function changePassword(current: string, next: string, reset: { recovery?: string; start_over?: boolean } = {}) {
  const first = get().user?.must_change;
  const { recovery } = await (await postJson("/api/password", { current, new: next, ...reset })).json();
  set({ recovery });
  if (first) await start();
}

export async function newRecoveryCode(password: string): Promise<string> {
  return (await (await postJson("/api/recovery", { password })).json()).recovery;
}

// The session ran out or was ended elsewhere
session.onEnd = () => {
  if (get().user) location.reload();
};

// -------------------------------------------------------------- status
export async function loadUsage() {
  try {
    set({ usage: await (await api("/api/usage")).json() });
  } catch {
    // only a number at the side; what matters says so itself
  }
}

export async function checkStatus(): Promise<boolean> {
  try {
    const { problem, local } = await (await api("/api/status")).json();
    set({ problem, local });
    return !problem;
  } catch (error) {
    set({ problem: messageOf(error) });
    return false;
  }
}

export async function loadDocuments() {
  try {
    const documents: Doc[] = await (await api("/api/documents")).json();
    set((s) => ({ documents, scope: documents.some((d) => docKey(d) === s.scope) ? s.scope : null }));
  } catch (error) {
    set({ problem: messageOf(error) });
  }
}

// ----------------------------------------------------------- documents
/** The document as it is now: its rights may have changed since an answer named it. */
export function currentDoc<T extends DocRef>(ref: T): Doc | T {
  return get().documents?.find((d) => docKey(d) === docKey(ref)) ?? ref;
}

export const scopeDoc = (s: State) => s.documents?.find((d) => docKey(d) === s.scope);

/** Follows a link to a shared document, also when the person had to sign in first. */
async function openLink() {
  const id = new URLSearchParams(location.search).get("doc");
  if (!id) return;
  const key = location.hash.slice(1); // opens an encrypted document
  history.replaceState(null, "", location.pathname);
  try {
    const doc: Doc = await (await postJson(`/api/shares/${encodeURIComponent(id)}`, { key })).json();
    await loadDocuments();
    set({ panel: { doc: currentDoc(doc) as Doc } });
  } catch (error) {
    toast.error("Không mở được tài liệu", { description: messageOf(error) });
  }
}

/** Takes someone else's document off one's own list. */
export async function leaveDocument(doc: Doc) {
  await api(`/api/shares/${encodeURIComponent(doc.share!)}`, { method: "DELETE" });
  await loadDocuments();
  const still = get().documents?.some((d) => docKey(d) === docKey(doc));
  if (still) return void toast("Tài liệu này được chia sẻ với mọi người nên vẫn còn trong danh sách.");
  set((s) => ({ panel: s.panel && docKey(s.panel.doc) === docKey(doc) ? null : s.panel }));
  toast.success(`Đã bỏ ${doc.title} khỏi danh sách`);
}

const patchUpload = (id: string, change: Partial<Upload>) =>
  set((s) => ({ uploads: s.uploads.map((u) => (u.id === id ? { ...u, ...change } : u)) }));

export const dismissUpload = (id: string) => set((s) => ({ uploads: s.uploads.filter((u) => u.id !== id) }));

let uploading = false;
export async function addFiles(files: Iterable<File>, share?: string | null) {
  const added = [...files].map((file): Upload => ({ id: newId(), file, state: "waiting", text: "Đang chờ…", share }));
  if (!added.length) return;
  set((s) => ({ uploads: [...s.uploads, ...added] }));
  if (uploading) return;
  uploading = true;
  let next;
  while ((next = get().uploads.find((u) => u.state === "waiting"))) await upload(next);
  uploading = false;
}

export function retryUpload({ id, file, share }: Upload) {
  dismissUpload(id);
  void addFiles([file], share);
}

/** Puts a file in the place of a document. It takes over the name, so that answers and shares stay with it. */
export function replaceDocument(doc: Doc, file: File) {
  const ending = (name: string) => name.slice(name.lastIndexOf(".")).toLowerCase();
  if (ending(file.name) !== ending(doc.name))
    return void toast.error(`Bản mới phải là file ${ending(doc.name)}`);
  void addFiles([new File([file], doc.name, { type: file.type })], doc.share);
}

async function upload({ id, file, share }: Upload) {
  const replaced = get().documents?.some((d) => docKey(d) === docKey({ name: file.name, share }));
  patchUpload(id, { state: "active", text: "Đang tải lên…" });
  try {
    const body = new FormData();
    body.append("file", file);
    let done = false;
    for await (const event of events<IngestEvent>(await api(`/api/documents${share ? `?share=${encodeURIComponent(share)}` : ""}`, { method: "POST", body }))) {
      if (event.type === "progress") patchUpload(id, { text: event.text });
      else if (event.type === "error") throw new Error(event.text);
      else {
        done = true;
        patchUpload(id, { state: "finished", text: "Xong" });
        // Long enough to see the bar fill
        await new Promise((resolve) => setTimeout(resolve, 500));
        await loadDocuments();
        dismissUpload(id);
        toast.success(`${replaced ? "Đã cập nhật" : "Đã thêm"} ${event.document.title}`, {
          description: event.notice ?? undefined,
        });
      }
    }
    if (!done) throw new Error("Chưa thêm xong file này. Bạn thử lại nhé.");
  } catch (error) {
    patchUpload(id, { state: "failed", text: messageOf(error) });
    toast.error(`Không thêm được ${file.name}`, { description: messageOf(error) });
  }
  void loadUsage();
}

export async function removeDocument(doc: Doc) {
  await api(docUrl(doc), { method: "DELETE" });
  set((s) => ({ panel: s.panel && docKey(s.panel.doc) === docKey(doc) ? null : s.panel }));
  await loadDocuments();
  toast.success(`Đã xóa ${doc.title}`);
}

// ------------------------------------------------------- conversations
const running = new Map<string, AbortController>(); // by conversation

const patchConversation = (id: string, change: (c: Conversation) => Conversation) =>
  set((s) => ({ conversations: s.conversations.map((c) => (c.id === id ? change(c) : c)) }));

export const currentConversation = (s: State) => s.conversations.find((c) => c.id === s.currentId);

export function openConversation(id: string | null) {
  set({ currentId: id, scope: null, panel: null });
  void loadMessages(id);
}

export async function removeConversation(id: string) {
  running.get(id)?.abort();
  await loadMessages(id); // so that it can be brought back
  const { conversations, currentId } = get();
  const index = conversations.findIndex((c) => c.id === id);
  const found = conversations[index];
  if (!found?.messages) return;
  // An answer still being written was just stopped; it must not come back as running
  const removed = {
    ...found,
    messages: found.messages.map((m) => (m.state === "active" ? { ...m, state: "stopped" as const } : m)),
  };
  set({ conversations: conversations.filter((c) => c.id !== id), currentId: currentId === id ? null : currentId });
  saving++;
  const gone = api(conversationUrl(id), { method: "DELETE" })
    .catch((e) => toast.error("Chưa xóa được cuộc trò chuyện", { description: messageOf(e) }))
    .finally(() => saving--);
  toast("Đã xóa cuộc trò chuyện", {
    action: {
      label: "Hoàn tác",
      onClick: async () => {
        set((s) => ({ conversations: s.conversations.toSpliced(index, 0, removed) }));
        await gone;
        void save(id);
      },
    },
  });
}

addEventListener("storage", (e) => {
  if (e.key === SESSION) location.reload(); // signed in or out in another tab
});

export function stop() {
  const { currentId } = get();
  if (currentId) running.get(currentId)?.abort();
}

export async function ask(question: string, document: Doc | null = scopeDoc(get()) ?? null) {
  question = question.trim();
  const { currentId, conversations } = get();
  if (!question || (currentId && running.has(currentId))) return;

  const existing = conversations.find((c) => c.id === currentId);
  if (existing && !existing.messages) return; // still being opened
  const earlier = existing?.messages ?? [];
  const conversation = existing ?? { id: newId(), title: titleOf(question), updated: 0 };
  const id = conversation.id;
  const turns = earlier.filter((m) => m.content && m.state !== "failed");
  // What was summarised before is sent as that summary
  const from = turns.findLastIndex((m) => m.summary);
  const summary = turns[from]?.summary ?? "";
  const history = turns
    .slice(from < 0 ? 0 : Math.max(0, from - turns[from].kept!))
    .slice(-50)
    .map(({ role, content }) => ({ role, content }));
  const asked: Message = {
    id: newId(), role: "user", content: question, state: "done",
    document: document?.name, share: document?.share, scopeTitle: document?.title,
  };
  const reply: Message = { id: newId(), role: "assistant", content: "", state: "active" };
  set({
    currentId: id,
    // The conversation in use comes first
    conversations: [
      { ...conversation, updated: Date.now(), messages: [...earlier, asked, reply] },
      ...conversations.filter((c) => c.id !== id),
    ],
  });
  void save(id);

  const patch = (message: Message, change: Partial<Message>) =>
    patchConversation(id, (c) => ({ ...c, messages: c.messages?.map((m) => (m.id === message.id ? { ...m, ...change } : m)) }));
  const patchReply = (change: Partial<Message>) => patch(reply, change);
  const controller = new AbortController();
  running.set(id, controller);
  let content = "";
  let frame = 0;
  // Tokens can come faster than the screen refreshes
  const show = () => (frame ||= requestAnimationFrame(() => { frame = 0; patchReply({ content }); }));
  let outcome: Partial<Message>;
  try {
    let done: Partial<Message> | null = null;
    const response = await postJson("/api/chat", { question, history, summary, document: document?.name ?? null, share: document?.share ?? null }, controller.signal);
    for await (const event of events<ChatEvent>(response)) {
      if (event.type === "compacting") patchReply({ compacting: true });
      else if (event.type === "compacted") {
        patch(asked, { summary: event.summary, kept: event.kept });
        patchReply({ compacting: false });
      } else if (event.type === "started") patchReply({ writing: true, compacting: false });
      else if (event.type === "token") { content += event.text; show(); }
      else if (event.type === "error") throw new Error(event.text);
      else done = { state: "done", sources: event.sources, followups: event.followups };
    }
    if (!done) throw new Error(INTERRUPTED);
    if (!content.trim()) throw new Error("Chưa có câu trả lời cho câu này. Bạn thử hỏi theo cách khác nhé.");
    outcome = done;
  } catch (error) {
    outcome = isAbort(error) ? { state: "stopped" } : { state: "failed", error: messageOf(error) };
  }
  cancelAnimationFrame(frame);
  running.delete(id);
  patchReply({ ...outcome, content });
  void loadUsage();
  await save(id);
}

/** The document a question was limited to; one deleted since is refused by the server. */
const documentOf = ({ document, share, scopeTitle }: Message) =>
  document ? (currentDoc({ name: document, share, title: scopeTitle ?? document }) as Doc) : null;

/** Asks a suggested question in the document that the answer before it came from. */
export function askFollowUp(question: string) {
  const last = currentConversation(get())?.messages?.findLast((m) => m.role === "user");
  void ask(question, last?.document ? documentOf(last) : undefined);
}

/** Asks the last question of the open conversation again. */
export function askAgain() {
  const conversation = currentConversation(get());
  const question = conversation?.messages?.findLast((m) => m.role === "user");
  if (!conversation || !question || running.has(conversation.id)) return;
  patchConversation(conversation.id, (c) => ({ ...c, messages: c.messages?.slice(0, c.messages.indexOf(question)) }));
  void ask(question.content, documentOf(question));
}

import { toast } from "sonner";
import { create } from "zustand";
import { api, docUrl, events, isAbort, messageOf, postJson, session } from "./api";
import type { ChatEvent, Doc, IngestEvent, Source, User } from "./api";

export type Message = {
  id: string;
  role: "user" | "assistant";
  content: string;
  state: "active" | "done" | "stopped" | "failed";
  /** True once the passages are found and the model is writing. */
  writing?: boolean;
  error?: string;
  sources?: Source[];
  followups?: string[];
  /** Questions only: the one document they were limited to. */
  document?: string;
  scopeTitle?: string;
};

export type Conversation = { id: string; title: string; updated: number; messages: Message[] };

export type Upload = { id: string; file: File; state: "waiting" | "active" | "finished" | "failed"; text: string };

export type Panel = { doc: Doc; source?: Source };

type State = {
  /** undefined until the server has answered, null when signed out */
  user: User | null | undefined;
  conversations: Conversation[];
  /** null while a new conversation has no question yet */
  currentId: string | null;
  documents: Doc[] | null;
  uploads: Upload[];
  scope: string | null;
  panel: Panel | null;
  problem: string | null;
  local: boolean;
};

const SESSION = "hedgedoc.session";
/** People who share a browser each have their own history. The owner keeps the names used before accounts. */
export const storageKey = (what: "conversations" | "draft") => {
  const user = get().user;
  return user && !user.owner ? `hedgedoc.${what}.${user.id}` : `hedgedoc.${what}`;
};
const INTERRUPTED = "Câu trả lời bị ngắt giữa chừng.";
const newId = () => crypto.randomUUID();
const titleOf = (question: string) => question.replace(/\s+/g, " ").trim().slice(0, 80);

function loadConversations(): Conversation[] {
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey("conversations")) ?? "null") as Conversation[] | null;
    let list = saved ?? [];
    // The interface before this one kept a single conversation
    const old = JSON.parse(localStorage.getItem("hedgedoc.messages") ?? "null") as (Message & { scope?: string })[] | null;
    if (!saved && old?.length && get().user?.owner) {
      const messages = old.map((m) => ({ ...m, id: newId(), state: m.state ?? "done", scopeTitle: m.scope }));
      list = [{ id: newId(), title: titleOf(old[0].content), updated: Date.now(), messages }];
    }
    for (const c of list)
      for (const m of c.messages) if (m.state === "active") Object.assign(m, { state: "failed", error: INTERRUPTED });
    return list;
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
}));

const { getState: get, setState: set } = useStore;

function save() {
  if (!get().user) return;
  const KEY = storageKey("conversations");
  let list = get().conversations.slice(0, 50);
  while (list.length) {
    try {
      localStorage.setItem(KEY, JSON.stringify(list));
      localStorage.removeItem("hedgedoc.messages");
      return;
    } catch {
      list = list.slice(0, -1); // Storage is full: the oldest conversations go first
    }
  }
  localStorage.removeItem(KEY);
}

// ------------------------------------------------------------- account
/** Finds out who is signed in and opens their documents and history. */
export async function start() {
  try {
    const { user }: { user: User | null } = await (await api("/api/me")).json();
    set({ user, problem: null });
    if (!user || user.must_change) return;
    set({ conversations: loadConversations() });
    void checkStatus();
    void loadDocuments();
  } catch (error) {
    set({ problem: messageOf(error) });
  }
}

export async function signIn(name: string, password: string) {
  await postJson("/api/login", { name, password });
  localStorage.setItem(SESSION, String(Date.now()));
  await start();
}

export async function signOut() {
  await postJson("/api/logout", {});
  localStorage.setItem(SESSION, String(Date.now()));
  location.reload(); // leaves nothing of this account in memory
}

export async function changePassword(current: string, next: string) {
  const first = get().user?.must_change;
  await postJson("/api/password", { current, new: next });
  if (first) await start();
}

// The session ran out or was ended elsewhere
session.onEnd = () => {
  if (get().user) location.reload();
};

// -------------------------------------------------------------- status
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
    set((s) => ({ documents, scope: documents.some((d) => d.name === s.scope) ? s.scope : null }));
  } catch (error) {
    set({ problem: messageOf(error) });
  }
}

// ----------------------------------------------------------- documents
const patchUpload = (id: string, change: Partial<Upload>) =>
  set((s) => ({ uploads: s.uploads.map((u) => (u.id === id ? { ...u, ...change } : u)) }));

export const dismissUpload = (id: string) => set((s) => ({ uploads: s.uploads.filter((u) => u.id !== id) }));

let uploading = false;
export async function addFiles(files: Iterable<File>) {
  const added = [...files].map((file): Upload => ({ id: newId(), file, state: "waiting", text: "Đang chờ…" }));
  if (!added.length) return;
  set((s) => ({ uploads: [...s.uploads, ...added] }));
  if (uploading) return;
  uploading = true;
  let next;
  while ((next = get().uploads.find((u) => u.state === "waiting"))) await upload(next);
  uploading = false;
}

export function retryUpload({ id, file }: Upload) {
  dismissUpload(id);
  void addFiles([file]);
}

async function upload({ id, file }: Upload) {
  const replaced = get().documents?.some((d) => d.name === file.name);
  patchUpload(id, { state: "active", text: "Đang tải lên…" });
  try {
    const body = new FormData();
    body.append("file", file);
    let done = false;
    for await (const event of events<IngestEvent>(await api("/api/documents", { method: "POST", body }))) {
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
}

export async function removeDocument(doc: Doc) {
  await api(docUrl(doc.name), { method: "DELETE" });
  set((s) => ({ panel: s.panel?.doc.name === doc.name ? null : s.panel }));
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
}

export function removeConversation(id: string) {
  running.get(id)?.abort();
  const { conversations, currentId } = get();
  const index = conversations.findIndex((c) => c.id === id);
  const found = conversations[index];
  // An answer still being written was just stopped; it must not come back as running
  const removed = {
    ...found,
    messages: found.messages.map((m) => (m.state === "active" ? { ...m, state: "stopped" as const } : m)),
  };
  set({ conversations: conversations.filter((c) => c.id !== id), currentId: currentId === id ? null : currentId });
  save();
  toast("Đã xóa cuộc trò chuyện", {
    action: {
      label: "Hoàn tác",
      onClick: () => {
        set((s) => ({ conversations: s.conversations.toSpliced(index, 0, removed) }));
        save();
      },
    },
  });
}

// Another tab saved its conversations: take them over, or this tab would overwrite them with its older list
addEventListener("storage", (e) => {
  if (e.key === SESSION) location.reload(); // signed in or out in another tab
  else if (get().user && e.key === storageKey("conversations") && !running.size) set({ conversations: loadConversations() });
});

export function stop() {
  const { currentId } = get();
  if (currentId) running.get(currentId)?.abort();
}

export async function ask(question: string, document: string | null = get().scope) {
  question = question.trim();
  const { currentId, conversations, documents } = get();
  if (!question || (currentId && running.has(currentId))) return;

  const existing = conversations.find((c) => c.id === currentId);
  const conversation = existing ?? { id: newId(), title: titleOf(question), updated: 0, messages: [] };
  const id = conversation.id;
  const history = conversation.messages
    .filter((m) => m.content && m.state !== "failed")
    .slice(-6)
    .map(({ role, content }) => ({ role, content }));
  const asked: Message = {
    id: newId(), role: "user", content: question, state: "done",
    document: document ?? undefined,
    scopeTitle: documents?.find((d) => d.name === document)?.title,
  };
  const reply: Message = { id: newId(), role: "assistant", content: "", state: "active" };
  set({
    currentId: id,
    // The conversation in use comes first
    conversations: [
      { ...conversation, updated: Date.now(), messages: [...conversation.messages, asked, reply] },
      ...conversations.filter((c) => c.id !== id),
    ],
  });
  save();

  const patchReply = (change: Partial<Message>) =>
    patchConversation(id, (c) => ({ ...c, messages: c.messages.map((m) => (m.id === reply.id ? { ...m, ...change } : m)) }));
  const controller = new AbortController();
  running.set(id, controller);
  let content = "";
  let frame = 0;
  // Tokens can come faster than the screen refreshes
  const show = () => (frame ||= requestAnimationFrame(() => { frame = 0; patchReply({ content }); }));
  let outcome: Partial<Message>;
  try {
    let done: Partial<Message> | null = null;
    const response = await postJson("/api/chat", { question, history, document }, controller.signal);
    for await (const event of events<ChatEvent>(response)) {
      if (event.type === "started") patchReply({ writing: true });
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
  save();
}

/** Asks a suggested question in the document that the answer before it came from. */
export function askFollowUp(question: string) {
  const last = currentConversation(get())?.messages.findLast((m) => m.role === "user");
  void ask(question, last?.document ?? get().scope);
}

/** Asks the last question of the open conversation again. */
export function askAgain() {
  const conversation = currentConversation(get());
  const question = conversation?.messages.findLast((m) => m.role === "user");
  if (!conversation || !question || running.has(conversation.id)) return;
  patchConversation(conversation.id, (c) => ({ ...c, messages: c.messages.slice(0, c.messages.indexOf(question)) }));
  void ask(question.content, question.document ?? null);
}

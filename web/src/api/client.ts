// The only module that talks to Grove's server. Every page calls these functions; nothing else
// uses fetch. The session lives in an HttpOnly cookie, so no token is ever handled here.
import { readEventStream } from './sse';
import {
  CSRF_HEADER,
  CSRF_VALUE,
  type ActivityItem,
  type Appearance,
  type AllowedTool,
  type ApprovalItem,
  type Bell,
  type ChatMessage,
  type Connector,
  type Conversation,
  type Health,
  type MemoryItem,
  type Profile,
  type ScheduleItem,
  type Session,
  type StreamEvent,
  type Today,
  type Todo,
  type Skill,
  type Vote,
} from './types';

const UNAUTHORIZED = 401;

/** An error answer from the server, with its plain-language `detail`. */
export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = 'ApiError';
    this.status = status;
  }
}

type Method = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';

type RequestOptions = {
  method?: Method;
  body?: unknown;
  signal?: AbortSignal;
  // The login form handles its own 401 (wrong password) instead of being sent to /login.
  redirectOnUnauthorized?: boolean;
  // Error statuses whose body is still a normal answer (health reports 503 with details).
  alsoAccept?: number[];
};

let handleUnauthorized: () => void = () => {};

/** Sets what happens when the server says we are signed out (the app goes to /login). */
export function setUnauthorizedHandler(handler: () => void): void {
  handleUnauthorized = handler;
}

/** Sends one request and returns the response, or throws ApiError for an error status. */
async function request(path: string, options: RequestOptions = {}): Promise<Response> {
  const method = options.method ?? 'GET';
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (method !== 'GET') headers[CSRF_HEADER] = CSRF_VALUE;
  if (options.body !== undefined) headers['Content-Type'] = 'application/json';
  const response = await fetch(path, {
    method,
    headers,
    credentials: 'same-origin',
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
    signal: options.signal,
  });
  if (response.ok || options.alsoAccept?.includes(response.status)) return response;
  const detail = await readDetail(response);
  if (response.status === UNAUTHORIZED && options.redirectOnUnauthorized !== false) {
    handleUnauthorized();
  }
  throw new ApiError(response.status, detail);
}

/** Reads `{"detail": "..."}` from an error answer, with a plain fallback. */
async function readDetail(response: Response): Promise<string> {
  const fallback = `The server answered with an error (${response.status}).`;
  try {
    const body: unknown = await response.json();
    if (typeof body === 'object' && body !== null && 'detail' in body) {
      const detail = (body as { detail: unknown }).detail;
      if (typeof detail === 'string' && detail !== '') return detail;
    }
    return fallback;
  } catch {
    return fallback;
  }
}

/** GETs a path and parses the JSON answer. */
async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await request(path, { signal });
  return (await response.json()) as T;
}

/** Sends a changing request with a JSON body and parses the JSON answer. */
async function sendJson<T>(method: Method, path: string, body?: unknown): Promise<T> {
  const response = await request(path, { method, body });
  return (await response.json()) as T;
}

/** Sends a changing request whose answer has no body (204). */
async function sendEmpty(method: Method, path: string, body?: unknown): Promise<void> {
  await request(path, { method, body });
}

/** POSTs and reads the Server-Sent Events answer; resolves true if the stream ended with done. */
async function stream(
  path: string,
  body: unknown,
  onEvent: (event: StreamEvent) => void,
  signal?: AbortSignal,
): Promise<boolean> {
  const response = await request(path, { method: 'POST', body, signal });
  if (response.body === null) return false;
  return readEventStream(response.body, onEvent);
}

// ---------- Session ----------

export const getSession = (signal?: AbortSignal) => getJson<Session>('/api/session', signal);

/** Signs in; the server sets the session cookie. Throws ApiError 401 or 429 on failure. */
export async function login(password: string): Promise<void> {
  await request('/api/login', {
    method: 'POST',
    body: { password },
    redirectOnUnauthorized: false,
  });
}

export const logout = () => sendEmpty('POST', '/api/logout');
export const logoutEverywhere = () => sendEmpty('POST', '/api/logout-all');

// ---------- Appearance and today ----------

export const getAppearance = (signal?: AbortSignal) =>
  getJson<Appearance>('/api/appearance', signal);
export const saveAppearance = (appearance: Appearance) =>
  sendJson<Appearance>('PUT', '/api/appearance', appearance);
export const getToday = (signal?: AbortSignal) => getJson<Today>('/api/today', signal);

// ---------- Chat ----------

export const getConversations = (signal?: AbortSignal) =>
  getJson<Conversation[]>('/api/conversations', signal);
/** Deletes one chat and its messages (memories and to-dos learned from it are kept). */
export const deleteConversation = (conversationId: number) =>
  sendEmpty('DELETE', `/api/conversations/${conversationId}`);
/** Deletes every chat; answers how many were deleted. */
export const deleteAllConversations = () =>
  sendJson<{ deleted: number }>('DELETE', '/api/conversations');
export const getMessages = (conversationId: number, signal?: AbortSignal) =>
  getJson<ChatMessage[]>(`/api/conversations/${conversationId}/messages`, signal);

/** Saves the owner's 👍 or 👎 on one of Grove's replies. */
export const saveQuiet = (messageId: number, quiet: boolean) =>
  sendEmpty('PUT', `/api/messages/${messageId}/quiet`, { quiet });
export const saveVote = (messageId: number, vote: Vote) =>
  sendEmpty('PUT', `/api/messages/${messageId}/vote`, { vote });

/**
 * Sends a chat message and streams Grove's reply into onEvent.
 * autoApprove sets the chat's Ask / Auto switch (true: actions run without asking).
 */
export const sendChatMessage = (
  message: string,
  conversationId: number | null,
  onEvent: (event: StreamEvent) => void,
  signal?: AbortSignal,
  autoApprove = false,
) =>
  stream(
    '/api/chat',
    { message, conversation_id: conversationId, auto_approve: autoApprove },
    onEvent,
    signal,
  );

// ---------- Approvals ----------

export const getApprovals = (status: 'pending' | 'decided', signal?: AbortSignal) =>
  getJson<ApprovalItem[]>(`/api/approvals?status=${status}`, signal);

/**
 * Approves or rejects an action and streams the rest of Grove's reply. 409 = already decided.
 * With always, the action is approved and that kind of action stops asking.
 */
export const decideApproval = (
  approvalId: number,
  approved: boolean,
  onEvent: (event: StreamEvent) => void,
  signal?: AbortSignal,
  always = false,
) => stream(`/api/approvals/${approvalId}`, { approved, always }, onEvent, signal);

export const getAlwaysAllowed = (signal?: AbortSignal) =>
  getJson<AllowedTool[]>('/api/always-allowed', signal);

/** Makes Grove ask again before using this tool. */
export const revokeAlwaysAllowed = (toolName: string) =>
  sendEmpty('DELETE', `/api/always-allowed/${encodeURIComponent(toolName)}`);

// ---------- To-dos ----------

export const getTodos = (status: 'open' | 'closed', signal?: AbortSignal) =>
  getJson<Todo[]>(`/api/todos?status=${status}`, signal);
export const addTodo = (title: string, dueText: string | null) =>
  sendJson<Todo>('POST', '/api/todos', { title, due_text: dueText });
export const completeTodo = (todoId: number) => sendJson<Todo>('POST', `/api/todos/${todoId}/done`);
export const dropTodo = (todoId: number) => sendJson<Todo>('POST', `/api/todos/${todoId}/drop`);

// ---------- The bell ----------

export const getBell = (signal?: AbortSignal) => getJson<Bell>('/api/notifications', signal);
export const markBellRead = (upToId: number) =>
  sendEmpty('POST', '/api/notifications/read', { up_to_id: upToId });

// ---------- Schedules, activity, memories ----------

export const getSchedules = (signal?: AbortSignal) =>
  getJson<ScheduleItem[]>('/api/schedules', signal);
/** The secret path of a webhook trigger, e.g. "/hooks/abc". */
export const getWebhookAddress = (scheduleId: number) =>
  getJson<{ path: string }>(`/api/schedules/${scheduleId}/address`);
export const deleteSchedule = (scheduleId: number) =>
  sendEmpty('DELETE', `/api/schedules/${scheduleId}`);

/** Gets activity newest first; pass the last id you have to get older items. */
export function getActivity(
  limit: number,
  beforeId: number | null,
  signal?: AbortSignal,
): Promise<ActivityItem[]> {
  const query = new URLSearchParams({ limit: String(limit) });
  if (beforeId !== null) query.set('before_id', String(beforeId));
  return getJson<ActivityItem[]>(`/api/activity?${query.toString()}`, signal);
}

export const getMemories = (signal?: AbortSignal) => getJson<MemoryItem[]>('/api/memories', signal);
export const changeMemory = (
  memoryId: number,
  change: Partial<Pick<MemoryItem, 'content' | 'pinned'>>,
) => sendJson<MemoryItem>('PATCH', `/api/memories/${memoryId}`, change);
export const getSkills = (signal?: AbortSignal) => getJson<Skill[]>('/api/skills', signal);
export const deleteSkill = (id: string) =>
  sendEmpty('DELETE', `/api/skills/${encodeURIComponent(id)}`);
export const deleteMemory = (memoryId: number) => sendEmpty('DELETE', `/api/memories/${memoryId}`);
export const getProfile = (signal?: AbortSignal) => getJson<Profile>('/api/profile', signal);
export const saveProfile = (about: string) => sendJson<Profile>('PUT', '/api/profile', { about });

// ---------- Connectors and health ----------

export const getConnectors = (signal?: AbortSignal) =>
  getJson<Connector[]>('/api/connectors', signal);
const SERVICE_UNAVAILABLE = 503;

/** Gets system health; an unhealthy server answers 503 with the same fields. */
export async function getHealth(signal?: AbortSignal): Promise<Health> {
  const response = await request('/api/health', { signal, alsoAccept: [SERVICE_UNAVAILABLE] });
  return (await response.json()) as Health;
}

/** A friendly message for any error a call can throw. */
export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof TypeError) return "Can't reach Grove. Is it running?";
  return 'Something went wrong. Please try again.';
}

/** True when an error only means the request was cancelled on purpose. */
export function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === 'AbortError';
}

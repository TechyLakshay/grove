import { useCallback, useEffect, useRef, useState } from 'react';
import {
  errorMessage,
  getApprovals,
  getMessages,
  isAbortError,
  sendChatMessage,
} from '../../api/client';
import type { StreamEvent } from '../../api/types';
import {
  addItem,
  applyStreamEvent,
  itemsFromHistory,
  markDecided,
  type ChatItem,
} from './chatItems';

export const STOPPED_PART_WAY = 'The reply stopped part way. Try again.';

type HistoryState = { status: 'loading' | 'ready' } | { status: 'error'; message: string };

type UseChatOptions = {
  // The conversation this view opened with; null for a new chat.
  initialConversationId: number | null;
  // Called once the server names a new conversation, so the URL can follow.
  onConversation: (conversationId: number) => void;
  // Called when a reply finishes, so the sidebar and Today panel can refresh.
  onReplyFinished: () => void;
  // The chat's Ask / Auto switch, sent with every message.
  autoApprove: boolean;
  // Changes when Grove said something unasked, maybe in this chat.
  newestBellId: number;
};

/** Holds one chat: its messages, the reply being streamed, and sending or stopping. */
export function useChat({
  initialConversationId,
  onConversation,
  onReplyFinished,
  autoApprove,
  newestBellId,
}: UseChatOptions) {
  const [items, setItems] = useState<ChatItem[]>([]);
  const [history, setHistory] = useState<HistoryState>({
    status: initialConversationId === null ? 'ready' : 'loading',
  });
  const [streaming, setStreaming] = useState(false);
  const conversationIdRef = useRef(initialConversationId);
  const controllerRef = useRef<AbortController | null>(null);
  const sentCount = useRef(0);
  // A ref, so send() always uses the switch's latest position without being rebuilt.
  const autoApproveRef = useRef(autoApprove);
  useEffect(() => {
    autoApproveRef.current = autoApprove;
  }, [autoApprove]);

  useEffect(() => {
    if (initialConversationId === null) return;
    const controller = new AbortController();
    loadItems(initialConversationId, controller.signal).then(
      (loaded) => {
        setItems(loaded);
        setHistory({ status: 'ready' });
      },
      (error: unknown) => {
        if (!controller.signal.aborted)
          setHistory({ status: 'error', message: errorMessage(error) });
      },
    );
    return () => controller.abort();
  }, [initialConversationId]);

  // Grove may have written in this chat by itself (a trigger, a reminder): show it.
  const shownBellId = useRef(newestBellId);
  useEffect(() => {
    // The first number only says what was there when the chat opened; it is loaded already.
    const isNews = shownBellId.current !== 0 && shownBellId.current !== newestBellId;
    shownBellId.current = newestBellId;
    const id = conversationIdRef.current;
    if (!isNews || id === null || controllerRef.current !== null) return;
    const controller = new AbortController();
    const sentBefore = sentCount.current;
    loadItems(id, controller.signal).then(
      // A message sent meanwhile is not in this answer yet, so the answer is dropped.
      (loaded) => {
        if (sentCount.current === sentBefore) setItems(loaded);
      },
      // The bell still shows the news; the chat catches up when it is opened again.
      () => undefined,
    );
    return () => controller.abort();
  }, [newestBellId]);

  /** Applies one streamed event: new conversation id, or a change to the items. */
  const handleEvent = useCallback(
    (event: StreamEvent) => {
      if (event.event === 'conversation' || event.event === 'done') {
        const isNew = conversationIdRef.current !== event.data.conversation_id;
        conversationIdRef.current = event.data.conversation_id;
        if (isNew) onConversation(event.data.conversation_id);
        return;
      }
      setItems((current) => applyStreamEvent(current, event));
    },
    [onConversation],
  );

  const send = useCallback(
    async (text: string) => {
      const message = text.trim();
      if (message === '' || controllerRef.current !== null) return;
      const controller = new AbortController();
      controllerRef.current = controller;
      sentCount.current += 1;
      setItems((current) => addItem(current, 'user', message));
      setStreaming(true);
      const notice = await streamReply(
        message,
        conversationIdRef.current,
        handleEvent,
        controller.signal,
        autoApproveRef.current,
      );
      if (notice !== null) setItems((current) => addItem(current, 'notice', notice));
      controllerRef.current = null;
      setStreaming(false);
      onReplyFinished();
    },
    [handleEvent, onReplyFinished],
  );

  const stop = useCallback(() => controllerRef.current?.abort(), []);

  /** Called by an approval card once its decision went through. */
  const approvalSettled = useCallback(
    (approvalId: number, completed: boolean) => {
      setItems((current) => {
        const decided = markDecided(current, approvalId);
        return completed ? decided : addItem(decided, 'notice', STOPPED_PART_WAY);
      });
      onReplyFinished();
    },
    [onReplyFinished],
  );

  return { items, history, streaming, send, stop, handleEvent, approvalSettled };
}

/** A saved chat's messages, with the approvals that still wait in it. */
async function loadItems(conversationId: number, signal: AbortSignal): Promise<ChatItem[]> {
  const [messages, approvals] = await Promise.all([
    getMessages(conversationId, signal),
    getApprovals('pending', signal),
  ]);
  const waiting = approvals.filter((approval) => approval.conversation_id === conversationId);
  return itemsFromHistory(messages, waiting);
}

/** Sends one message and returns a notice to show, or null when the reply finished. */
async function streamReply(
  message: string,
  conversationId: number | null,
  onEvent: (event: StreamEvent) => void,
  signal: AbortSignal,
  autoApprove: boolean,
): Promise<string | null> {
  try {
    const completed = await sendChatMessage(message, conversationId, onEvent, signal, autoApprove);
    return completed ? null : STOPPED_PART_WAY;
  } catch (error) {
    if (isAbortError(error)) return 'Stopped. Grove may have finished some steps already.';
    return errorMessage(error);
  }
}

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
};

/** Holds one chat: its messages, the reply being streamed, and sending or stopping. */
export function useChat({
  initialConversationId,
  onConversation,
  onReplyFinished,
  autoApprove,
}: UseChatOptions) {
  const [items, setItems] = useState<ChatItem[]>([]);
  const [history, setHistory] = useState<HistoryState>({
    status: initialConversationId === null ? 'ready' : 'loading',
  });
  const [streaming, setStreaming] = useState(false);
  const conversationIdRef = useRef(initialConversationId);
  const controllerRef = useRef<AbortController | null>(null);
  // A ref, so send() always uses the switch's latest position without being rebuilt.
  const autoApproveRef = useRef(autoApprove);
  useEffect(() => {
    autoApproveRef.current = autoApprove;
  }, [autoApprove]);

  useEffect(() => {
    if (initialConversationId === null) return;
    const controller = new AbortController();
    Promise.all([
      getMessages(initialConversationId, controller.signal),
      getApprovals('pending', controller.signal),
    ]).then(
      ([messages, approvals]) => {
        const waiting = approvals.filter(
          (approval) => approval.conversation_id === initialConversationId,
        );
        setItems(itemsFromHistory(messages, waiting));
        setHistory({ status: 'ready' });
      },
      (error: unknown) => {
        if (!controller.signal.aborted)
          setHistory({ status: 'error', message: errorMessage(error) });
      },
    );
    return () => controller.abort();
  }, [initialConversationId]);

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

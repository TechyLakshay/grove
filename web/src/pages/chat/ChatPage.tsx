import { PanelRight } from 'lucide-react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate, useParams } from 'react-router-dom';
import { useAppData } from '../../app/appData';
import { Mascot, type MascotMood } from '../../components/Mascot';
import { ErrorNote } from '../../components/ui';
import { ChatComposer } from './ChatComposer';
import { MessageList } from './MessageList';
import { TodayPanel } from './TodayPanel';
import { useChat } from './useChat';
import './ChatPage.css';

/** What other pages may pass when they open the chat. */
export type ChatLocationState = {
  // A message to send straight away (from Home's ask box or a suggestion).
  draft?: string;
  // Keeps the same chat view alive when only the URL changes to /chat/{id}.
  viewKey?: string;
};

/** Reads the conversation id from the URL; anything that isn't a positive number means a new chat. */
function parseConversationId(value: string | undefined): number | null {
  const id = Number(value);
  return Number.isInteger(id) && id > 0 ? id : null;
}

/** The chat screen: the conversation on the left, the dark "Today" panel on the right. */
export function ChatPage() {
  const params = useParams();
  const location = useLocation();
  const state = (location.state ?? {}) as ChatLocationState;
  const viewKey = state.viewKey ?? location.key;
  const [panelOpen, setPanelOpen] = useState(true);
  return (
    <div className="chat-page">
      <ChatView
        key={viewKey}
        viewKey={viewKey}
        conversationId={parseConversationId(params.conversationId)}
        draft={state.draft ?? null}
        panelOpen={panelOpen}
        onTogglePanel={() => setPanelOpen((open) => !open)}
      />
      {panelOpen && <TodayPanel />}
    </div>
  );
}

type ChatViewProps = {
  viewKey: string;
  conversationId: number | null;
  draft: string | null;
  panelOpen: boolean;
  onTogglePanel: () => void;
};

function ChatView({ viewKey, conversationId, draft, panelOpen, onTogglePanel }: ChatViewProps) {
  const navigate = useNavigate();
  const { appearance, conversations, newestBellId, refresh } = useAppData();
  // The view keeps the conversation it opened with; later URL changes come from the stream.
  const [initialConversationId] = useState(conversationId);

  const onConversation = useCallback(
    (id: number) => {
      const next: ChatLocationState = { viewKey };
      navigate(`/chat/${id}`, { replace: true, state: next });
    },
    [navigate, viewKey],
  );
  const conversation =
    conversations.status === 'ready'
      ? conversations.data.find((item) => item.id === conversationId)
      : undefined;
  // The switch starts where this chat left it (Ask for a new chat) until the owner flips it.
  const [autoChoice, setAutoChoice] = useState<boolean | null>(null);
  const autoApprove = autoChoice ?? conversation?.auto_approve ?? false;
  const chat = useChat({
    initialConversationId,
    onConversation,
    onReplyFinished: refresh,
    autoApprove,
    newestBellId,
  });
  useSendDraft(draft, viewKey, chat.send);

  const title = conversation?.title;
  const waiting = chat.items.some((item) => item.kind === 'approval' && !item.decided);
  let status = 'Here with you';
  if (waiting) status = 'Waiting for your OK…';
  if (chat.streaming) status = 'Thinking…';
  const failed = chat.items.at(-1)?.kind === 'notice';
  const mood = useMascotMood(chat.streaming, waiting, failed);

  return (
    <section aria-label="Chat" className="chat">
      <div
        className="chat__glow"
        aria-hidden="true"
        style={{
          background: `linear-gradient(180deg, ${appearance.color} 0%, rgba(0,0,0,0) 100%)`,
        }}
      />
      <div className="chat__top">
        <div className="chat__title">
          {title ?? (conversationId === null ? 'New chat' : 'Chat')}
        </div>
        <button
          type="button"
          className="icon-button chat__panel-toggle"
          aria-label={panelOpen ? 'Hide side panel' : 'Show side panel'}
          aria-pressed={panelOpen}
          onClick={onTogglePanel}
        >
          <PanelRight size={17} strokeWidth={1.9} aria-hidden="true" />
        </button>
      </div>
      <div className="chat__agent">
        <Mascot
          mood={mood}
          kind={appearance.kind}
          color={appearance.color}
          size={74}
          label={`${appearance.name}, the assistant`}
        />
        <div className="chat__agent-card" aria-live="polite">
          <span className="chat__agent-name">{appearance.name}</span>
          <span className="chat__agent-status">{status}</span>
        </div>
      </div>
      {chat.history.status === 'error' ? (
        <div className="chat__messages">
          <ErrorNote message={chat.history.message} />
        </div>
      ) : (
        <MessageList
          items={chat.items}
          loading={chat.history.status === 'loading'}
          streaming={chat.streaming}
          onEvent={chat.handleEvent}
          onApprovalSettled={chat.approvalSettled}
          onSuggestion={(text) => void chat.send(text)}
        />
      )}
      <ChatComposer
        name={appearance.name}
        streaming={chat.streaming}
        autoApprove={autoApprove}
        onAutoApproveChange={setAutoChoice}
        onSend={chat.send}
        onStop={chat.stop}
      />
    </section>
  );
}

// How long the mascot stays happy (or upset) after a reply ends.
const REACTION_MS = 2600;

/** The mascot's mood: thinking while Grove replies, waiting at an approval, then a short
 * happy hop when the reply finished or an "oops" when it failed. */
function useMascotMood(streaming: boolean, waiting: boolean, failed: boolean): MascotMood {
  const [reaction, setReaction] = useState<MascotMood | null>(null);
  const [wasStreaming, setWasStreaming] = useState(streaming);
  // React's "adjust state while rendering" pattern: notice the moment a reply ends.
  if (wasStreaming !== streaming) {
    setWasStreaming(streaming);
    if (!streaming) setReaction(failed ? 'oops' : 'happy');
  }
  useEffect(() => {
    if (reaction === null) return;
    const timer = window.setTimeout(() => setReaction(null), REACTION_MS);
    return () => window.clearTimeout(timer);
  }, [reaction]);
  if (streaming) return 'thinking';
  if (waiting) return 'waiting';
  return reaction ?? 'idle';
}

/** Sends a message passed in from Home once, then clears it so a reload won't send it again. */
function useSendDraft(
  draft: string | null,
  viewKey: string,
  send: (text: string) => Promise<void>,
) {
  const navigate = useNavigate();
  const location = useLocation();
  // A ref (not state) because React's development mode runs effects twice; this keeps it to one send.
  const sentRef = useRef(false);
  useEffect(() => {
    if (draft === null || sentRef.current) return;
    sentRef.current = true;
    const cleared: ChatLocationState = { viewKey };
    navigate(location.pathname, { replace: true, state: cleared });
    void send(draft);
  }, [draft, viewKey, send, navigate, location.pathname]);
}

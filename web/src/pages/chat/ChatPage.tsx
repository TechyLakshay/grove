import { History, PanelRight } from 'lucide-react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate, useParams } from 'react-router-dom';
import { useAppData } from '../../app/appData';
import { TopBar } from '../../app/TopBar';
import { ErrorNote } from '../../components/ui';
import { ChatComposer } from './ChatComposer';
import { ChatList } from './ChatList';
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

/** The chat screen: every chat on the left, the conversation, and the day on the right. */
export function ChatPage() {
  const params = useParams();
  const location = useLocation();
  const state = (location.state ?? {}) as ChatLocationState;
  const viewKey = state.viewKey ?? location.key;
  const [panelOpen, setPanelOpen] = useState(true);
  // Only matters on narrow screens, where the list of chats slides over the conversation.
  const [listOpen, setListOpen] = useState(false);
  return (
    <div className={listOpen ? 'chat-page chat-page--list-open' : 'chat-page'}>
      <ChatList onPick={() => setListOpen(false)} />
      <ChatView
        key={viewKey}
        viewKey={viewKey}
        conversationId={parseConversationId(params.conversationId)}
        draft={state.draft ?? null}
        panelOpen={panelOpen}
        onTogglePanel={() => setPanelOpen((open) => !open)}
        listOpen={listOpen}
        onToggleList={() => setListOpen((open) => !open)}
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
  listOpen: boolean;
  onToggleList: () => void;
};

function ChatView(props: ChatViewProps) {
  const { viewKey, conversationId, draft, panelOpen, onTogglePanel, listOpen, onToggleList } =
    props;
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
  let status = '';
  if (waiting) status = 'Waiting for your OK';
  if (chat.streaming) status = 'Thinking…';

  return (
    <section aria-label="Chat" className="chat">
      <TopBar>
        <div className="chat__top">
          <button
            type="button"
            className="icon-button chat__list-toggle"
            aria-label="All chats"
            aria-expanded={listOpen}
            onClick={onToggleList}
          >
            <History size={18} strokeWidth={1.8} aria-hidden="true" />
          </button>
          <span className="chat__title">
            {title ?? (conversationId === null ? 'New chat' : 'Chat')}
          </span>
          <span className="chat__status" aria-live="polite">
            {status}
          </span>
          <button
            type="button"
            className="icon-button chat__panel-toggle"
            aria-label={panelOpen ? 'Hide side panel' : 'Show side panel'}
            aria-pressed={panelOpen}
            onClick={onTogglePanel}
          >
            <PanelRight size={18} strokeWidth={1.8} aria-hidden="true" />
          </button>
        </div>
      </TopBar>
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

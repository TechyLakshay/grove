import { AlarmClock, BellOff, Check, Copy, Paperclip, ThumbsDown, ThumbsUp } from 'lucide-react';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { saveQuiet, saveVote } from '../../api/client';
import type { StreamEvent, Vote } from '../../api/types';
import { Markdown } from '../../components/Markdown';
import { LeafLogo, Skeleton } from '../../components/ui';
import { formatWhen } from '../../lib/format';
import { ApprovalCard } from '../approvals/ApprovalCard';
import { actionVerb } from '../approvals/approvalText';
import { useAppData } from '../../app/appData';
import { SUGGESTIONS, type ChatItem } from './chatItems';

type MessageListProps = {
  items: ChatItem[];
  loading: boolean;
  streaming: boolean;
  onEvent: (event: StreamEvent) => void;
  onApprovalSettled: (approvalId: number, completed: boolean) => void;
  // Sends a suggestion picked in an empty chat.
  onSuggestion: (text: string) => void;
};

/** The conversation: owner bubbles, Grove's replies, approval cards and notices. */
export function MessageList({
  items,
  loading,
  streaming,
  onEvent,
  onApprovalSettled,
  onSuggestion,
}: MessageListProps) {
  const endRef = useRef<HTMLDivElement>(null);
  const { appearance } = useAppData();

  useEffect(() => {
    // Keep the newest words in view while the reply grows.
    endRef.current?.scrollIntoView?.({ block: 'end' });
  }, [items]);

  if (loading) {
    return (
      <div className="chat__messages">
        <Skeleton rows={3} label="Loading the conversation" />
      </div>
    );
  }
  const last = items.at(-1);
  const waitingForFirstWord = streaming && last?.kind === 'user';
  return (
    <div className="chat__messages" role="log" aria-live="polite" aria-busy={streaming}>
      {items.length === 0 && !streaming && (
        <div className="chat__empty">
          <LeafLogo size={40} />
          <h1>What can I take off your plate?</h1>
          <p>Ask {appearance.name} anything, or tell it what to do.</p>
          <div className="chat__starters">
            {SUGGESTIONS.map((suggestion) => (
              <button
                key={suggestion}
                type="button"
                className="card chat__starter"
                onClick={() => onSuggestion(suggestion)}
              >
                {suggestion}
              </button>
            ))}
          </div>
        </div>
      )}
      {items.map((item) => (
        <ChatItemView
          key={item.key}
          item={item}
          busy={streaming && item === last}
          name={appearance.name}
          onEvent={onEvent}
          onApprovalSettled={onApprovalSettled}
        />
      ))}
      {waitingForFirstWord && (
        <Reply name={appearance.name} busy>
          <div className="typing" aria-label={`${appearance.name} is writing`}>
            <i />
            <i />
            <i />
          </div>
        </Reply>
      )}
      <div ref={endRef} />
    </div>
  );
}

type ReplyProps = { name: string; time?: string; busy?: boolean; children: ReactNode };

/** Something Grove wrote: its leaf, name and time, then the content. */
function Reply({ name, time, busy = false, children }: ReplyProps) {
  return (
    <div className="reply">
      <LeafLogo size={26} busy={busy} />
      <div className="reply__body">
        <div className="reply__who">
          <strong>{name}</strong>
          {time && <time dateTime={time}>{formatWhen(time)}</time>}
        </div>
        {children}
      </div>
    </div>
  );
}

type ChatItemViewProps = {
  item: ChatItem;
  // True while this item is still being written.
  busy: boolean;
  name: string;
  onEvent: (event: StreamEvent) => void;
  onApprovalSettled: (approvalId: number, completed: boolean) => void;
};

function ChatItemView({ item, busy, name, onEvent, onApprovalSettled }: ChatItemViewProps) {
  switch (item.kind) {
    case 'user':
      return <div className="mine">{item.text}</div>;
    case 'assistant':
      return (
        <Reply name={name} time={item.createdAt} busy={busy}>
          {item.text !== '' && <Markdown text={item.text} />}
          {item.attachments.length > 0 && (
            <div className="attachments">
              {item.attachments.map((caption, index) => (
                <span key={index} className="attachment-chip">
                  <Paperclip size={12} strokeWidth={2} aria-hidden="true" />
                  {caption}
                </span>
              ))}
            </div>
          )}
          {item.messageId !== undefined && (
            <ReplyActions
              text={item.text}
              messageId={item.messageId}
              savedVote={item.vote ?? null}
              savedQuiet={item.quiet ?? null}
            />
          )}
        </Reply>
      );
    case 'approval':
      return (
        <ApprovalCard
          approvalId={item.approvalId}
          summary={item.summary}
          canAlwaysAllow={item.canAlwaysAllow}
          heading={`${name} wants to do this`}
          verb={actionVerb(item.summary)}
          onEvent={onEvent}
          onSettled={(_approved, completed) => onApprovalSettled(item.approvalId, completed)}
        />
      );
    case 'notice':
      return (
        <p className="chat__notice" role="status">
          {item.text}
        </p>
      );
    case 'scheduled':
      return (
        <p className="chat__scheduled">
          <AlarmClock size={13} strokeWidth={2} aria-hidden="true" />
          <span>
            <strong>Scheduled</strong> · {item.text}
          </span>
        </p>
      );
  }
}

type ReplyActionsProps = {
  text: string;
  messageId: number;
  savedVote: Vote | null;
  // null: not a check-in, so there is no topic to silence.
  savedQuiet: boolean | null;
};

/** Copy, 👍 and 👎 under a reply, and "quiet this topic" under a check-in; Grove learns from them. */
function ReplyActions({ text, messageId, savedVote, savedQuiet }: ReplyActionsProps) {
  const [copied, setCopied] = useState(false);
  const [vote, setVote] = useState(savedVote);
  const [quiet, setQuiet] = useState(savedQuiet);

  const copy = () => {
    // The browser may refuse (no permission); then the button simply does not change.
    navigator.clipboard.writeText(text).then(
      () => setCopied(true),
      () => undefined,
    );
  };

  const toggleQuiet = () => {
    setQuiet(!quiet);
    saveQuiet(messageId, !quiet).catch(() => setQuiet(quiet));
  };

  const choose = (chosen: Vote) => {
    setVote(chosen);
    // Not saved: show the old vote again, so the button never claims something untrue.
    saveVote(messageId, chosen).catch(() => setVote(vote));
  };

  return (
    <div className="reply__actions">
      <button type="button" aria-label={copied ? 'Copied' : 'Copy reply'} onClick={copy}>
        {copied ? (
          <Check size={15} strokeWidth={2} aria-hidden="true" />
        ) : (
          <Copy size={15} strokeWidth={1.8} aria-hidden="true" />
        )}
      </button>
      <button
        type="button"
        aria-label="Good reply"
        aria-pressed={vote === 'up'}
        onClick={() => choose('up')}
      >
        <ThumbsUp size={15} strokeWidth={1.8} aria-hidden="true" />
      </button>
      <button
        type="button"
        aria-label="Bad reply"
        aria-pressed={vote === 'down'}
        onClick={() => choose('down')}
      >
        <ThumbsDown size={15} strokeWidth={1.8} aria-hidden="true" />
      </button>
      {quiet !== null && (
        <button type="button" aria-pressed={quiet} onClick={toggleQuiet}>
          <BellOff size={15} strokeWidth={1.8} aria-hidden="true" />
          {quiet ? 'Quiet · undo' : 'Quiet this topic'}
        </button>
      )}
    </div>
  );
}

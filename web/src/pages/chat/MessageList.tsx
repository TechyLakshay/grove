import { AlarmClock, Paperclip, ThumbsDown, ThumbsUp } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { saveVote } from '../../api/client';
import type { StreamEvent, Vote } from '../../api/types';
import { Markdown } from '../../components/Markdown';
import { Skeleton } from '../../components/ui';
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
          <p>Ask {appearance.name} anything, or tell it what to do.</p>
          <div className="chat__suggestions">
            {SUGGESTIONS.map((suggestion) => (
              <button
                key={suggestion}
                type="button"
                className="chat__suggestion"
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
          name={appearance.name}
          onEvent={onEvent}
          onApprovalSettled={onApprovalSettled}
        />
      ))}
      {waitingForFirstWord && (
        <div className="bubble bubble--assistant bubble--typing" aria-label="Grove is writing">
          <span />
          <span />
          <span />
        </div>
      )}
      <div ref={endRef} />
    </div>
  );
}

type ChatItemViewProps = {
  item: ChatItem;
  name: string;
  onEvent: (event: StreamEvent) => void;
  onApprovalSettled: (approvalId: number, completed: boolean) => void;
};

function ChatItemView({ item, name, onEvent, onApprovalSettled }: ChatItemViewProps) {
  switch (item.kind) {
    case 'user':
      return <div className="bubble bubble--user">{item.text}</div>;
    case 'assistant':
      return (
        <div className="bubble bubble--assistant">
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
            <VoteButtons messageId={item.messageId} savedVote={item.vote ?? null} />
          )}
        </div>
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

/** 👍 and 👎 under a reply; Grove learns from them. */
function VoteButtons({ messageId, savedVote }: { messageId: number; savedVote: Vote | null }) {
  const [vote, setVote] = useState(savedVote);

  const choose = (chosen: Vote) => {
    setVote(chosen);
    // Not saved: show the old vote again, so the button never claims something untrue.
    saveVote(messageId, chosen).catch(() => setVote(vote));
  };

  return (
    <div className="votes">
      <button
        type="button"
        aria-label="Good reply"
        aria-pressed={vote === 'up'}
        onClick={() => choose('up')}
      >
        <ThumbsUp size={14} strokeWidth={2} aria-hidden="true" />
      </button>
      <button
        type="button"
        aria-label="Bad reply"
        aria-pressed={vote === 'down'}
        onClick={() => choose('down')}
      >
        <ThumbsDown size={14} strokeWidth={2} aria-hidden="true" />
      </button>
    </div>
  );
}

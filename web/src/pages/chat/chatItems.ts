// What the chat shows, as a plain list, and how each streamed event changes it.
// Kept free of React so it is easy to read and test.
import type { ActionCard, ApprovalItem, ChatMessage, StreamEvent, Vote } from '../../api/types';

export type ChatItem =
  | { kind: 'user'; key: string; text: string }
  | {
      kind: 'assistant';
      key: string;
      text: string;
      attachments: string[];
      // Known for saved messages; one written just now has none.
      createdAt?: string;
      // Known once the reply is saved; only then can it be voted on.
      messageId?: number;
      vote?: Vote | null;
      // Only for a check-in: whether its topic is silenced.
      quiet?: boolean | null;
    }
  | {
      kind: 'approval';
      key: string;
      approvalId: number;
      card: ActionCard;
      canAlwaysAllow: boolean;
      decided: boolean;
    }
  | { kind: 'notice'; key: string; text: string }
  | { kind: 'scheduled'; key: string; text: string };

let keyCounter = 0;

/** A unique React key for a new item. */
export function newKey(prefix: string): string {
  keyCounter += 1;
  return `${prefix}-${keyCounter}`;
}

/** The items for a saved conversation, with its still-waiting approvals at the end. */
export function itemsFromHistory(
  messages: ChatMessage[],
  pendingApprovals: ApprovalItem[],
): ChatItem[] {
  const fromMessages: ChatItem[] = messages.map((message): ChatItem => {
    const key = `message-${message.id}`;
    if (message.role === 'user') return { kind: 'user', key, text: message.content };
    if (message.role === 'scheduled') return { kind: 'scheduled', key, text: message.content };
    return {
      kind: 'assistant',
      key,
      text: message.content,
      attachments: [],
      createdAt: message.created_at,
      messageId: message.id,
      vote: message.vote,
      quiet: message.quiet,
    };
  });
  const fromApprovals: ChatItem[] = pendingApprovals.map((approval) => ({
    kind: 'approval',
    key: `approval-${approval.id}`,
    approvalId: approval.id,
    card: approval.card,
    canAlwaysAllow: approval.can_always_allow,
    decided: false,
  }));
  return [...fromMessages, ...fromApprovals];
}

/** Returns the items after one streamed event; events that add nothing leave them unchanged. */
export function applyStreamEvent(items: ChatItem[], event: StreamEvent): ChatItem[] {
  switch (event.event) {
    case 'token':
      return updateReply(items, (reply) => ({ ...reply, text: reply.text + event.data }));
    case 'attachment':
      return updateReply(items, (reply) => ({
        ...reply,
        attachments: [...reply.attachments, event.data.caption],
      }));
    case 'saved':
      return updateReply(items, (reply) => ({ ...reply, messageId: event.data.message_id }));
    case 'approval':
      if (
        items.some((item) => item.kind === 'approval' && item.approvalId === event.data.approval_id)
      ) {
        return items;
      }
      return [
        ...items,
        {
          kind: 'approval',
          key: newKey('approval'),
          approvalId: event.data.approval_id,
          card: event.data.card,
          canAlwaysAllow: event.data.can_always_allow,
          decided: false,
        },
      ];
    default:
      return items;
  }
}

type Reply = Extract<ChatItem, { kind: 'assistant' }>;

/** Changes the reply being written, starting a new one if the last item isn't a reply. */
function updateReply(items: ChatItem[], change: (reply: Reply) => Reply): ChatItem[] {
  const last = items.at(-1);
  if (last?.kind === 'assistant') return [...items.slice(0, -1), change(last)];
  const fresh: Reply = { kind: 'assistant', key: newKey('reply'), text: '', attachments: [] };
  return [...items, change(fresh)];
}

/** Marks an approval card as decided. */
export function markDecided(items: ChatItem[], approvalId: number): ChatItem[] {
  return items.map((item) =>
    item.kind === 'approval' && item.approvalId === approvalId ? { ...item, decided: true } : item,
  );
}

/** Adds a user message or a notice line. */
export function addItem(items: ChatItem[], kind: 'user' | 'notice', text: string): ChatItem[] {
  return [...items, { kind, key: newKey(kind), text }];
}

/** Things to ask, offered in an empty chat. */
export const SUGGESTIONS = [
  'Plan my day around my calendar',
  'Anything important in my email?',
  'Remind me to call the bank at 5',
  'What are my to-dos for today?',
];

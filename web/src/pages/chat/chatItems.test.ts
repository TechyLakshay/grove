import { describe, expect, it } from 'vitest';
import type { StreamEvent } from '../../api/types';
import { addItem, applyStreamEvent, itemsFromHistory, type ChatItem } from './chatItems';

describe('applyStreamEvent', () => {
  it('grows one reply from tokens, then starts a new one after an approval card', () => {
    let items: ChatItem[] = addItem([], 'user', 'Reply to HR');
    items = applyStreamEvent(items, { event: 'token', data: 'Here is ' });
    items = applyStreamEvent(items, { event: 'token', data: 'a draft.' });
    items = applyStreamEvent(items, { event: 'saved', data: { message_id: 4 } });
    items = applyStreamEvent(items, { event: 'attachment', data: { caption: 'draft.txt' } });
    items = applyStreamEvent(items, {
      event: 'approval',
      data: {
        approval_id: 9,
        card: { title: 'Send email', app: 'Gmail', fields: [], text: null },
        can_always_allow: true,
      },
    });
    items = applyStreamEvent(items, { event: 'token', data: 'Waiting.' });

    expect(items.map((item) => item.kind)).toEqual(['user', 'assistant', 'approval', 'assistant']);
    expect(items[1]).toMatchObject({
      text: 'Here is a draft.',
      attachments: ['draft.txt'],
      messageId: 4,
    });
    expect(items[3]).toMatchObject({ text: 'Waiting.' });
  });

  it('does not add the same approval twice', () => {
    const approval = {
      event: 'approval',
      data: {
        approval_id: 9,
        card: { title: 'Send', app: 'Gmail', fields: [], text: null },
        can_always_allow: true,
      },
    } satisfies StreamEvent;
    const items = applyStreamEvent(applyStreamEvent([], approval), approval);
    expect(items).toHaveLength(1);
  });
});

describe('scheduled runs in history', () => {
  it('shows a job Grove ran on schedule as a label, not as a message the owner typed', () => {
    const items = itemsFromHistory(
      [
        {
          id: 7,
          role: 'scheduled',
          content: 'Send the best thought of the day.',
          created_at: '2026-12-18T13:01:00+05:30',
          vote: null,
          quiet: null,
        },
      ],
      [],
    );
    expect(items).toEqual([
      { kind: 'scheduled', key: 'message-7', text: 'Send the best thought of the day.' },
    ]);
  });
});

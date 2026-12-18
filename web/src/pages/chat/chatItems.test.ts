import { describe, expect, it } from 'vitest';
import { addItem, applyStreamEvent, type ChatItem } from './chatItems';

describe('applyStreamEvent', () => {
  it('grows one reply from tokens, then starts a new one after an approval card', () => {
    let items: ChatItem[] = addItem([], 'user', 'Reply to HR');
    items = applyStreamEvent(items, { event: 'token', data: 'Here is ' });
    items = applyStreamEvent(items, { event: 'token', data: 'a draft.' });
    items = applyStreamEvent(items, { event: 'attachment', data: { caption: 'draft.txt' } });
    items = applyStreamEvent(items, {
      event: 'approval',
      data: { approval_id: 9, summary: 'Send email' },
    });
    items = applyStreamEvent(items, { event: 'token', data: 'Waiting.' });

    expect(items.map((item) => item.kind)).toEqual(['user', 'assistant', 'approval', 'assistant']);
    expect(items[1]).toMatchObject({ text: 'Here is a draft.', attachments: ['draft.txt'] });
    expect(items[3]).toMatchObject({ text: 'Waiting.' });
  });

  it('does not add the same approval twice', () => {
    const approval = { event: 'approval', data: { approval_id: 9, summary: 'Send' } } as const;
    const items = applyStreamEvent(applyStreamEvent([], approval), approval);
    expect(items).toHaveLength(1);
  });
});

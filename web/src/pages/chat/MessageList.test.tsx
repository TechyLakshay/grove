import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { saveQuiet, saveVote } from '../../api/client';
import { MessageList } from './MessageList';

vi.mock('../../api/client', () => ({ saveQuiet: vi.fn(), saveVote: vi.fn() }));
vi.mock('../../app/appData', () => ({ useAppData: () => ({ appearance: { name: 'Grove' } }) }));

it('saves a vote on a reply, and takes it back when saving fails', async () => {
  vi.mocked(saveVote).mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error('offline'));
  render(
    <MessageList
      items={[{ kind: 'assistant', key: 'a', text: 'Hi', attachments: [], messageId: 4 }]}
      loading={false}
      streaming={false}
      onEvent={vi.fn()}
      onApprovalSettled={vi.fn()}
      onSuggestion={vi.fn()}
    />,
  );
  const good = screen.getByRole('button', { name: 'Good reply' });
  const bad = screen.getByRole('button', { name: 'Bad reply' });

  await userEvent.click(good);
  expect(saveVote).toHaveBeenCalledWith(4, 'up');
  expect(good).toHaveAttribute('aria-pressed', 'true');

  await userEvent.click(bad);
  await waitFor(() => expect(good).toHaveAttribute('aria-pressed', 'true'));
  expect(bad).toHaveAttribute('aria-pressed', 'false');
});

it('offers "quiet this topic" only under a check-in, and can undo it', async () => {
  vi.mocked(saveQuiet).mockResolvedValue(undefined);
  const reply = { kind: 'assistant' as const, text: 'Hi', attachments: [] };
  render(
    <MessageList
      items={[
        { ...reply, key: 'a', messageId: 4, quiet: null },
        { ...reply, key: 'b', messageId: 5, quiet: false },
      ]}
      loading={false}
      streaming={false}
      onEvent={vi.fn()}
      onApprovalSettled={vi.fn()}
      onSuggestion={vi.fn()}
    />,
  );

  await userEvent.click(screen.getByRole('button', { name: 'Quiet this topic' }));
  await userEvent.click(screen.getByRole('button', { name: 'Quiet · undo' }));

  expect(vi.mocked(saveQuiet).mock.calls).toEqual([
    [5, true],
    [5, false],
  ]);
});

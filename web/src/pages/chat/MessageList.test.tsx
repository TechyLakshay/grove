import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { saveVote } from '../../api/client';
import { MessageList } from './MessageList';

vi.mock('../../api/client', () => ({ saveVote: vi.fn() }));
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

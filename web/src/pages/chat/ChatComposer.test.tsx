import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { ChatComposer } from './ChatComposer';

function renderComposer(autoApprove: boolean, onAutoApproveChange = vi.fn()) {
  render(
    <ChatComposer
      name="Grove"
      streaming={false}
      autoApprove={autoApprove}
      onAutoApproveChange={onAutoApproveChange}
      onSend={vi.fn()}
      onStop={vi.fn()}
    />,
  );
  return onAutoApproveChange;
}

describe('ChatComposer Ask / Auto switch', () => {
  it('shows Ask by default and turns Auto on when clicked', async () => {
    const onAutoApproveChange = renderComposer(false);

    const button = screen.getByRole('button', { name: 'Ask: actions wait for you' });
    expect(button).toHaveAttribute('aria-pressed', 'false');
    await userEvent.click(button);

    expect(onAutoApproveChange).toHaveBeenCalledWith(true);
  });

  it('shows Auto when on and turns it off when clicked', async () => {
    const onAutoApproveChange = renderComposer(true);

    await userEvent.click(screen.getByRole('button', { name: 'Auto: actions run without asking' }));

    expect(onAutoApproveChange).toHaveBeenCalledWith(false);
  });
});

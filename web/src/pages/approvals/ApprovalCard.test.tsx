import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { CSRF_HEADER, CSRF_VALUE } from '../../api/types';
import { jsonResponse, sseResponse } from '../../test/streams';
import { ApprovalCard } from './ApprovalCard';
import { actionVerb } from './approvalText';

afterEach(() => {
  vi.unstubAllGlobals();
});

function renderCard(onEvent = vi.fn(), onSettled = vi.fn()) {
  render(
    <ApprovalCard
      approvalId={5}
      card={{
        title: 'Send an email',
        app: 'Gmail',
        fields: [{ label: 'To', value: 'hr@example.com', is_long: false }],
        text: null,
      }}
      canAlwaysAllow
      onEvent={onEvent}
      onSettled={onSettled}
    />,
  );
  return { onEvent, onSettled };
}

describe('ApprovalCard', () => {
  it('calls the decision endpoint when Approve is clicked and streams the rest of the reply', async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValue(
        sseResponse([
          'event: token\ndata: "Sent."\n\n',
          'event: done\ndata: {"conversation_id": 2}\n\n',
        ]),
      );
    vi.stubGlobal('fetch', fetchMock);
    const { onEvent, onSettled } = renderCard();

    await userEvent.click(screen.getByRole('button', { name: 'Approve & send' }));

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/approvals/5');
    expect(init?.method).toBe('POST');
    expect(init?.body).toBe(JSON.stringify({ approved: true, always: false }));
    expect((init?.headers as Record<string, string>)[CSRF_HEADER]).toBe(CSRF_VALUE);
    expect(onEvent).toHaveBeenCalledWith({ event: 'token', data: 'Sent.' });
    expect(onSettled).toHaveBeenCalledWith(true, true);
    expect(await screen.findByText('Approved')).toBeInTheDocument();
  });

  it('sends approved: false when Reject is clicked', async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValue(sseResponse(['event: done\ndata: {"conversation_id": 2}\n\n']));
    vi.stubGlobal('fetch', fetchMock);
    renderCard();

    await userEvent.click(screen.getByRole('button', { name: 'Reject' }));

    expect(fetchMock.mock.calls[0][1]?.body).toBe(
      JSON.stringify({ approved: false, always: false }),
    );
    expect(await screen.findByText('Rejected · nothing was done')).toBeInTheDocument();
  });

  it('approves and stops asking when Always allow is clicked', async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValue(sseResponse(['event: done\ndata: {"conversation_id": 2}\n\n']));
    vi.stubGlobal('fetch', fetchMock);
    const { onSettled } = renderCard();

    await userEvent.click(screen.getByRole('button', { name: 'Always allow' }));

    expect(fetchMock.mock.calls[0][1]?.body).toBe(JSON.stringify({ approved: true, always: true }));
    expect(onSettled).toHaveBeenCalledWith(true, true);
    expect(await screen.findByText(/won't ask again/)).toBeInTheDocument();
  });

  it('shows the server detail when the action was already decided', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn<typeof fetch>()
        .mockResolvedValue(jsonResponse(409, { detail: 'This was already decided.' })),
    );
    renderCard();

    await userEvent.click(screen.getByRole('button', { name: 'Approve & send' }));

    expect(await screen.findByText('This was already decided.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Approve & send' })).toBeNull();
  });

  it('shows the summary as plain text', () => {
    render(
      <ApprovalCard
        approvalId={1}
        card={{
          title: 'Save note',
          app: 'Grove',
          fields: [],
          text: '<img src=x onerror=alert(1)>',
        }}
        canAlwaysAllow
      />,
    );
    expect(screen.getByText('<img src=x onerror=alert(1)>')).toBeInTheDocument();
    expect(document.querySelector('img')).toBeNull();
  });
});

describe('actionVerb', () => {
  it('guesses the verb from the action', () => {
    expect(actionVerb('gmail_send_email')).toBe('send');
    expect(actionVerb('Add event: Gym on Saturday')).toBe('add');
    expect(actionVerb('docs_delete_document')).toBe('delete');
    expect(actionVerb('Something else')).toBe('continue');
  });

  it('hides "Always allow" where it would change nothing', () => {
    render(
      <ApprovalCard
        approvalId={1}
        card={{ title: 'Save note', app: 'Grove', fields: [], text: 'Send' }}
        canAlwaysAllow={false}
      />,
    );
    expect(screen.queryByRole('button', { name: 'Always allow' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reject' })).toBeInTheDocument();
  });
});

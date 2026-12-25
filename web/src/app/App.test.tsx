// A smoke test: every page renders with fake API data and shows its heading.
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Appearance, Today } from '../api/types';
import { jsonResponse, sseResponse } from '../test/streams';
import { App } from './App';
import { ThemeProvider } from './theme';

const appearance: Appearance = { name: 'Juniper', kind: 'fox', color: '#3BA9F5' };
const now = '2026-12-15T09:00:00+05:30';
const approval = {
  id: 5,
  conversation_id: 3,
  app: 'Gmail',
  tool_name: 'gmail_send_email',
  summary: 'Send email to hr@example.com',
  can_always_allow: true,
  status: 'pending',
  created_at: now,
  decided_at: null,
};
const todo = {
  id: 1,
  title: 'Pay the electricity bill',
  notes: null,
  status: 'open',
  due_label: 'today',
  due_on: '2026-12-15',
  overdue: false,
  created_at: now,
  closed_at: null,
};
const schedule = {
  id: 2,
  kind: 'brief',
  title: 'Morning brief',
  when_text: 'every day at 8',
  repeat: 'daily',
  next_run_at: '2026-12-16T08:00:00+05:30',
  status: 'active',
  last_run: { status: 'ok', finished_at: now },
  is_webhook: false,
};
const today: Today = {
  now,
  appearance,
  todos_due: [todo as Today['todos_due'][number]],
  open_todo_count: 4,
  pending_approvals: [approval],
  upcoming: [schedule as Today['upcoming'][number]],
};

const ROUTES: Record<string, unknown> = {
  '/api/session': { authenticated: true, password_set: true },
  '/api/appearance': appearance,
  '/api/today': today,
  '/api/conversations': [{ id: 3, channel: 'web', title: 'Replied to HR', updated_at: now }],
  '/api/conversations/3/messages': [
    { id: 1, role: 'user', content: 'Any unread mail?', created_at: now },
    { id: 2, role: 'assistant', content: 'Two unread, **one** needs you.', created_at: now },
  ],
  '/api/approvals?status=pending': [approval],
  '/api/approvals?status=decided': [],
  '/api/todos?status=open': [todo],
  '/api/todos?status=closed': [],
  '/api/schedules': [schedule],
  '/api/notifications': {
    unread: 1,
    worker_running: false,
    items: [
      {
        id: 7,
        text: 'Rahul needs the contract signed by 5.',
        conversation_id: 3,
        created_at: now,
        is_read: false,
      },
    ],
  },
  '/api/activity?limit=50': [
    {
      id: 9,
      created_at: now,
      app: 'Gmail',
      action: 'gmail search',
      access: 'read',
      status: 'ok',
      duration_ms: 120,
    },
  ],
  '/api/memories': [
    { id: 4, content: 'Rides a motorbike to work', kind: 'semantic', created_at: now },
  ],
  '/api/profile': { about: 'Keep replies short.', preferences: [{ key: 'tone', value: 'short' }] },
  '/api/connectors': [
    {
      name: 'google',
      description: 'Gmail, Calendar and Docs',
      state: 'disabled',
      tools: [{ name: 'gmail_search', read_only: true }],
    },
  ],
  '/api/health': { status: 'ok', database: 'ok', redis: 'ok', worker: 'running' },
};

function fakeFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const url = String(input);
  if (url === '/api/chat' && init?.method === 'POST') {
    return Promise.resolve(
      sseResponse([
        'event: conversation\ndata: {"conversation_id": 8}\n\n',
        'event: token\ndata: "Hello from Grove"\n\n',
        'event: done\ndata: {"conversation_id": 8}\n\n',
      ]),
    );
  }
  if (init?.method === 'DELETE') return Promise.resolve(new Response(null, { status: 204 }));
  if (url in ROUTES) return Promise.resolve(jsonResponse(200, ROUTES[url]));
  return Promise.resolve(jsonResponse(404, { detail: `No fake answer for ${url}` }));
}

function renderAt(path: string, state?: unknown) {
  return render(
    <ThemeProvider>
      <MemoryRouter initialEntries={[{ pathname: path, state }]}>
        <App />
      </MemoryRouter>
    </ThemeProvider>,
  );
}

beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn(fakeFetch));
  vi.stubGlobal('matchMedia', () => ({ matches: false }));
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('every page renders with API data', () => {
  const pages: [string, string][] = [
    ['/', 'What should we get done today?'],
    ['/approvals', 'Approvals'],
    ['/todos', 'To-dos'],
    ['/schedules', 'Schedules'],
    ['/activity', 'Activity'],
    ['/memories', 'Memories'],
    ['/connectors', 'Connectors'],
    ['/settings', 'Settings'],
    ['/customize', 'Customize your Grove'],
  ];
  it.each(pages)('%s', async (path, heading) => {
    renderAt(path);
    expect(await screen.findByRole('heading', { level: 1, name: heading })).toBeInTheDocument();
  });

  it('shows real data on the pages', async () => {
    renderAt('/todos');
    expect(await screen.findByText('Pay the electricity bill')).toBeInTheDocument();
    expect(screen.getAllByText('Juniper').length).toBeGreaterThan(0);
  });

  it('opens a saved conversation', async () => {
    renderAt('/chat/3');
    expect(await screen.findByText('Any unread mail?')).toBeInTheDocument();
    expect(screen.getByText('one').tagName).toBe('STRONG');
    expect(await screen.findByRole('button', { name: 'Approve & send' })).toBeInTheDocument();
    // An approval is open, so the mascot looks at it and waits.
    expect(document.querySelector('.chat__agent .mascot')?.className).toContain('mascot--waiting');
  });

  it('sends the message typed on Home and streams the reply', async () => {
    renderAt('/chat', { draft: 'Hello' });
    expect(await screen.findByText('Hello from Grove')).toBeInTheDocument();
    const chatCalls = vi.mocked(fetch).mock.calls.filter(([url]) => url === '/api/chat');
    expect(chatCalls).toHaveLength(1);
  });

  it('deletes a chat from the sidebar only after "Are you sure?"', async () => {
    renderAt('/chat/3');
    fireEvent.click(await screen.findByRole('button', { name: 'Delete chat: Replied to HR' }));
    expect(screen.getByText('Delete this chat?')).toBeInTheDocument();
    const deletesBefore = vi
      .mocked(fetch)
      .mock.calls.filter(([, init]) => init?.method === 'DELETE');
    expect(deletesBefore).toHaveLength(0);

    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));

    await waitFor(() => {
      const deletes = vi.mocked(fetch).mock.calls.filter(([, init]) => init?.method === 'DELETE');
      expect(deletes).toHaveLength(1);
      const [url, init] = deletes[0];
      expect(url).toBe('/api/conversations/3');
      expect((init?.headers as Record<string, string>)['X-Grove-Request']).toBe('1');
    });
  });

  it('can delete all chats at once', async () => {
    renderAt('/');
    fireEvent.click(await screen.findByRole('button', { name: 'Delete all chats' }));
    expect(screen.getByText('Delete all chats?')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    await waitFor(() => {
      const deletes = vi.mocked(fetch).mock.calls.filter(([, init]) => init?.method === 'DELETE');
      expect(deletes.map(([url]) => url)).toEqual(['/api/conversations']);
    });
  });

  it('shows what Grove said unasked behind the bell, and marks it read', async () => {
    renderAt('/todos');
    // One bell in the sidebar, one in the phone's top bar; CSS shows only one of them.
    const [bell] = await screen.findAllByRole('button', { name: 'Notifications, 1 new' });
    expect(document.title).toBe('(1) Grove');
    fireEvent.click(bell);

    const news = await screen.findByText('Rahul needs the contract signed by 5.');
    expect(news.closest('a')).toHaveAttribute('href', '/chat/3');
    expect(screen.getByRole('alert')).toHaveTextContent('background worker is off');
    expect(fetch).toHaveBeenCalledWith(
      '/api/notifications/read',
      expect.objectContaining({ method: 'POST', body: '{"up_to_id":7}' }),
    );
  });

  it('sends a signed-out visitor to the login page', async () => {
    ROUTES['/api/session'] = { authenticated: false, password_set: true };
    renderAt('/todos');
    expect(await screen.findByRole('heading', { name: 'Welcome back' })).toBeInTheDocument();
    ROUTES['/api/session'] = { authenticated: true, password_set: true };
  });
});

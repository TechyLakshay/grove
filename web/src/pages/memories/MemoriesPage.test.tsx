import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, expect, it, vi } from 'vitest';
import * as client from '../../api/client';
import type { MemoryItem } from '../../api/types';
import { MemoriesPage } from './MemoriesPage';

vi.mock('../../api/client');
vi.mock('../../app/AppShell', () => ({
  PageFrame: ({ children }: { children: React.ReactNode }) => <main>{children}</main>,
}));

const TEA: MemoryItem = {
  id: 1,
  content: 'Owner drinks tea',
  kind: 'semantic',
  created_at: '2026-12-20T10:00:00+05:30',
  pinned: false,
  conversation_id: 8,
};

beforeEach(() => {
  vi.mocked(client.getProfile).mockResolvedValue({ about: '', preferences: [] });
  vi.mocked(client.getMemories).mockResolvedValue([TEA]);
  vi.mocked(client.getSkills).mockResolvedValue([
    { id: 'weekly-email', name: 'Weekly email', when: 'weekly', steps: ['Write it.'] },
  ]);
  vi.mocked(client.changeMemory).mockImplementation((_id, change) =>
    Promise.resolve({ ...TEA, ...change }),
  );
  render(<MemoriesPage />, { wrapper: MemoryRouter });
});

it('edits and pins a memory, and links to the chat it came from', async () => {
  await userEvent.click(await screen.findByRole('button', { name: 'Edit: Owner drinks tea' }));
  const field = screen.getByRole('textbox', { name: 'Memory text' });
  await userEvent.clear(field);
  await userEvent.type(field, 'Owner drinks coffee');
  await userEvent.click(screen.getByRole('button', { name: 'Save memory' }));

  expect(client.changeMemory).toHaveBeenLastCalledWith(1, { content: 'Owner drinks coffee' });
  expect(screen.getByRole('link', { name: 'this chat' })).toHaveAttribute('href', '/chat/8');

  await userEvent.click(await screen.findByRole('button', { name: 'Pin: Owner drinks coffee' }));
  expect(client.changeMemory).toHaveBeenLastCalledWith(1, { pinned: true });
});

it('shows what a skill does', async () => {
  expect(await screen.findByText('Weekly email')).toBeInTheDocument();
  expect(screen.getByText('Write it.')).toBeInTheDocument();
});

import { afterEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse, sseResponse } from '../test/streams';
import {
  ApiError,
  addTodo,
  deleteMemory,
  getTodos,
  login,
  saveProfile,
  sendChatMessage,
  setUnauthorizedHandler,
} from './client';
import { CSRF_HEADER, CSRF_VALUE } from './types';

function mockFetch(...responses: Response[]) {
  const fetchMock = vi.fn<typeof fetch>();
  for (const response of responses) fetchMock.mockResolvedValueOnce(response);
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function headersOf(fetchMock: ReturnType<typeof mockFetch>, call = 0): Record<string, string> {
  return fetchMock.mock.calls[call][1]?.headers as Record<string, string>;
}

afterEach(() => {
  vi.unstubAllGlobals();
  setUnauthorizedHandler(() => {});
});

describe('the API client', () => {
  it('sends the CSRF header on POST, PUT and DELETE but not on GET', async () => {
    const todo = { id: 1, title: 'Renew passport' };
    const fetchMock = mockFetch(
      jsonResponse(200, []),
      jsonResponse(200, todo),
      jsonResponse(200, { about: 'Hi', preferences: [] }),
      new Response(null, { status: 204 }),
    );
    await getTodos('open');
    await addTodo('Renew passport', 'Friday');
    await saveProfile('Hi');
    await deleteMemory(7);

    expect(headersOf(fetchMock, 0)[CSRF_HEADER]).toBeUndefined();
    for (const call of [1, 2, 3]) expect(headersOf(fetchMock, call)[CSRF_HEADER]).toBe(CSRF_VALUE);
    expect(fetchMock.mock.calls.map((call) => call[1]?.method)).toEqual([
      'GET',
      'POST',
      'PUT',
      'DELETE',
    ]);
    expect(fetchMock.mock.calls[1][1]?.body).toBe(
      JSON.stringify({ title: 'Renew passport', due_text: 'Friday' }),
    );
    for (const call of fetchMock.mock.calls) expect(call[1]?.credentials).toBe('same-origin');
  });

  it('calls the sign-out handler on 401 and throws the server detail', async () => {
    const onUnauthorized = vi.fn();
    setUnauthorizedHandler(onUnauthorized);
    mockFetch(jsonResponse(401, { detail: 'Please sign in.' }));

    const error = await getTodos('open').catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(401);
    expect((error as ApiError).message).toBe('Please sign in.');
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
  });

  it('lets the login form handle a wrong password itself', async () => {
    const onUnauthorized = vi.fn();
    setUnauthorizedHandler(onUnauthorized);
    mockFetch(jsonResponse(401, { detail: 'Wrong password.' }));

    await expect(login('nope')).rejects.toMatchObject({ status: 401 });
    expect(onUnauthorized).not.toHaveBeenCalled();
  });

  it('shows the detail of a 429 answer', async () => {
    mockFetch(jsonResponse(429, { detail: 'Too many tries. Wait a minute.' }));
    await expect(login('again')).rejects.toThrow('Too many tries. Wait a minute.');
  });

  it('streams a chat reply and reports whether it finished', async () => {
    const fetchMock = mockFetch(
      sseResponse([
        'event: token\ndata: "Hi"\n\n',
        'event: done\ndata: {"conversation_id": 4}\n\n',
      ]),
    );
    const onEvent = vi.fn();
    const finished = await sendChatMessage('Hello', null, onEvent);

    expect(finished).toBe(true);
    expect(onEvent).toHaveBeenCalledWith({ event: 'token', data: 'Hi' });
    expect(fetchMock.mock.calls[0][0]).toBe('/api/chat');
    expect(fetchMock.mock.calls[0][1]?.body).toBe(
      JSON.stringify({ message: 'Hello', conversation_id: null, auto_approve: false }),
    );
    expect(headersOf(fetchMock)[CSRF_HEADER]).toBe(CSRF_VALUE);
  });
});

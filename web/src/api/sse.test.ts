import { describe, expect, it } from 'vitest';
import { streamOf } from '../test/streams';
import { readEventStream, SseParser } from './sse';
import type { StreamEvent } from './types';

describe('SseParser', () => {
  it('keeps an event split across chunks until it is complete', () => {
    const parser = new SseParser();
    expect(parser.push('event: tok')).toEqual([]);
    expect(parser.push('en\ndata: "Hel')).toEqual([]);
    expect(parser.push('lo"\n\nevent: token\ndata: "!"\n')).toEqual([
      { event: 'token', data: '"Hello"' },
    ]);
    expect(parser.push('\n')).toEqual([{ event: 'token', data: '"!"' }]);
  });

  it('joins several data lines with a newline', () => {
    const parser = new SseParser();
    const events = parser.push(
      'event: approval\ndata: {"approval_id": 5,\ndata: "summary": "Send"}\n\n',
    );
    expect(events).toEqual([{ event: 'approval', data: '{"approval_id": 5,\n"summary": "Send"}' }]);
    expect(JSON.parse(events[0].data)).toEqual({ approval_id: 5, summary: 'Send' });
  });

  it('handles CRLF line endings and ignores comments', () => {
    const parser = new SseParser();
    expect(
      parser.push(': keep-alive\r\n\r\nevent: done\r\ndata: {"conversation_id": 3}\r\n\r\n'),
    ).toEqual([{ event: 'done', data: '{"conversation_id": 3}' }]);
  });
});

describe('readEventStream', () => {
  it('parses events and reports a finished stream', async () => {
    const events: StreamEvent[] = [];
    const body = streamOf([
      'event: conversation\ndata: {"conversation_id": 12}\n\n',
      'event: token\ndata: "Hi',
      ' there"\n\nevent: token\ndata: "\\nline two"\n\n',
      'event: done\ndata: {"conversation_id": 12}\n\n',
    ]);
    const finished = await readEventStream(body, (event) => events.push(event));
    expect(finished).toBe(true);
    expect(events).toEqual([
      { event: 'conversation', data: { conversation_id: 12 } },
      { event: 'token', data: 'Hi there' },
      { event: 'token', data: '\nline two' },
      { event: 'done', data: { conversation_id: 12 } },
    ]);
  });

  it('reports a stream that ends without done', async () => {
    const events: StreamEvent[] = [];
    const body = streamOf([
      'event: token\ndata: "Half a rep',
      'ly"\n\n',
      'event: token\ndata: "!"',
    ]);
    const finished = await readEventStream(body, (event) => events.push(event));
    expect(finished).toBe(false);
    // The last event had no blank line after it but is still delivered.
    expect(events.map((event) => event.data)).toEqual(['Half a reply', '!']);
  });

  it('skips unknown events and broken JSON', async () => {
    const events: StreamEvent[] = [];
    const body = streamOf([
      'event: ping\ndata: {}\n\n',
      'event: token\ndata: not json\n\n',
      'event: done\ndata: {"conversation_id": 1}\n\n',
    ]);
    await readEventStream(body, (event) => events.push(event));
    expect(events).toEqual([{ event: 'done', data: { conversation_id: 1 } }]);
  });
});

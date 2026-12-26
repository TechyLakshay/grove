// A small Server-Sent Events reader. EventSource only does GET, and Grove's chat stream is a
// POST, so we read the response body ourselves and split it into events.
import type { StreamEvent } from './types';

/** One event as it appears on the wire, before its data is parsed. */
export type RawEvent = { event: string; data: string };

const STREAM_EVENT_NAMES = new Set([
  'conversation',
  'token',
  'attachment',
  'saved',
  'approval',
  'done',
]);

/** Turns pieces of text into whole events; keeps an unfinished event until the rest arrives. */
export class SseParser {
  private buffer = '';

  /** Adds a piece of text and returns every event it completed. */
  push(text: string): RawEvent[] {
    this.buffer += text.replace(/\r\n?/g, '\n');
    const blocks = this.buffer.split('\n\n');
    // The last block has no blank line after it yet, so it may still be growing.
    this.buffer = blocks.pop() ?? '';
    return blocks.map(parseBlock).filter((event): event is RawEvent => event !== null);
  }

  /** Returns the last event if the stream ended without a final blank line. */
  finish(): RawEvent[] {
    const rest = this.buffer;
    this.buffer = '';
    const event = parseBlock(rest);
    return event === null ? [] : [event];
  }
}

/** Reads the `event:` and `data:` lines of one block; several data lines join with newlines. */
function parseBlock(block: string): RawEvent | null {
  let event = 'message';
  const dataLines: string[] = [];
  for (const line of block.split('\n')) {
    if (line === '' || line.startsWith(':')) continue;
    const colon = line.indexOf(':');
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? '' : line.slice(colon + 1);
    if (value.startsWith(' ')) value = value.slice(1);
    if (field === 'event') event = value;
    if (field === 'data') dataLines.push(value);
  }
  if (dataLines.length === 0) return null;
  return { event, data: dataLines.join('\n') };
}

/** Parses an event's JSON data; unknown events or broken JSON give null so they are skipped. */
export function toStreamEvent(raw: RawEvent): StreamEvent | null {
  if (!STREAM_EVENT_NAMES.has(raw.event)) return null;
  try {
    return { event: raw.event, data: JSON.parse(raw.data) } as StreamEvent;
  } catch {
    return null;
  }
}

/**
 * Reads a whole SSE body and calls onEvent for each event.
 * Resolves true if the server sent `done`, false if the stream stopped part way.
 */
export async function readEventStream(
  body: ReadableStream<Uint8Array>,
  onEvent: (event: StreamEvent) => void,
): Promise<boolean> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  const parser = new SseParser();
  let sawDone = false;
  const handle = (raws: RawEvent[]) => {
    for (const raw of raws) {
      const event = toStreamEvent(raw);
      if (event === null) continue;
      if (event.event === 'done') sawDone = true;
      onEvent(event);
    }
  };
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    handle(parser.push(decoder.decode(value, { stream: true })));
  }
  handle(parser.push(decoder.decode()));
  handle(parser.finish());
  return sawDone;
}

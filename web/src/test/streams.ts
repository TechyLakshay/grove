// Helpers for tests that need a fake server answer.

/** A readable body that delivers the given text pieces one by one. */
export function streamOf(pieces: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const piece of pieces) controller.enqueue(encoder.encode(piece));
      controller.close();
    },
  });
}

/** A fake fetch answer with a JSON body. */
export function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

/** A fake fetch answer that streams Server-Sent Events. */
export function sseResponse(pieces: string[]): Response {
  return new Response(streamOf(pieces), {
    status: 200,
    headers: { 'Content-Type': 'text/event-stream' },
  });
}

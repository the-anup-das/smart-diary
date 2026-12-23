import http from "node:http";
import https from "node:https";
import { Readable } from "node:stream";
import type { NextRequest } from "next/server";

const BACKEND_URL = process.env.INTERNAL_BACKEND_URL || process.env.NEXT_PUBLIC_API_URL || 'http://127.0.0.1:8000';

// As long as the rewrite in next.config.ts waits. A model on somebody's own machine can take minutes for its first word.
const SILENT_FOR_MS = 15 * 60_000;

// They belong to one connection, and Node sets them itself.
const OF_THE_CONNECTION = ['connection', 'keep-alive', 'transfer-encoding', 'content-length', 'host', 'expect', 'upgrade'];

/**
 * Passes a chat answer on as it comes. The rewrite does that too, but when the backend breaks off in the middle it leaves
 * the browser waiting. Not with fetch, which gives up after 5 minutes of silence.
 */
export async function POST(request: NextRequest): Promise<Response> {
  const body = Buffer.from(await request.arrayBuffer());
  const headers = Object.fromEntries([...request.headers].filter(([name]) => !OF_THE_CONNECTION.includes(name)));
  const url = new URL('/api/chat', BACKEND_URL);

  return new Promise((resolve) => {
    const backend = (url.protocol === 'https:' ? https : http).request(url, { method: 'POST', headers, signal: request.signal }, (answer) => {
      const passedOn = Object.entries(answer.headers).filter(([name]) => !OF_THE_CONNECTION.includes(name));
      resolve(new Response(Readable.toWeb(answer) as ReadableStream<Uint8Array>, {
        status: answer.statusCode,
        headers: passedOn.flatMap(([name, value]) => [value ?? []].flat().map((one): [string, string] => [name, one])),
      }));
    });
    backend.setTimeout(SILENT_FOR_MS, () => backend.destroy(new Error('no answer')));
    // After the answer has begun this does nothing: its stream ends with the error.
    backend.on('error', () => resolve(Response.json({}, { status: 502 })));
    backend.end(body);
  });
}

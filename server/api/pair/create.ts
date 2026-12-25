import { randomInt } from 'node:crypto';
import { jsonResponse, resolveAuth } from '../../lib/auth.js';
import { writePairCode } from '../../lib/storage.js';

const PAIR_TTL_SEC = 600;

export async function POST(request: Request): Promise<Response> {
  const resolved = resolveAuth(request);
  if (!resolved.ok) return resolved.response;

  try {
    const code = randomInt(100000, 1000000).toString();
    const expiresAtMs = Date.now() + PAIR_TTL_SEC * 1000;
    await writePairCode(code, { token: resolved.auth.rawToken, expiresAtMs });
    return jsonResponse({ code, expiresInSec: PAIR_TTL_SEC, expiresAtMs }, 200);
  } catch (err) {
    return jsonResponse(
      { error: 'storage_error', message: err instanceof Error ? err.message : String(err) },
      500
    );
  }
}

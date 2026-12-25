import { jsonResponse, resolveAuth } from '../lib/auth.js';
import { readMeta } from '../lib/storage.js';

export async function GET(request: Request): Promise<Response> {
  const resolved = resolveAuth(request);
  if (!resolved.ok) return resolved.response;

  try {
    const meta = await readMeta(resolved.auth.namespace);
    if (!meta) {
      return jsonResponse({ exists: false }, 200);
    }
    return jsonResponse(meta, 200);
  } catch (err) {
    return jsonResponse(
      { error: 'storage_error', message: err instanceof Error ? err.message : String(err) },
      500
    );
  }
}

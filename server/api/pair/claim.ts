import { jsonResponse } from '../../lib/auth.js';
import { claimPairCode } from '../../lib/storage.js';

export async function POST(request: Request): Promise<Response> {
  try {
    const body = (await request.json().catch(() => null)) as { code?: unknown } | null;
    const rawCode = typeof body?.code === 'string' ? body.code : '';
    const code = rawCode.replace(/[\s-]+/g, '').trim();

    if (!/^\d{6}$/.test(code)) {
      return jsonResponse(
        { error: 'bad_request', message: 'Введите 6-значный код' },
        400
      );
    }

    const claimed = await claimPairCode(code);
    if (!claimed) {
      return jsonResponse(
        { error: 'invalid_or_expired', message: 'Код не найден или истёк' },
        404
      );
    }

    return jsonResponse({ token: claimed.token }, 200);
  } catch (err) {
    return jsonResponse(
      { error: 'storage_error', message: err instanceof Error ? err.message : String(err) },
      500
    );
  }
}

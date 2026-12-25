import { createHmac, randomBytes, timingSafeEqual } from 'node:crypto';

export interface AuthContext {
  namespace: string;
  userId: string;
  isLegacy: boolean;
  rawToken: string;
}

const USER_TOKEN_RE = /^u_([a-f0-9]{16})\.([a-f0-9]{64})$/;

export function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      'Content-Type': 'application/json; charset=utf-8',
      'Cache-Control': 'no-store',
    },
  });
}

function getServerSecret(): string | null {
  const s = process.env.SYNC_TOKEN?.trim();
  return s ? s : null;
}

function signUserId(secret: string, userId: string): string {
  return createHmac('sha256', secret).update(userId, 'utf8').digest('hex');
}

function safeEqualUtf8(a: string, b: string): boolean {
  const ba = Buffer.from(a, 'utf8');
  const bb = Buffer.from(b, 'utf8');
  return ba.length === bb.length && timingSafeEqual(ba, bb);
}

export function issueUserToken(): { userId: string; token: string } {
  const secret = getServerSecret();
  if (!secret) {
    throw new Error('SYNC_TOKEN is not set on the server');
  }
  const userId = `u_${randomBytes(8).toString('hex')}`;
  const sig = signUserId(secret, userId);
  return { userId, token: `${userId}.${sig}` };
}

export function resolveAuth(
  request: Request
): { ok: true; auth: AuthContext } | { ok: false; response: Response } {
  const secret = getServerSecret();
  if (!secret) {
    return {
      ok: false,
      response: jsonResponse(
        { error: 'server_misconfigured', message: 'SYNC_TOKEN is not set on the server' },
        500
      ),
    };
  }

  const authHeader = request.headers.get('authorization') ?? '';
  const match = /^Bearer\s+(.+)$/i.exec(authHeader.trim());
  if (!match) {
    return {
      ok: false,
      response: jsonResponse({ error: 'unauthorized', message: 'Missing Bearer token' }, 401),
    };
  }

  const rawToken = match[1].trim();

  // 1. Legacy master token -> preserves existing saves under "mewgenics/"
  if (safeEqualUtf8(rawToken, secret)) {
    return {
      ok: true,
      auth: {
        namespace: 'mewgenics',
        userId: 'legacy',
        isLegacy: true,
        rawToken,
      },
    };
  }

  // 2. Per-user HMAC-signed stateless token -> isolated under "users/u_<id>/"
  const userMatch = USER_TOKEN_RE.exec(rawToken);
  if (userMatch) {
    const userId = `u_${userMatch[1]}`;
    const providedSig = userMatch[2];
    const expectedSig = signUserId(secret, userId);
    if (safeEqualUtf8(providedSig, expectedSig)) {
      return {
        ok: true,
        auth: {
          namespace: `users/${userId}`,
          userId,
          isLegacy: false,
          rawToken,
        },
      };
    }
  }

  return {
    ok: false,
    response: jsonResponse({ error: 'unauthorized', message: 'Invalid token' }, 401),
  };
}

export function requireAuth(request: Request): Response | null {
  const res = resolveAuth(request);
  return res.ok ? null : res.response;
}

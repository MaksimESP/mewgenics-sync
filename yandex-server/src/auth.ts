import { createHmac, randomBytes, timingSafeEqual } from 'node:crypto';

export interface AuthContext {
  namespace: string;
  userId: string;
  isLegacy: boolean;
  rawToken: string;
}

const USER_TOKEN_RE = /^u_([a-f0-9]{16})\.([a-f0-9]{64})$/;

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

export interface AuthError {
  statusCode: number;
  body: Record<string, string>;
}

export function resolveAuthFromHeaders(
  headers: Record<string, string>
): { ok: true; auth: AuthContext } | { ok: false; error: AuthError } {
  const secret = getServerSecret();
  if (!secret) {
    return {
      ok: false,
      error: {
        statusCode: 500,
        body: { error: 'server_misconfigured', message: 'SYNC_TOKEN is not set on the server' },
      },
    };
  }

  const authHeader = headers['authorization'] ?? '';
  const match = /^Bearer\s+(.+)$/i.exec(authHeader.trim());
  if (!match) {
    return {
      ok: false,
      error: {
        statusCode: 401,
        body: { error: 'unauthorized', message: 'Missing Bearer token' },
      },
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
    error: {
      statusCode: 401,
      body: { error: 'unauthorized', message: 'Invalid token' },
    },
  };
}

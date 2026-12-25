import { randomInt } from 'node:crypto';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { issueUserToken, resolveAuthFromHeaders } from './auth';
import {
  claimPairCode,
  createPresignedDownloadUrl,
  createPresignedUploadUrl,
  isLocalMode,
  objectExists,
  readMeta,
  readSaves,
  readSavesMagic,
  type SaveFileMeta,
  savesPathname,
  type SyncMeta,
  writeMeta,
  writePairCode,
  writeSaves,
} from './storage';

export interface YcHttpEvent {
  httpMethod?: string;
  requestContext?: {
    http?: {
      method?: string;
      path?: string;
    };
  };
  path?: string;
  url?: string;
  headers?: Record<string, string | undefined>;
  body?: string | null;
  isBase64Encoded?: boolean;
}

export interface YcHttpResponse {
  statusCode: number;
  headers?: Record<string, string>;
  body?: string;
  isBase64Encoded?: boolean;
}

const MAX_DIRECT_ZIP_BYTES = 2 * 1024 * 1024;
const MAX_PRESIGNED_ZIP_BYTES = 25 * 1024 * 1024;
const PAIR_TTL_SEC = 600;
const PRESIGN_TTL_SEC = 120;
const ZIP_MAGIC = [0x50, 0x4b, 0x03, 0x04];

let cachedHtml: string | null = null;

function getDashboardHtml(): string {
  if (cachedHtml !== null) return cachedHtml;
  const candidates = [
    path.resolve(__dirname, '..', 'public', 'index.html'),
    path.resolve(process.cwd(), 'public', 'index.html'),
  ];
  for (const p of candidates) {
    try {
      cachedHtml = readFileSync(p, 'utf8');
      return cachedHtml;
    } catch {
      // try next candidate
    }
  }
  return '<!doctype html><html><body><h1>Mewgenics Save Sync</h1></body></html>';
}

function jsonResp(statusCode: number, body: unknown): YcHttpResponse {
  return {
    statusCode,
    headers: {
      'Content-Type': 'application/json; charset=utf-8',
      'Cache-Control': 'no-store',
    },
    isBase64Encoded: false,
    body: JSON.stringify(body),
  };
}

function normalizeHeaders(raw?: Record<string, string | undefined>): Record<string, string> {
  const out: Record<string, string> = {};
  if (!raw) return out;
  for (const [k, v] of Object.entries(raw)) {
    if (typeof v === 'string') {
      out[k.toLowerCase()] = v;
    }
  }
  return out;
}

function getMethod(event: YcHttpEvent): string {
  return (event.httpMethod || event.requestContext?.http?.method || 'GET').toUpperCase();
}

function getPathname(event: YcHttpEvent): string {
  const raw = event.path || event.url || event.requestContext?.http?.path || '/';
  const qIdx = raw.indexOf('?');
  const cleaned = qIdx >= 0 ? raw.slice(0, qIdx) : raw;
  return cleaned.length > 1 ? cleaned.replace(/\/+$/, '') : cleaned || '/';
}

function getBodyBuffer(event: YcHttpEvent): Buffer {
  if (!event.body) return Buffer.alloc(0);
  if (event.isBase64Encoded) {
    return Buffer.from(event.body, 'base64');
  }
  return Buffer.from(event.body, 'utf8');
}

function parseJsonBody<T>(event: YcHttpEvent): T | null {
  try {
    const buf = getBodyBuffer(event);
    if (buf.byteLength === 0) return null;
    return JSON.parse(buf.toString('utf8')) as T;
  } catch {
    return null;
  }
}

function decodeDeviceName(raw?: string): string {
  if (!raw) return 'Unknown';
  try {
    return decodeURIComponent(raw).slice(0, 80);
  } catch {
    return raw.slice(0, 80);
  }
}

function validateFilesMap(parsed: unknown): Record<string, SaveFileMeta> | null {
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null;
  const cleaned: Record<string, SaveFileMeta> = {};
  for (const [name, info] of Object.entries(parsed as Record<string, unknown>)) {
    if (!name || name.includes('/') || name.includes('\\') || !name.toLowerCase().endsWith('.sav')) {
      return null;
    }
    const obj = info as Partial<SaveFileMeta> | null;
    if (!obj || typeof obj.sha256 !== 'string' || typeof obj.size !== 'number') {
      return null;
    }
    cleaned[name] = {
      sha256: obj.sha256.toLowerCase(),
      size: obj.size,
      mtimeMs: typeof obj.mtimeMs === 'number' ? obj.mtimeMs : Date.now(),
    };
  }
  return Object.keys(cleaned).length > 0 ? cleaned : null;
}

function parseFilesMetaHeader(rawBase64?: string): Record<string, SaveFileMeta> | null {
  if (!rawBase64) return null;
  try {
    const jsonText = Buffer.from(rawBase64, 'base64').toString('utf8');
    return validateFilesMap(JSON.parse(jsonText));
  } catch {
    return null;
  }
}

function isZipMagic(buf: Buffer | null): boolean {
  return Boolean(buf && buf.byteLength >= 4 && ZIP_MAGIC.every((b, i) => buf[i] === b));
}

export async function handler(event: YcHttpEvent): Promise<YcHttpResponse> {
  const method = getMethod(event);
  const pathname = getPathname(event);
  const headers = normalizeHeaders(event.headers);

  try {
    // Public web dashboard
    if (method === 'GET' && pathname === '/') {
      return {
        statusCode: 200,
        headers: {
          'Content-Type': 'text/html; charset=utf-8',
          'Cache-Control': 'no-store',
        },
        isBase64Encoded: false,
        body: getDashboardHtml(),
      };
    }

    // POST /api/auth/register (public)
    if (method === 'POST' && pathname === '/api/auth/register') {
      const { userId, token } = issueUserToken();
      return jsonResp(200, { userId, token });
    }

    // POST /api/pair/claim (public)
    if (method === 'POST' && pathname === '/api/pair/claim') {
      const body = parseJsonBody<{ code?: unknown }>(event);
      const rawCode = typeof body?.code === 'string' ? body.code : '';
      const code = rawCode.replace(/[\s-]+/g, '').trim();
      if (!/^\d{6}$/.test(code)) {
        return jsonResp(400, { error: 'bad_request', message: 'Введите 6-значный код' });
      }
      const claimed = await claimPairCode(code);
      if (!claimed) {
        return jsonResp(404, { error: 'invalid_or_expired', message: 'Код не найден или истёк' });
      }
      return jsonResp(200, { token: claimed.token });
    }

    // Authenticated routes below
    const resolved = resolveAuthFromHeaders(headers);
    if (!resolved.ok) {
      return jsonResp(resolved.error.statusCode, resolved.error.body);
    }
    const { namespace, rawToken } = resolved.auth;

    // POST /api/pair/create
    if (method === 'POST' && pathname === '/api/pair/create') {
      const code = randomInt(100000, 1000000).toString();
      const expiresAtMs = Date.now() + PAIR_TTL_SEC * 1000;
      await writePairCode(code, { token: rawToken, expiresAtMs });
      return jsonResp(200, { code, expiresInSec: PAIR_TTL_SEC, expiresAtMs });
    }

    // GET /api/meta
    if (method === 'GET' && pathname === '/api/meta') {
      const meta = await readMeta(namespace);
      return jsonResp(200, meta ?? { exists: false });
    }

    // GET /api/saves
    if (method === 'GET' && pathname === '/api/saves') {
      if (isLocalMode()) {
        const data = await readSaves(namespace);
        if (!data) {
          return jsonResp(404, { error: 'not_found', message: 'No save archive uploaded yet' });
        }
        return {
          statusCode: 200,
          headers: {
            'Content-Type': 'application/zip',
            'Content-Disposition': 'attachment; filename="saves.zip"',
            'Content-Length': String(data.byteLength),
            'Cache-Control': 'no-store',
          },
          isBase64Encoded: true,
          body: data.toString('base64'),
        };
      }

      const exists = await objectExists(savesPathname(namespace));
      if (!exists) {
        return jsonResp(404, { error: 'not_found', message: 'No save archive uploaded yet' });
      }
      const downloadUrl = await createPresignedDownloadUrl(namespace, PRESIGN_TTL_SEC);
      return {
        statusCode: 302,
        headers: {
          Location: downloadUrl,
          'Cache-Control': 'no-store',
        },
        isBase64Encoded: false,
        body: '',
      };
    }

    // PUT /api/saves (direct upload through API Gateway, up to ~2 MB)
    if (method === 'PUT' && pathname === '/api/saves') {
      const bundleSha256 = (headers['x-bundle-sha256'] ?? '').trim().toLowerCase();
      if (!/^[a-f0-9]{64}$/.test(bundleSha256)) {
        return jsonResp(400, {
          error: 'bad_request',
          message: 'X-Bundle-Sha256 must be a 64-character hex string',
        });
      }

      const files = parseFilesMetaHeader(headers['x-files-meta']);
      if (!files) {
        return jsonResp(400, {
          error: 'bad_request',
          message: 'X-Files-Meta header is missing or invalid',
        });
      }

      const force = (headers['x-force'] ?? '').trim().toLowerCase() === 'true';
      const expectedSha256 = (headers['x-expected-sha256'] ?? '').trim().toLowerCase();
      const device = decodeDeviceName(headers['x-device-name']);

      const bodyBuf = getBodyBuffer(event);
      if (bodyBuf.byteLength === 0) {
        return jsonResp(400, { error: 'invalid_size', message: 'ZIP body is empty' });
      }
      if (bodyBuf.byteLength > MAX_DIRECT_ZIP_BYTES) {
        return jsonResp(413, {
          error: 'payload_too_large',
          message: `Direct upload limit is ${MAX_DIRECT_ZIP_BYTES} bytes; use POST /api/saves/upload-url`,
        });
      }
      if (!isZipMagic(bodyBuf)) {
        return jsonResp(400, {
          error: 'invalid_zip',
          message: 'Body does not start with ZIP magic PK\\x03\\x04',
        });
      }

      if (!force && expectedSha256) {
        const currentMeta = await readMeta(namespace);
        if (currentMeta && currentMeta.bundleSha256.toLowerCase() !== expectedSha256) {
          return jsonResp(409, { error: 'conflict', serverMeta: currentMeta });
        }
      }

      const nowMs = Date.now();
      const meta: SyncMeta = {
        exists: true,
        version: 1,
        updatedAt: new Date(nowMs).toISOString(),
        updatedAtMs: nowMs,
        device,
        bundleSha256,
        files,
      };

      await writeSaves(namespace, bodyBuf);
      await writeMeta(namespace, meta);
      return jsonResp(200, meta);
    }

    // POST /api/saves/upload-url (presigned S3 PUT for larger saves up to 25 MB)
    if (method === 'POST' && pathname === '/api/saves/upload-url') {
      const body = parseJsonBody<{
        expectedSha256?: string;
        force?: boolean;
        size?: number;
      }>(event) ?? {};

      if (typeof body.size === 'number' && (body.size <= 0 || body.size > MAX_PRESIGNED_ZIP_BYTES)) {
        return jsonResp(400, {
          error: 'invalid_size',
          message: `ZIP size must be between 1 and ${MAX_PRESIGNED_ZIP_BYTES} bytes`,
        });
      }

      const force = Boolean(body.force);
      const expectedSha256 = (body.expectedSha256 ?? '').trim().toLowerCase();
      if (!force && expectedSha256) {
        const currentMeta = await readMeta(namespace);
        if (currentMeta && currentMeta.bundleSha256.toLowerCase() !== expectedSha256) {
          return jsonResp(409, { error: 'conflict', serverMeta: currentMeta });
        }
      }

      const uploadUrl = await createPresignedUploadUrl(namespace, PRESIGN_TTL_SEC);
      return jsonResp(200, { uploadUrl, expiresInSec: PRESIGN_TTL_SEC });
    }

    // POST /api/saves/commit (verify uploaded ZIP magic and write meta.json)
    if (method === 'POST' && pathname === '/api/saves/commit') {
      const body = parseJsonBody<{
        device?: string;
        bundleSha256?: string;
        files?: unknown;
        expectedSha256?: string;
        force?: boolean;
      }>(event);

      const bundleSha256 = (body?.bundleSha256 ?? '').trim().toLowerCase();
      if (!/^[a-f0-9]{64}$/.test(bundleSha256)) {
        return jsonResp(400, {
          error: 'bad_request',
          message: 'bundleSha256 must be a 64-character hex string',
        });
      }

      const files = validateFilesMap(body?.files);
      if (!files) {
        return jsonResp(400, { error: 'bad_request', message: 'files map is missing or invalid' });
      }

      const force = Boolean(body?.force);
      const expectedSha256 = (body?.expectedSha256 ?? '').trim().toLowerCase();
      if (!force && expectedSha256) {
        const currentMeta = await readMeta(namespace);
        if (currentMeta && currentMeta.bundleSha256.toLowerCase() !== expectedSha256) {
          return jsonResp(409, { error: 'conflict', serverMeta: currentMeta });
        }
      }

      const magic = await readSavesMagic(namespace);
      if (!isZipMagic(magic)) {
        return jsonResp(400, {
          error: 'invalid_zip',
          message: 'Uploaded object is missing or does not start with ZIP magic PK\\x03\\x04',
        });
      }

      const nowMs = Date.now();
      const meta: SyncMeta = {
        exists: true,
        version: 1,
        updatedAt: new Date(nowMs).toISOString(),
        updatedAtMs: nowMs,
        device: decodeDeviceName(body?.device),
        bundleSha256,
        files,
      };
      await writeMeta(namespace, meta);
      return jsonResp(200, meta);
    }

    return jsonResp(404, { error: 'not_found', message: `Route not found: ${method} ${pathname}` });
  } catch (err) {
    console.error('Unhandled error:', err);
    return jsonResp(500, {
      error: 'storage_error',
      message: err instanceof Error ? err.message : String(err),
    });
  }
}

import { jsonResponse, resolveAuth } from '../lib/auth.js';
import {
  readMeta,
  readSaves,
  type SaveFileMeta,
  type SyncMeta,
  writeMeta,
  writeSaves,
} from '../lib/storage.js';

const MAX_ZIP_BYTES = Math.floor(4.3 * 1024 * 1024);
const ZIP_MAGIC = [0x50, 0x4b, 0x03, 0x04];

function decodeDeviceName(raw: string | null): string {
  if (!raw) return 'Unknown';
  try {
    return decodeURIComponent(raw).slice(0, 80);
  } catch {
    return raw.slice(0, 80);
  }
}

function parseFilesMeta(rawBase64: string | null): Record<string, SaveFileMeta> | null {
  if (!rawBase64) return null;
  try {
    const jsonText = Buffer.from(rawBase64, 'base64').toString('utf8');
    const parsed = JSON.parse(jsonText) as Record<string, SaveFileMeta>;
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null;
    const cleaned: Record<string, SaveFileMeta> = {};
    for (const [name, info] of Object.entries(parsed)) {
      if (!name || name.includes('/') || name.includes('\\') || !name.toLowerCase().endsWith('.sav')) {
        return null;
      }
      if (!info || typeof info.sha256 !== 'string' || typeof info.size !== 'number') {
        return null;
      }
      cleaned[name] = {
        sha256: info.sha256.toLowerCase(),
        size: info.size,
        mtimeMs: typeof info.mtimeMs === 'number' ? info.mtimeMs : Date.now(),
      };
    }
    return cleaned;
  } catch {
    return null;
  }
}

export async function GET(request: Request): Promise<Response> {
  const resolved = resolveAuth(request);
  if (!resolved.ok) return resolved.response;

  try {
    const data = await readSaves(resolved.auth.namespace);
    if (!data) {
      return jsonResponse({ error: 'not_found', message: 'No save archive uploaded yet' }, 404);
    }
    return new Response(new Uint8Array(data), {
      status: 200,
      headers: {
        'Content-Type': 'application/zip',
        'Content-Disposition': 'attachment; filename="saves.zip"',
        'Content-Length': String(data.byteLength),
        'Cache-Control': 'no-store',
      },
    });
  } catch (err) {
    return jsonResponse(
      { error: 'storage_error', message: err instanceof Error ? err.message : String(err) },
      500
    );
  }
}

export async function PUT(request: Request): Promise<Response> {
  const resolved = resolveAuth(request);
  if (!resolved.ok) return resolved.response;

  try {
    const bundleSha256 = (request.headers.get('x-bundle-sha256') ?? '').trim().toLowerCase();
    if (!/^[a-f0-9]{64}$/.test(bundleSha256)) {
      return jsonResponse(
        { error: 'bad_request', message: 'X-Bundle-Sha256 must be a 64-character hex string' },
        400
      );
    }

    const files = parseFilesMeta(request.headers.get('x-files-meta'));
    if (!files || Object.keys(files).length === 0) {
      return jsonResponse(
        { error: 'bad_request', message: 'X-Files-Meta header is missing or invalid' },
        400
      );
    }

    const force = (request.headers.get('x-force') ?? '').trim().toLowerCase() === 'true';
    const expectedSha256 = (request.headers.get('x-expected-sha256') ?? '').trim().toLowerCase();
    const device = decodeDeviceName(request.headers.get('x-device-name'));

    const bodyBuf = Buffer.from(await request.arrayBuffer());
    if (bodyBuf.byteLength === 0 || bodyBuf.byteLength > MAX_ZIP_BYTES) {
      return jsonResponse(
        { error: 'invalid_size', message: `ZIP size must be between 1 and ${MAX_ZIP_BYTES} bytes` },
        400
      );
    }

    const isZip =
      bodyBuf.byteLength >= 4 &&
      ZIP_MAGIC.every((byte, idx) => bodyBuf[idx] === byte);
    if (!isZip) {
      return jsonResponse(
        { error: 'invalid_zip', message: 'Body does not start with ZIP magic PK\\x03\\x04' },
        400
      );
    }

    const ns = resolved.auth.namespace;
    if (!force && expectedSha256) {
      const currentMeta = await readMeta(ns);
      if (currentMeta && currentMeta.bundleSha256.toLowerCase() !== expectedSha256) {
        return jsonResponse({ error: 'conflict', serverMeta: currentMeta }, 409);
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

    await writeSaves(ns, bodyBuf);
    await writeMeta(ns, meta);

    return jsonResponse(meta, 200);
  } catch (err) {
    return jsonResponse(
      { error: 'storage_error', message: err instanceof Error ? err.message : String(err) },
      500
    );
  }
}

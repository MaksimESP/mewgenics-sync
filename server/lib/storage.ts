import { del, get, list, put } from '@vercel/blob';
import { mkdir, readFile, unlink, writeFile } from 'node:fs/promises';
import path from 'node:path';

export interface SaveFileMeta {
  sha256: string;
  size: number;
  mtimeMs: number;
}

export interface SyncMeta {
  exists: true;
  version: 1;
  updatedAt: string;
  updatedAtMs: number;
  device: string;
  bundleSha256: string;
  files: Record<string, SaveFileMeta>;
}

export interface PairPayload {
  token: string;
  expiresAtMs: number;
}

export function metaPathname(namespace: string): string {
  return `${namespace}/meta.json`;
}

export function savesPathname(namespace: string): string {
  return `${namespace}/saves.zip`;
}

function pairPathname(code: string): string {
  return `pair/${code}.json`;
}

function getLocalStorageDir(): string | null {
  const dir = process.env.LOCAL_STORAGE_DIR?.trim();
  return dir ? dir : null;
}

function getBlobAccess(): 'private' | 'public' {
  return process.env.BLOB_ACCESS?.trim().toLowerCase() === 'public' ? 'public' : 'private';
}

async function readLocal(pathname: string): Promise<Buffer | null> {
  const base = getLocalStorageDir();
  if (!base) return null;
  try {
    return await readFile(path.join(base, pathname));
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code === 'ENOENT') return null;
    throw err;
  }
}

async function writeLocal(pathname: string, data: Buffer): Promise<void> {
  const base = getLocalStorageDir();
  if (!base) throw new Error('LOCAL_STORAGE_DIR not set');
  const fullPath = path.join(base, pathname);
  await mkdir(path.dirname(fullPath), { recursive: true });
  await writeFile(fullPath, data);
}

async function deleteLocal(pathname: string): Promise<void> {
  const base = getLocalStorageDir();
  if (!base) return;
  try {
    await unlink(path.join(base, pathname));
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code !== 'ENOENT') throw err;
  }
}

export async function readBlobBytes(pathname: string): Promise<Buffer | null> {
  if (getLocalStorageDir()) {
    return readLocal(pathname);
  }

  const access = getBlobAccess();
  if (access === 'private') {
    const result = await get(pathname, { access: 'private', useCache: false });
    if (!result || result.statusCode !== 200 || !result.stream) return null;
    const arrayBuffer = await new Response(result.stream).arrayBuffer();
    return Buffer.from(arrayBuffer);
  }

  const listed = await list({ prefix: pathname });
  const exact = listed.blobs.find((b) => b.pathname === pathname);
  if (!exact) return null;
  const res = await fetch(`${exact.url}?t=${Date.now()}`, { cache: 'no-store' });
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(`Failed to fetch public blob: HTTP ${res.status}`);
  return Buffer.from(await res.arrayBuffer());
}

export async function writeBlobBytes(
  pathname: string,
  data: Buffer,
  contentType: string
): Promise<void> {
  if (getLocalStorageDir()) {
    await writeLocal(pathname, data);
    return;
  }

  const access = getBlobAccess();
  await put(pathname, data, {
    access,
    contentType,
    allowOverwrite: true,
    addRandomSuffix: false,
    cacheControlMaxAge: 60,
  });
}

export async function deleteBlob(pathname: string): Promise<void> {
  if (getLocalStorageDir()) {
    await deleteLocal(pathname);
    return;
  }

  try {
    await del(pathname);
  } catch {
    // Ignore if already deleted / not found
  }
}

export async function readMeta(namespace: string): Promise<SyncMeta | null> {
  const raw = await readBlobBytes(metaPathname(namespace));
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw.toString('utf8')) as SyncMeta;
    if (!parsed || !parsed.exists) return null;
    return parsed;
  } catch {
    return null;
  }
}

export async function writeMeta(namespace: string, meta: SyncMeta): Promise<void> {
  const data = Buffer.from(JSON.stringify(meta, null, 2), 'utf8');
  await writeBlobBytes(metaPathname(namespace), data, 'application/json; charset=utf-8');
}

export async function readSaves(namespace: string): Promise<Buffer | null> {
  return readBlobBytes(savesPathname(namespace));
}

export async function writeSaves(namespace: string, data: Buffer): Promise<void> {
  await writeBlobBytes(savesPathname(namespace), data, 'application/zip');
}

export async function writePairCode(code: string, payload: PairPayload): Promise<void> {
  const data = Buffer.from(JSON.stringify(payload), 'utf8');
  await writeBlobBytes(pairPathname(code), data, 'application/json; charset=utf-8');
}

export async function claimPairCode(code: string): Promise<{ token: string } | null> {
  const pathname = pairPathname(code);
  const raw = await readBlobBytes(pathname);
  if (!raw) return null;

  // Single-use: remove immediately upon read
  await deleteBlob(pathname);

  try {
    const parsed = JSON.parse(raw.toString('utf8')) as PairPayload;
    if (!parsed || typeof parsed.token !== 'string' || typeof parsed.expiresAtMs !== 'number') {
      return null;
    }
    if (Date.now() > parsed.expiresAtMs) {
      return null;
    }
    return { token: parsed.token };
  } catch {
    return null;
  }
}

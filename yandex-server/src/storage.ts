import {
  DeleteObjectCommand,
  GetObjectCommand,
  HeadObjectCommand,
  PutObjectCommand,
  S3Client,
} from '@aws-sdk/client-s3';
import { getSignedUrl } from '@aws-sdk/s3-request-presigner';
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

export function isLocalMode(): boolean {
  return Boolean(process.env.LOCAL_STORAGE_DIR?.trim());
}

function getLocalStorageDir(): string {
  const dir = process.env.LOCAL_STORAGE_DIR?.trim();
  if (!dir) throw new Error('LOCAL_STORAGE_DIR not set');
  return dir;
}

let cachedClient: S3Client | null = null;

function getBucket(): string {
  const bucket = process.env.S3_BUCKET?.trim();
  if (!bucket) {
    throw new Error('S3_BUCKET environment variable is not set');
  }
  return bucket;
}

function getS3Client(): S3Client {
  if (cachedClient) return cachedClient;
  const endpoint = process.env.S3_ENDPOINT?.trim() || 'https://storage.yandexcloud.net';
  const region = process.env.S3_REGION?.trim() || 'ru-central1';
  const accessKeyId =
    process.env.S3_ACCESS_KEY_ID?.trim() || process.env.AWS_ACCESS_KEY_ID?.trim() || '';
  const secretAccessKey =
    process.env.S3_SECRET_ACCESS_KEY?.trim() || process.env.AWS_SECRET_ACCESS_KEY?.trim() || '';

  if (!accessKeyId || !secretAccessKey) {
    throw new Error('S3_ACCESS_KEY_ID / S3_SECRET_ACCESS_KEY are not set');
  }

  cachedClient = new S3Client({
    endpoint,
    region,
    forcePathStyle: true,
    credentials: { accessKeyId, secretAccessKey },
  });
  return cachedClient;
}

function isNotFoundError(err: unknown): boolean {
  if (!err || typeof err !== 'object') return false;
  const e = err as { name?: string; $metadata?: { httpStatusCode?: number }; code?: string };
  return (
    e.name === 'NoSuchKey' ||
    e.name === 'NotFound' ||
    e.code === 'ENOENT' ||
    e.$metadata?.httpStatusCode === 404
  );
}

async function streamToBuffer(body: unknown): Promise<Buffer> {
  if (!body) return Buffer.alloc(0);
  if (Buffer.isBuffer(body)) return body;
  if (body instanceof Uint8Array) return Buffer.from(body);
  const transformable = body as { transformToByteArray?: () => Promise<Uint8Array> };
  if (typeof transformable.transformToByteArray === 'function') {
    const arr = await transformable.transformToByteArray();
    return Buffer.from(arr);
  }
  const chunks: Buffer[] = [];
  for await (const chunk of body as AsyncIterable<Uint8Array | string>) {
    chunks.push(typeof chunk === 'string' ? Buffer.from(chunk) : Buffer.from(chunk));
  }
  return Buffer.concat(chunks);
}

export async function readObjectBytes(key: string): Promise<Buffer | null> {
  if (isLocalMode()) {
    try {
      return await readFile(path.join(getLocalStorageDir(), key));
    } catch (err) {
      if (isNotFoundError(err)) return null;
      throw err;
    }
  }

  try {
    const res = await getS3Client().send(
      new GetObjectCommand({ Bucket: getBucket(), Key: key })
    );
    return await streamToBuffer(res.Body);
  } catch (err) {
    if (isNotFoundError(err)) return null;
    throw err;
  }
}

export async function writeObjectBytes(
  key: string,
  data: Buffer,
  contentType: string
): Promise<void> {
  if (isLocalMode()) {
    const fullPath = path.join(getLocalStorageDir(), key);
    await mkdir(path.dirname(fullPath), { recursive: true });
    await writeFile(fullPath, data);
    return;
  }

  await getS3Client().send(
    new PutObjectCommand({
      Bucket: getBucket(),
      Key: key,
      Body: data,
      ContentType: contentType,
      CacheControl: 'no-store',
    })
  );
}

export async function deleteObject(key: string): Promise<void> {
  if (isLocalMode()) {
    try {
      await unlink(path.join(getLocalStorageDir(), key));
    } catch (err) {
      if (!isNotFoundError(err)) throw err;
    }
    return;
  }

  try {
    await getS3Client().send(
      new DeleteObjectCommand({ Bucket: getBucket(), Key: key })
    );
  } catch {
    // Ignore delete failures for already-removed objects
  }
}

export async function objectExists(key: string): Promise<boolean> {
  if (isLocalMode()) {
    try {
      const data = await readFile(path.join(getLocalStorageDir(), key));
      return data.byteLength > 0;
    } catch {
      return false;
    }
  }

  try {
    await getS3Client().send(new HeadObjectCommand({ Bucket: getBucket(), Key: key }));
    return true;
  } catch (err) {
    if (isNotFoundError(err)) return false;
    throw err;
  }
}

export async function readSavesMagic(namespace: string): Promise<Buffer | null> {
  const key = savesPathname(namespace);
  if (isLocalMode()) {
    const data = await readObjectBytes(key);
    if (!data || data.byteLength < 4) return null;
    return data.subarray(0, 4);
  }

  try {
    const res = await getS3Client().send(
      new GetObjectCommand({ Bucket: getBucket(), Key: key, Range: 'bytes=0-3' })
    );
    const buf = await streamToBuffer(res.Body);
    return buf.byteLength >= 4 ? buf.subarray(0, 4) : null;
  } catch (err) {
    if (isNotFoundError(err)) return null;
    throw err;
  }
}

export async function createPresignedDownloadUrl(
  namespace: string,
  ttlSec = 120
): Promise<string> {
  const key = savesPathname(namespace);
  if (isLocalMode()) {
    return `http://local.invalid/${key}`;
  }
  const cmd = new GetObjectCommand({
    Bucket: getBucket(),
    Key: key,
    ResponseContentType: 'application/zip',
    ResponseContentDisposition: 'attachment; filename="saves.zip"',
    ResponseCacheControl: 'no-store',
  });
  return getSignedUrl(getS3Client(), cmd, { expiresIn: ttlSec });
}

export async function createPresignedUploadUrl(
  namespace: string,
  ttlSec = 120
): Promise<string> {
  const key = savesPathname(namespace);
  if (isLocalMode()) {
    return `http://local.invalid/${key}`;
  }
  const cmd = new PutObjectCommand({
    Bucket: getBucket(),
    Key: key,
    ContentType: 'application/zip',
    CacheControl: 'no-store',
  });
  return getSignedUrl(getS3Client(), cmd, { expiresIn: ttlSec });
}

export async function readMeta(namespace: string): Promise<SyncMeta | null> {
  const raw = await readObjectBytes(metaPathname(namespace));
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
  await writeObjectBytes(metaPathname(namespace), data, 'application/json; charset=utf-8');
}

export async function readSaves(namespace: string): Promise<Buffer | null> {
  return readObjectBytes(savesPathname(namespace));
}

export async function writeSaves(namespace: string, data: Buffer): Promise<void> {
  await writeObjectBytes(savesPathname(namespace), data, 'application/zip');
}

export async function writePairCode(code: string, payload: PairPayload): Promise<void> {
  const data = Buffer.from(JSON.stringify(payload), 'utf8');
  await writeObjectBytes(pairPathname(code), data, 'application/json; charset=utf-8');
}

export async function claimPairCode(code: string): Promise<{ token: string } | null> {
  const key = pairPathname(code);
  const raw = await readObjectBytes(key);
  if (!raw) return null;

  await deleteObject(key);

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

import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { handler, type YcHttpEvent } from '../src/handler';
import { writeSaves } from '../src/storage';

const MASTER_TOKEN = 'yc-unit-test-secret-42';

function sha256(buf: Buffer | string): string {
  return createHash('sha256').update(buf).digest('hex');
}

function makeFakeZip(tag: string): Buffer {
  return Buffer.concat([Buffer.from([0x50, 0x4b, 0x03, 0x04]), Buffer.from(`fake-zip-${tag}`)]);
}

function encodeFilesMeta(files: Record<string, { sha256: string; size: number; mtimeMs: number }>): string {
  return Buffer.from(JSON.stringify(files), 'utf8').toString('base64');
}

function makeEvent(
  method: string,
  pathname: string,
  headers: Record<string, string> = {},
  body?: Buffer | string,
  isBase64Encoded = false
): YcHttpEvent {
  return {
    httpMethod: method,
    path: pathname,
    headers,
    body: body === undefined ? null : Buffer.isBuffer(body) ? body.toString('base64') : body,
    isBase64Encoded: Buffer.isBuffer(body) ? true : isBase64Encoded,
  };
}

async function main() {
  const tempDir = await mkdtemp(path.join(tmpdir(), 'mewgenics-yc-test-'));
  process.env.SYNC_TOKEN = MASTER_TOKEN;
  process.env.LOCAL_STORAGE_DIR = tempDir;

  try {
    // 1. Dashboard HTML
    {
      const res = await handler(makeEvent('GET', '/'));
      assert.equal(res.statusCode, 200);
      assert.ok(res.body?.includes('Mewgenics Save Sync'));
    }

    // 2. Unauthorized -> 401
    {
      const r1 = await handler(makeEvent('GET', '/api/meta'));
      assert.equal(r1.statusCode, 401);
      const r2 = await handler(
        makeEvent('GET', '/api/meta', { Authorization: 'Bearer invalid-token' })
      );
      assert.equal(r2.statusCode, 401);
    }

    // 3. Register two users & verify isolation
    const regARes = await handler(makeEvent('POST', '/api/auth/register'));
    assert.equal(regARes.statusCode, 200);
    const regA = JSON.parse(regARes.body!) as { userId: string; token: string };

    const regBRes = await handler(makeEvent('POST', '/api/auth/register'));
    assert.equal(regBRes.statusCode, 200);
    const regB = JSON.parse(regBRes.body!) as { userId: string; token: string };
    assert.notEqual(regA.token, regB.token);

    // 4. Direct binary PUT (base64 encoded like Yandex API Gateway) + GET
    const fileShaA = sha256('save-a');
    const bundleShaA = sha256(`steamcampaign01.sav:${fileShaA}\n`);
    const zipA = makeFakeZip('A');

    const putRes = await handler(
      makeEvent(
        'PUT',
        '/api/saves',
        {
          Authorization: `Bearer ${regA.token}`,
          'Content-Type': 'application/zip',
          'X-Device-Name': encodeURIComponent('PC (Steam)'),
          'X-Bundle-Sha256': bundleShaA,
          'X-Files-Meta': encodeFilesMeta({
            'steamcampaign01.sav': { sha256: fileShaA, size: zipA.byteLength, mtimeMs: 1700000000000 },
          }),
        },
        zipA
      )
    );
    assert.equal(putRes.statusCode, 200);
    const putMeta = JSON.parse(putRes.body!) as { exists: boolean; device: string; bundleSha256: string };
    assert.equal(putMeta.exists, true);
    assert.equal(putMeta.device, 'PC (Steam)');
    assert.equal(putMeta.bundleSha256, bundleShaA);

    // User B sees empty
    const metaB = await handler(makeEvent('GET', '/api/meta', { Authorization: `Bearer ${regB.token}` }));
    assert.equal(JSON.parse(metaB.body!).exists, false);

    // User A downloads exact bytes
    const getRes = await handler(makeEvent('GET', '/api/saves', { Authorization: `Bearer ${regA.token}` }));
    assert.equal(getRes.statusCode, 200);
    assert.equal(getRes.isBase64Encoded, true);
    assert.ok(Buffer.from(getRes.body!, 'base64').equals(zipA));

    // 5. Conflict detection -> 409
    const conflictRes = await handler(
      makeEvent(
        'PUT',
        '/api/saves',
        {
          Authorization: `Bearer ${regA.token}`,
          'X-Device-Name': 'Android',
          'X-Bundle-Sha256': bundleShaA,
          'X-Expected-Sha256': '0'.repeat(64),
          'X-Files-Meta': encodeFilesMeta({
            'steamcampaign01.sav': { sha256: fileShaA, size: zipA.byteLength, mtimeMs: 1700000001000 },
          }),
        },
        zipA
      )
    );
    assert.equal(conflictRes.statusCode, 409);

    // 6. Pairing flow (single-use 6-digit code)
    const createRes = await handler(
      makeEvent('POST', '/api/pair/create', { Authorization: `Bearer ${regA.token}` })
    );
    assert.equal(createRes.statusCode, 200);
    const { code } = JSON.parse(createRes.body!) as { code: string };
    assert.match(code, /^\d{6}$/);

    const claim1 = await handler(
      makeEvent('POST', '/api/pair/claim', { 'Content-Type': 'application/json' }, JSON.stringify({ code: `${code.slice(0, 3)} ${code.slice(3)}` }))
    );
    assert.equal(claim1.statusCode, 200);
    assert.equal(JSON.parse(claim1.body!).token, regA.token);

    const claim2 = await handler(
      makeEvent('POST', '/api/pair/claim', { 'Content-Type': 'application/json' }, JSON.stringify({ code }))
    );
    assert.equal(claim2.statusCode, 404);

    // 7. Presigned upload-url + commit flow (simulating direct S3 upload)
    const upUrlRes = await handler(
      makeEvent(
        'POST',
        '/api/saves/upload-url',
        { Authorization: `Bearer ${regB.token}`, 'Content-Type': 'application/json' },
        JSON.stringify({ size: 123456 })
      )
    );
    assert.equal(upUrlRes.statusCode, 200);
    assert.ok(JSON.parse(upUrlRes.body!).uploadUrl);

    // Simulate client PUTting ZIP directly to S3 object storage for User B
    const zipB = makeFakeZip('B-presigned');
    await writeSaves(`users/${regB.userId}`, zipB);

    const fileShaB = sha256('save-b');
    const bundleShaB = sha256(`steamcampaign01.sav:${fileShaB}\n`);
    const commitRes = await handler(
      makeEvent(
        'POST',
        '/api/saves/commit',
        { Authorization: `Bearer ${regB.token}`, 'Content-Type': 'application/json' },
        JSON.stringify({
          device: 'Android',
          bundleSha256: bundleShaB,
          files: {
            'steamcampaign01.sav': { sha256: fileShaB, size: zipB.byteLength, mtimeMs: 1700000002000 },
          },
        })
      )
    );
    assert.equal(commitRes.statusCode, 200);
    assert.equal(JSON.parse(commitRes.body!).bundleSha256, bundleShaB);

    // Reject commit if object doesn't have ZIP magic
    await writeSaves(`users/${regB.userId}`, Buffer.from('corrupt-data'));
    const badCommit = await handler(
      makeEvent(
        'POST',
        '/api/saves/commit',
        { Authorization: `Bearer ${regB.token}`, 'Content-Type': 'application/json' },
        JSON.stringify({
          device: 'Android',
          bundleSha256: bundleShaB,
          force: true,
          files: {
            'steamcampaign01.sav': { sha256: fileShaB, size: 12, mtimeMs: 1700000003000 },
          },
        })
      )
    );
    assert.equal(badCommit.statusCode, 400);

    // 8. Legacy master token works cleanly
    const legacyMeta = await handler(
      makeEvent('GET', '/api/meta', { Authorization: `Bearer ${MASTER_TOKEN}` })
    );
    assert.equal(legacyMeta.statusCode, 200);
    assert.equal(JSON.parse(legacyMeta.body!).exists, false);

    console.log('ALL YANDEX SERVER HANDLER TESTS PASSED!');
  } finally {
    await rm(tempDir, { recursive: true, force: true });
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});

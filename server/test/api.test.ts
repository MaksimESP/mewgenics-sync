import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { POST as registerUser } from '../api/auth/register.js';
import { GET as getMeta } from '../api/meta.js';
import { POST as claimPair } from '../api/pair/claim.js';
import { POST as createPair } from '../api/pair/create.js';
import { GET as getSaves, PUT as putSaves } from '../api/saves.js';

const MASTER_TOKEN = 'unit-test-token-42';

function sha256(buf: Buffer | string): string {
  return createHash('sha256').update(buf).digest('hex');
}

function makeFakeZip(tag: string): Buffer {
  return Buffer.concat([Buffer.from([0x50, 0x4b, 0x03, 0x04]), Buffer.from(`fake-zip-${tag}`)]);
}

function encodeFilesMeta(files: Record<string, { sha256: string; size: number; mtimeMs: number }>): string {
  return Buffer.from(JSON.stringify(files), 'utf8').toString('base64');
}

async function uploadFor(token: string, tag: string, device: string, expected?: string, force = false) {
  const fileSha = sha256(`save-content-${tag}`);
  const bundleSha = sha256(`steamcampaign01.sav:${fileSha}\n`);
  const headers: Record<string, string> = {
    Authorization: `Bearer ${token}`,
    'Content-Type': 'application/zip',
    'X-Device-Name': encodeURIComponent(device),
    'X-Bundle-Sha256': bundleSha,
    'X-Files-Meta': encodeFilesMeta({
      'steamcampaign01.sav': { sha256: fileSha, size: 40960, mtimeMs: 1700000000000 },
    }),
  };
  if (expected) headers['X-Expected-Sha256'] = expected;
  if (force) headers['X-Force'] = 'true';
  const zip = makeFakeZip(tag);
  const res = await putSaves(
    new Request('http://localhost/api/saves', {
      method: 'PUT',
      headers,
      body: new Uint8Array(zip),
    })
  );
  return { res, bundleSha, zip };
}

async function main() {
  const tempDir = await mkdtemp(path.join(tmpdir(), 'mewgenics-sync-test-'));
  process.env.SYNC_TOKEN = MASTER_TOKEN;
  process.env.LOCAL_STORAGE_DIR = tempDir;

  try {
    // 1. Unauthorized requests must return 401
    {
      const r1 = await getMeta(new Request('http://localhost/api/meta'));
      assert.equal(r1.status, 401);
      const r2 = await getMeta(
        new Request('http://localhost/api/meta', {
          headers: { Authorization: 'Bearer wrong-token' },
        })
      );
      assert.equal(r2.status, 401);
      const r3 = await getMeta(
        new Request('http://localhost/api/meta', {
          headers: { Authorization: `Bearer u_0123456789abcdef.${'a'.repeat(64)}` },
        })
      );
      assert.equal(r3.status, 401);
    }

    // 2. Legacy master token works & isolates under mewgenics/
    {
      const up = await uploadFor(MASTER_TOKEN, 'legacy-v1', 'PC (Legacy)');
      assert.equal(up.res.status, 200);
      const metaRes = await getMeta(
        new Request('http://localhost/api/meta', { headers: { Authorization: `Bearer ${MASTER_TOKEN}` } })
      );
      const meta = (await metaRes.json()) as { exists: boolean; bundleSha256: string };
      assert.equal(meta.exists, true);
      assert.equal(meta.bundleSha256, up.bundleSha);

      // Conflict detection & force override
      const conflict = await uploadFor(MASTER_TOKEN, 'legacy-v2', 'Android', '0'.repeat(64));
      assert.equal(conflict.res.status, 409);
      const forced = await uploadFor(MASTER_TOKEN, 'legacy-v2', 'Android', '0'.repeat(64), true);
      assert.equal(forced.res.status, 200);
    }

    // 3. Register two distinct users and verify strict isolation
    const regA = (await (await registerUser()).json()) as { userId: string; token: string };
    const regB = (await (await registerUser()).json()) as { userId: string; token: string };
    assert.ok(regA.userId.startsWith('u_'));
    assert.notEqual(regA.token, regB.token);

    // User A starts empty even though legacy token has data
    const metaA0 = (await (
      await getMeta(new Request('http://localhost/api/meta', { headers: { Authorization: `Bearer ${regA.token}` } }))
    ).json()) as { exists: boolean };
    assert.equal(metaA0.exists, false);

    // Upload for User A; User B must still see empty
    const upA = await uploadFor(regA.token, 'userA-v1', 'PC-A');
    assert.equal(upA.res.status, 200);
    const metaB0 = (await (
      await getMeta(new Request('http://localhost/api/meta', { headers: { Authorization: `Bearer ${regB.token}` } }))
    ).json()) as { exists: boolean };
    assert.equal(metaB0.exists, false);

    // Download for User A matches exact bytes
    const zipARes = await getSaves(
      new Request('http://localhost/api/saves', { headers: { Authorization: `Bearer ${regA.token}` } })
    );
    assert.equal(zipARes.status, 200);
    assert.ok(Buffer.from(await zipARes.arrayBuffer()).equals(upA.zip));

    // 4. Pairing flow: create 6-digit code -> claim once -> second claim returns 404
    const pairCreateRes = await createPair(
      new Request('http://localhost/api/pair/create', {
        method: 'POST',
        headers: { Authorization: `Bearer ${regA.token}` },
      })
    );
    assert.equal(pairCreateRes.status, 200);
    const pairInfo = (await pairCreateRes.json()) as { code: string; expiresInSec: number };
    assert.match(pairInfo.code, /^\d{6}$/);

    // Invalid code rejected
    const badClaim = await claimPair(
      new Request('http://localhost/api/pair/claim', {
        method: 'POST',
        body: JSON.stringify({ code: 'abc' }),
      })
    );
    assert.equal(badClaim.status, 400);

    // Claim with formatting spaces works
    const spacedCode = `${pairInfo.code.slice(0, 3)} ${pairInfo.code.slice(3)}`;
    const claim1 = await claimPair(
      new Request('http://localhost/api/pair/claim', {
        method: 'POST',
        body: JSON.stringify({ code: spacedCode }),
      })
    );
    assert.equal(claim1.status, 200);
    const claim1Body = (await claim1.json()) as { token: string };
    assert.equal(claim1Body.token, regA.token);

    // Second claim must return 404 (single-use)
    const claim2 = await claimPair(
      new Request('http://localhost/api/pair/claim', {
        method: 'POST',
        body: JSON.stringify({ code: pairInfo.code }),
      })
    );
    assert.equal(claim2.status, 404);

    // 5. Reject non-ZIP upload
    const nonZipRes = await putSaves(
      new Request('http://localhost/api/saves', {
        method: 'PUT',
        headers: {
          Authorization: `Bearer ${regA.token}`,
          'X-Device-Name': 'PC',
          'X-Bundle-Sha256': upA.bundleSha,
          'X-Files-Meta': encodeFilesMeta({
            'steamcampaign01.sav': { sha256: sha256('x'), size: 5, mtimeMs: 1 },
          }),
        },
        body: new Uint8Array(Buffer.from('not-a-zip')),
      })
    );
    assert.equal(nonZipRes.status, 400);

    console.log('ALL SERVER API TESTS PASSED!');
  } finally {
    await rm(tempDir, { recursive: true, force: true });
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});

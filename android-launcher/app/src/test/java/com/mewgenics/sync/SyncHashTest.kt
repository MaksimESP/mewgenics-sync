package com.mewgenics.sync

import com.mewgenics.sync.sync.CloudMeta
import com.mewgenics.sync.sync.LocalSnapshot
import com.mewgenics.sync.sync.PreLaunchAction
import com.mewgenics.sync.sync.SaveFileInfo
import com.mewgenics.sync.sync.SyncHash
import org.junit.Assert.assertEquals
import org.junit.Test

class SyncHashTest {

    @Test
    fun canonicalBundleShaMatchesServerAndPcSpec() {
        val fileA = SaveFileInfo("steamcampaign01.sav", "AA".repeat(32), 40960L, 1000L)
        val fileB = SaveFileInfo("test00.sav", "bb".repeat(32), 32768L, 2000L)

        // Order in map should not affect canonical hash (sorted lexicographically)
        val map1 = linkedMapOf("test00.sav" to fileB, "steamcampaign01.sav" to fileA)
        val map2 = linkedMapOf("steamcampaign01.sav" to fileA, "test00.sav" to fileB)

        val expectedInput = "steamcampaign01.sav:${"aa".repeat(32)}\ntest00.sav:${"bb".repeat(32)}\n"
        val expectedHash = SyncHash.sha256Bytes(expectedInput.toByteArray(Charsets.UTF_8))

        assertEquals(expectedHash, SyncHash.computeBundleSha256(map1))
        assertEquals(expectedHash, SyncHash.computeBundleSha256(map2))
    }

    @Test
    fun decidePreLaunchActionCases() {
        val f1 = SaveFileInfo("steamcampaign01.sav", "11".repeat(32), 100L, 10L)
        val local = LocalSnapshot("/saves", mapOf(f1.name to f1), "sha_local")
        val emptyLocal = LocalSnapshot("/saves", emptyMap(), SyncHash.sha256Bytes(ByteArray(0)))

        // Cloud empty -> upload local
        assertEquals(
            PreLaunchAction.UPLOAD,
            SyncHash.decidePreLaunchAction(local, CloudMeta(exists = false), "")
        )
        // Local empty, cloud exists -> download
        assertEquals(
            PreLaunchAction.DOWNLOAD,
            SyncHash.decidePreLaunchAction(emptyLocal, CloudMeta(exists = true, bundleSha256 = "sha_cloud"), "")
        )
        // Matching sha -> noop
        assertEquals(
            PreLaunchAction.NOOP,
            SyncHash.decidePreLaunchAction(local, CloudMeta(exists = true, bundleSha256 = "sha_local"), "old")
        )
        // Local unchanged, cloud moved -> download
        assertEquals(
            PreLaunchAction.DOWNLOAD,
            SyncHash.decidePreLaunchAction(local, CloudMeta(exists = true, bundleSha256 = "sha_cloud"), "sha_local")
        )
        // Cloud unchanged, local moved -> upload
        assertEquals(
            PreLaunchAction.UPLOAD,
            SyncHash.decidePreLaunchAction(local, CloudMeta(exists = true, bundleSha256 = "sha_cloud"), "sha_cloud")
        )
        // Both moved -> conflict
        assertEquals(
            PreLaunchAction.CONFLICT,
            SyncHash.decidePreLaunchAction(local, CloudMeta(exists = true, bundleSha256 = "sha_cloud"), "sha_base")
        )
    }
}

package com.limbuslyric.android

import com.limbuslyric.android.community.CommunityPackage
import com.limbuslyric.android.community.CommunityRelease
import com.limbuslyric.android.feedback.*
import com.limbuslyric.android.lyrics.LyricLine
import com.limbuslyric.android.lyrics.LyricParser
import com.limbuslyric.android.overlay.*
import com.limbuslyric.android.update.*
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.io.ByteArrayInputStream
import java.io.File
import java.nio.file.Files
import java.util.Base64
import java.util.zip.GZIPInputStream

class CoreEngineTest {
    @Test fun communityManifestAndLocalAssetAllowlist() {
        val url = "https://aiwuxian.cc/app/plugins/community-v1.0.0.zip"
        val digest = "Ab".repeat(32)
        val json = """{"android":{"url":"$url","version":"1.0.0","sha256":"$digest"}}"""
        assertEquals(CommunityRelease("1.0.0", url, digest.lowercase()), CommunityPackage.manifest(json))
        for (bad in listOf("http://aiwuxian.cc/app/plugins/a.zip", "$url?token=abc",
            "https://aiwuxian.cc.invalid/app/plugins/a.zip", "https://aiwuxian.cc/app/plugins/../a.zip",
            "https://aiwuxian.cc/app/plugins/%2e%2e/a.zip")) {
            assertThrows(Exception::class.java) { CommunityPackage.manifest(json.replace(url, bad)) }
        }
        assertThrows(Exception::class.java) { CommunityPackage.manifest(json.replace(digest, "G".repeat(64))) }
        assertThrows(Exception::class.java) { CommunityPackage.manifest(json.replace("1.0.0", "")) }
        assertTrue(CommunityPackage.safePath("assets/logo.svg"))
        for (bad in listOf("/index.html", "..\\evil.js", "a/../index.html", "a/%2F.js",
            "C:/index.html", "classes.dex", "index.html\u0000.js", "a//b.css")) {
            assertFalse(bad, CommunityPackage.safePath(bad))
        }
    }

    @Test fun communityArchiveRejectsTraversalLinksAndBadDigest() {
        val folder = java.nio.file.Files.createTempDirectory("community-test").toFile()
        fun zip(name: String): ByteArray {
            val out = java.io.ByteArrayOutputStream()
            java.util.zip.ZipOutputStream(out).use { z ->
                fun put(path: String, body: String) {
                    z.putNextEntry(java.util.zip.ZipEntry(path))
                    z.write(body.toByteArray())
                    z.closeEntry()
                }
                put("plugin.json", """{"id":"community","version":"1.0.0","min_host":10,"entry":"index.html"}""")
                put("index.html", "<main>test</main>")
                put(name, "test")
            }
            return out.toByteArray()
        }
        fun unpack(data: ByteArray, name: String, wrong: Boolean = false) {
            val hash = java.security.MessageDigest.getInstance("SHA-256").digest(data)
                .joinToString("") { "%02x".format(it.toInt() and 255) }
            CommunityPackage.unpack(data, CommunityRelease("1.0.0", "", if (wrong) "0".repeat(64) else hash),
                folder.resolve(name))
        }
        try {
            val valid = zip("assets/theme.css")
            unpack(valid, "ok")
            assertEquals("test", folder.resolve("ok/assets/theme.css").readText())
            assertThrows(Exception::class.java) { unpack(valid, "wrong", true) }
            assertThrows(Exception::class.java) { unpack(zip("../bad.js"), "traversal") }
            assertFalse(folder.resolve("bad.js").exists())
            assertThrows(Exception::class.java) { unpack(zip("classes.dex"), "executable") }
            val link = valid.clone()
            val buf = java.nio.ByteBuffer.wrap(link).order(java.nio.ByteOrder.LITTLE_ENDIAN)
            val central = buf.getInt(link.size - 22 + 16)
            buf.putShort(central + 40, 0xa1ff.toShort())
            assertThrows(Exception::class.java) { unpack(link, "symlink") }
        } finally {
            folder.deleteRecursively()
        }
    }

    @Test fun dynamicIslandAndPauseDefaults() {
        val style = LyricStyle()
        assertEquals(OverlayMode.TELEPROMPTER, style.overlayMode)
        assertTrue(style.pauseHideEnabled)
        assertEquals(45, style.pauseHideTimeoutSec)
        val island = style.copy(overlayMode = OverlayMode.DYNAMIC_ISLAND)
        assertEquals(OverlayMode.DYNAMIC_ISLAND, island.overlayMode)
        assertFalse(island.islandLocked)
        assertTrue(island.islandNotchStyle)
        assertFalse(island.copy(islandNotchStyle = false).islandNotchStyle)
        assertTrue(island.islandDualLine)
        assertEquals(300, island.islandWidthDp)
        assertEquals(0, island.islandHeightDp)
        assertEquals(15, island.islandFontSp)
        assertEquals(IslandMotionStyle.FLUID, island.islandMotion)
        assertEquals(0, island.islandOffsetXDp)
        assertEquals(0, island.islandOffsetYDp)
        assertEquals(0xFF29A8F5.toInt(), island.islandAccentColor)
        assertEquals(4, IslandMotionStyle.entries.size)
    }

    @Test fun dynamicIslandWidthFollowsBaseComfortWidthAndExtendsToScreenMargin() {
        val layout = DynamicIslandLayout
        // Short lines immediately respect islandWidthDp as minimum comfortable width.
        assertEquals(300f, layout.compactWidthDp(15f, 0f, 300, 390f, true), .01f)
        assertEquals(360f, layout.compactWidthDp(15f, 0f, 360, 390f, true), .01f)
        assertEquals(180f, layout.compactWidthDp(15f, 0f, 180, 390f, true), .01f)
        assertEquals(180f, layout.compactWidthDp(15f, 0f, 100, 390f, true), .01f)
        assertEquals(420f, layout.compactWidthDp(15f, 0f, 420, 540f, true), .01f)
        assertEquals(420f, layout.compactWidthDp(15f, 0f, 500, 540f, true), .01f)
        // Longer lyrics smoothly expand past islandWidthDp toward screenWidth - 16dp.
        assertEquals(219f, layout.compactWidthDp(90.2f, 20f, 180, 390f, true), .01f)
        assertEquals(268f, layout.compactWidthDp(80f, 140f, 200, 390f, true), .01f)
        assertEquals(244f, layout.compactWidthDp(80f, 140f, 200, 390f, false), .01f)
        assertEquals(348f, layout.compactWidthDp(220f, 0f, 300, 390f, true), .01f)
        // Very long lyrics cap cleanly at screenWidth - 16dp.
        assertEquals(374f, layout.compactWidthDp(640f, 0f, 300, 390f, true), .01f)
        assertEquals(144f, layout.compactWidthDp(640f, 0f, 380, 160f, true), .01f)
        assertEquals(524f, layout.compactWidthDp(640f, 0f, 420, 540f, true), .01f)
    }

    @Test fun dynamicIslandFontScalingCustomHeightAndCoverProportions() {
        val layout = DynamicIslandLayout
        assertEquals(15f, layout.mainFontSp(15), .01f)
        assertEquals(10.8f, layout.subFontSp(15), .01f)
        assertEquals(12f, layout.mainFontSp(8), .01f)
        assertEquals(9f, layout.subFontSp(8), .01f)
        assertEquals(22f, layout.mainFontSp(30), .01f)
        assertEquals(15.84f, layout.subFontSp(30), .01f)

        val singleDefault = layout.compactHeightDp(layout.mainFontSp(15), layout.subFontSp(15), false, 0)
        val dualDefault = layout.compactHeightDp(layout.mainFontSp(15), layout.subFontSp(15), true, 0)
        assertTrue(singleDefault in 38f..42f)
        assertTrue(dualDefault in 56f..60f)
        assertTrue(layout.compactHeightDp(layout.mainFontSp(22), layout.subFontSp(22), false) > singleDefault)
        assertTrue(layout.compactHeightDp(layout.mainFontSp(22), layout.subFontSp(22), true) > dualDefault)

        // Custom height clamping (0 = auto, 32..110 = custom).
        assertEquals(32f, layout.compactHeightDp(15f, 10.8f, false, 18), .01f)
        assertEquals(32f, layout.compactHeightDp(15f, 10.8f, true, 32), .01f)
        assertEquals(84f, layout.compactHeightDp(15f, 10.8f, true, 84), .01f)
        assertEquals(110f, layout.compactHeightDp(15f, 10.8f, false, 150), .01f)

        // Height-driven cover scaling within [18, 44] dp and smooth dualMix interpolation.
        assertEquals(19.84f, layout.coverSizeDp(32f, false), .01f)
        assertEquals(18f, layout.coverSizeDp(32f, true), .01f)
        assertEquals(24.8f, layout.coverSizeDp(40f, false), .01f)
        assertEquals(30.16f, layout.coverSizeDp(58f, true), .01f)
        assertEquals(44f, layout.coverSizeDp(110f, false), .01f)
        assertEquals(44f, layout.coverSizeDp(110f, true), .01f)
        val coverMidMix = layout.coverSizeDp(70f, 0.5f)
        assertTrue(coverMidMix in layout.coverSizeDp(70f, 1f)..layout.coverSizeDp(70f, 0f))

        // Slim custom heights (<48dp) automatically switch to single line to keep lyrics readable.
        assertFalse(layout.effectiveDual(true, 32))
        assertFalse(layout.effectiveDual(true, 46))
        assertTrue(layout.effectiveDual(true, 48))
        assertTrue(layout.effectiveDual(true, 0))
        assertFalse(layout.effectiveDual(false, 80))

        // Slim single-line (32dp) stays >= 13dp readable; taller dual fits cleanly without clipping.
        val (slimSingleMain, _) = layout.fitTextSizesDp(22f, 15.84f, false, 32f)
        assertTrue(slimSingleMain in 13f..20f && slimSingleMain * 1.24f <= 24.5f)
        val (dualAt48Main, dualAt48Sub) = layout.fitTextSizesDp(18f, 12.96f, true, 48f)
        assertTrue((dualAt48Main + dualAt48Sub) * 1.28f <= 40.5f)
        val (tallDualMain, tallDualSub) = layout.fitTextSizesDp(18f, 12.96f, true, 88f)
        assertEquals(18f, tallDualMain, .01f)
        assertEquals(12.96f, tallDualSub, .01f)

        // Tall corner scaling keeps 110dp capsule-like without violating notch ear invariant (h - r >= ear).
        val ear110 = minOf(14f, 300f / 6f, 110f * 0.36f)
        val r110 = layout.notchBottomCornerDp(300f, 110f, ear110, 1f, 0f)
        assertEquals(36f, r110, .01f)
        assertTrue(110f - r110 >= ear110)
        val ear32 = minOf(14f, 300f / 6f, 32f * 0.36f)
        val r32 = layout.notchBottomCornerDp(300f, 32f, ear32, 0f, 0f)
        assertTrue(32f - r32 >= ear32 - .01f)

        // Sweep edge mapping across [-w, advance + w] avoids pre-lighting p=0 and finishes smoothly at p=1.
        assertEquals(-10f, layout.sweepEdgeDp(120f, 0f), .01f)
        assertEquals(60f, layout.sweepEdgeDp(120f, 0.5f), .01f)
        assertEquals(130f, layout.sweepEdgeDp(120f, 1f), .01f)
    }

    @Test fun dynamicIslandMotionStylesCoverAllFourCurvesAndEndpoints() {
        assertEquals(360L, IslandMotion.durationMs(IslandMotionStyle.FLUID))
        assertEquals(320L, IslandMotion.durationMs(IslandMotionStyle.DISSOLVE))
        assertEquals(360L, IslandMotion.durationMs(IslandMotionStyle.SLIDE))
        assertEquals(420L, IslandMotion.durationMs(IslandMotionStyle.SPRING))

        val travel = 14f
        for (style in IslandMotionStyle.entries) {
            val start = IslandMotion.sample(style, 0f, travel)
            val mid = IslandMotion.sample(style, 0.36f, travel)
            val end = IslandMotion.sample(style, 1f, travel)
            // Start boundary: outgoing fully visible at rest, incoming invisible.
            assertEquals(1f, start.outAlpha, .001f)
            assertEquals(0f, start.outX, .001f)
            assertEquals(0f, start.outY, .001f)
            assertEquals(1f, start.outScale, .001f)
            assertEquals(0f, start.inAlpha, .001f)
            assertEquals(0f, start.inSubAlpha, .001f)
            // Mid-frame: overlap present and translation lags main lyric slightly.
            assertTrue(mid.outAlpha in 0.01f..0.95f)
            assertTrue(mid.inAlpha in 0.1f..0.95f)
            assertTrue(mid.inSubAlpha < mid.inAlpha)
            // End boundary: outgoing gone, incoming & subtitle settled cleanly at rest.
            assertEquals(0f, end.outAlpha, .001f)
            assertEquals(0f, end.outBlurHalo, .001f)
            assertEquals(1f, end.inAlpha, .001f)
            assertEquals(0f, end.inX, .001f)
            assertEquals(0f, end.inY, .001f)
            assertEquals(1f, end.inScale, .001f)
            assertEquals(1f, end.inSubAlpha, .001f)
            assertEquals(0f, end.inSubX, .001f)
            assertEquals(0f, end.inSubY, .001f)
            assertEquals(1f, end.inSubScale, .001f)
        }

        // Style-specific kinematics.
        val fluidMid = IslandMotion.sample(IslandMotionStyle.FLUID, 0.30f, travel)
        assertTrue(fluidMid.outY < 0f && fluidMid.inY > 0f && fluidMid.outBlurHalo > 0f)

        val dissolveMid = IslandMotion.sample(IslandMotionStyle.DISSOLVE, 0.35f, travel)
        assertEquals(0f, dissolveMid.outX, .001f)
        assertEquals(0f, dissolveMid.outY, .001f)
        assertEquals(0f, dissolveMid.inX, .001f)
        assertEquals(0f, dissolveMid.inY, .001f)
        assertEquals(0f, dissolveMid.inSubY, .001f)

        val slideMid = IslandMotion.sample(IslandMotionStyle.SLIDE, 0.30f, travel)
        assertTrue(slideMid.outX < 0f && slideMid.inX > 0f)
        assertEquals(0f, slideMid.outY, .001f)
        assertEquals(0f, slideMid.inY, .001f)

        val springPeak = IslandMotion.sample(IslandMotionStyle.SPRING, 0.62f, travel)
        assertTrue(springPeak.inY < 0f && springPeak.inScale > 1f)
    }

    @Test fun dynamicIslandSweepClampsAndSkipsMissingTiming() {
        val layout = DynamicIslandLayout
        assertEquals(0f, layout.lineProgress(0.0, 100L, 900L)!!, .001f)
        assertEquals(.25f, layout.lineProgress(300.0, 100L, 900L)!!, .001f)
        assertEquals(1f, layout.lineProgress(1000.0, 100L, 900L)!!, .001f)
        assertNull(layout.lineProgress(1000.0, 100L, null))
        assertNull(layout.lineProgress(1000.0, 100L, 100L))
    }

    @Test fun dynamicIslandAnchorsFollowCutoutAndClampExpandedBounds() {
        val layout = DynamicIslandLayout
        assertEquals(420 to 6, layout.anchorFor(1080, 540, 0, 80, 240, 0, 6))
        assertEquals(60 to 0, layout.anchorFor(1080, 180, 4, 64, 240, 0, 0))
        assertEquals(60 to 70, layout.anchorFor(1080, 180, 4, 64, 240, 0, 6, notch = false))
        assertEquals(420 to 0, layout.anchorFor(1080, null, 0, 0, 240, 0, 0))
        assertEquals(0 to 6, layout.anchorFor(1080, 32, 0, 80, 240, 0, 6))
        assertEquals(430 to 6, layout.anchorFor(1080, null, 0, 0, 240, 10, 6))
        assertEquals(420 to 6, layout.anchorFor(1080, -1, 0, 80, 240, 0, 6))
        assertEquals(0 to 0, layout.anchorFor(320, null, 0, 0, 360, -120, -20))
        assertEquals(50 to 66, layout.anchorFor(360, 338, 0, 42, 310, 120, 96, 200, 134))
    }

    @Test fun dynamicIslandCenterShiftAndPlaybackJitterFilteringStayRockSteady() {
        val layout = DynamicIslandLayout
        // Centered / cutout-anchored shift must NOT dither when width toggles odd vs even.
        assertEquals(0, layout.centeredWindowShiftX(1080, 540, 0, 80, 420, 0))
        assertEquals(0, layout.centeredWindowShiftX(1080, 540, 0, 80, 421, 0))
        assertEquals(0, layout.centeredWindowShiftX(1080, null, 0, 0, 420, 0))
        assertEquals(0, layout.centeredWindowShiftX(1080, null, 0, 0, 421, 0))
        assertEquals(15, layout.centeredWindowShiftX(1080, 540, 0, 80, 420, 15))
        assertEquals(15, layout.centeredWindowShiftX(1080, 540, 0, 80, 421, 15))
        // Off-center cutout still clamps cleanly when close to screen edge.
        assertEquals(-420, layout.centeredWindowShiftX(1080, 32, 0, 80, 240, 0))

        // Playback position jitter filter:
        // - sub-frame noise <=25ms and small reverse jitter [-59..-26]ms hold steady;
        // - forward drift [26..279]ms tracks smoothly at 30% (no constant 75-100ms lag);
        // - larger backward drift [-279..-60]ms converges softly at 20% of excess (no 280ms sawtooth snap);
        // - real seeks >=280ms snap immediately.
        assertEquals(5000L, layout.smoothPlaybackPosition(5000L, 5020L))
        assertEquals(5000L, layout.smoothPlaybackPosition(5000L, 4980L))
        assertEquals(5000L, layout.smoothPlaybackPosition(5000L, 4950L))
        assertEquals(4970L, layout.smoothPlaybackPosition(5000L, 4790L))
        assertEquals(5024L, layout.smoothPlaybackPosition(5000L, 5080L))
        assertEquals(5060L, layout.smoothPlaybackPosition(5000L, 5200L))
        assertEquals(5300L, layout.smoothPlaybackPosition(5000L, 5300L))
        assertEquals(4700L, layout.smoothPlaybackPosition(5000L, 4700L))
    }

    @Test fun desktopBarBalancedWrappingEliminatesEllipsisForLongLyrics() {
        // Monospace-like proxy measurement: Latin/space = 10px, CJK = 18px.
        fun measure(s: String): Float = s.sumOf { ch -> if (ch.code < 0x80) 10L else 18L }.toFloat()

        // Real-world long English lyric from user screenshot should split cleanly at comma into 2 balanced lines.
        val longEn = "And if we don't meet before I leave, I hope I'll see you later"
        val enWrapped = wrapDesktopBarLines(longEn, 420f, ::measure)
        assertEquals(2, enWrapped.size)
        assertEquals("And if we don't meet before I leave,", enWrapped[0])
        assertEquals("I hope I'll see you later", enWrapped[1])
        assertTrue(enWrapped.none { it.contains("...") || it.contains("…") })
        assertEquals(longEn, enWrapped.joinToString(" "))

        // Short line stays single line untouched.
        assertEquals(listOf("Moonlight rests"), wrapDesktopBarLines("Moonlight rests", 420f, ::measure))

        // Long Chinese lyric wraps evenly at punctuation without losing any character.
        val longZh = "如果离别之前我们没能再次相遇，希望往后某一天还能在风里重逢"
        val zhWrapped = wrapDesktopBarLines(longZh, 360f, ::measure)
        assertEquals(2, zhWrapped.size)
        assertTrue(zhWrapped[0].endsWith("，"))
        assertEquals(longZh, zhWrapped.joinToString(""))
        assertTrue(zhWrapped.none { it.contains("...") || it.contains("…") })

        // Ultra-long rap lyric expands up to 3 balanced lines with zero truncation.
        val rap = "Running through the neon rain tonight, chasing every shadow on the boulevard, never looking back until the morning light arrives"
        val rapWrapped = wrapDesktopBarLines(rap, 460f, ::measure, maxLines = 3)
        assertEquals(3, rapWrapped.size)
        assertEquals(rap, rapWrapped.joinToString(" "))
        assertTrue(rapWrapped.all { measure(it) <= 460f / 0.88f })
    }

    @Test fun pauseHideDisabledImmediateAndCustomDelays() {
        assertNull(DynamicIslandLayout.pauseHideDelayMs(false, 0))
        assertNull(DynamicIslandLayout.pauseHideDelayMs(false, 45))
        assertEquals(250L, DynamicIslandLayout.pauseHideDelayMs(true, 0))
        assertEquals(250L, DynamicIslandLayout.pauseHideDelayMs(true, -10))
        assertEquals(15000L, DynamicIslandLayout.pauseHideDelayMs(true, 15))
        assertEquals(300000L, DynamicIslandLayout.pauseHideDelayMs(true, 450))
    }

    @Test fun desktopBarDefaultsPreserveExistingStyles() {
        val defaults = LyricStyle()
        assertEquals(OverlayMode.TELEPROMPTER, defaults.overlayMode)
        assertFalse(defaults.desktopBarLocked)
        assertTrue(defaults.desktopBarDoubleTapUnlock)
        assertEquals(0.14f, defaults.desktopBarYFraction, 0.0001f)
        assertEquals(20, defaults.desktopBarFontSp)
        assertEquals(0xFFEF6B6B.toInt(), defaults.desktopBarHighlightColor)
        assertTrue(defaults.desktopBarDualLine)
        assertEquals(EntranceStyle.SMART, defaults.entranceStyle)
        assertEquals(ExitStyle.FADE, defaults.exitStyle)
        assertEquals(20, defaults.exitFlavor)
        assertEquals(DesktopBarMotionStyle.GLIDE, defaults.desktopBarMotion)
        // Passthrough policy across all 4 (locked, doubleTapUnlock) combinations.
        assertFalse(desktopBarPassthrough(locked = false, doubleTapUnlock = true))
        assertFalse(desktopBarPassthrough(locked = false, doubleTapUnlock = false))
        assertFalse(desktopBarPassthrough(locked = true, doubleTapUnlock = true))
        assertTrue(desktopBarPassthrough(locked = true, doubleTapUnlock = false))
        val desktop = defaults.copy(
            overlayMode = OverlayMode.DESKTOP_BAR,
            desktopBarLocked = true,
            desktopBarDoubleTapUnlock = false,
            entranceStyle = EntranceStyle.BOUNCE,
            exitStyle = ExitStyle.BLUR_DECAY,
            exitFlavor = 65,
            desktopBarMotion = DesktopBarMotionStyle.TYPEWRITER
        )
        assertEquals(OverlayMode.DESKTOP_BAR, desktop.overlayMode)
        assertFalse(desktop.desktopBarDoubleTapUnlock)
        assertEquals(defaults.routeKey, desktop.routeKey)
    }

    @Test fun desktopBarFollowsLanguageAndLinePreferences() {
        val lines = listOf(LyricLine(1000, "First", "第一句"), LyricLine(2000, "Next", "下一句"))
        val bar = LyricStyle(overlayMode = OverlayMode.DESKTOP_BAR)
        fun at(index: Int, style: LyricStyle) = desktopBarLines(lines, index, style, "歌名", "歌手")
        assertEquals("歌名" to "歌手", at(-1, bar))
        assertEquals("First" to "第一句", at(0, bar))
        assertEquals("First" to "Next", at(0, bar.copy(desktopBarDisplay = Display.ORIGINAL)))
        assertEquals("第一句" to "下一句", at(0, bar.copy(desktopBarDisplay = Display.TRANSLATION)))
        assertEquals("First" to "", at(0, bar.copy(desktopBarDualLine = false)))
        assertEquals("Next" to "", at(1, bar.copy(desktopBarDisplay = Display.ORIGINAL)))
        val noTranslation = listOf(LyricLine(1000, "First"), lines.last())
        assertEquals("First" to "Next", desktopBarLines(noTranslation, 0, bar, "歌名", "歌手"))
    }

    @Test fun threeOverlayModesKeepIndependentLyricDisplaySettings() {
        val lines = listOf(LyricLine(1000, "Did we bathe in the sun", "我们曾沐浴阳光吗"), LyricLine(3000, "Next line", "下一句"))
        // Teleprompter = ORIGINAL, Desktop Bar = BOTH, Dynamic Island = TRANSLATION -> zero cross-talk.
        val independent = LyricStyle(
            display = Display.ORIGINAL,
            desktopBarDisplay = Display.BOTH,
            islandDisplay = Display.TRANSLATION,
            islandDualLine = false
        )
        assertEquals(Display.ORIGINAL, independent.copy(overlayMode = OverlayMode.TELEPROMPTER).activeDisplay)
        assertEquals(Display.BOTH, independent.copy(overlayMode = OverlayMode.DESKTOP_BAR).activeDisplay)
        assertEquals(Display.TRANSLATION, independent.copy(overlayMode = OverlayMode.DYNAMIC_ISLAND).activeDisplay)

        // Desktop bar ignores teleprompter display=ORIGINAL and renders bilingual.
        assertEquals(
            "Did we bathe in the sun" to "我们曾沐浴阳光吗",
            desktopBarLines(lines, 0, independent, "Song", "Artist")
        )
        // Dynamic island ignores both teleprompter=ORIGINAL and desktopBar=BOTH, rendering translation only.
        assertEquals(
            "我们曾沐浴阳光吗" to "",
            DynamicIslandLayout.resolveLines(lines[0], "Song", independent)
        )
        // Island BOTH / ORIGINAL / fallback when translation is empty.
        assertEquals(
            "Did we bathe in the sun" to "我们曾沐浴阳光吗",
            DynamicIslandLayout.resolveLines(lines[0], "Song", independent.copy(islandDisplay = Display.BOTH))
        )
        assertEquals(
            "Did we bathe in the sun" to "",
            DynamicIslandLayout.resolveLines(lines[0], "Song", independent.copy(islandDisplay = Display.ORIGINAL))
        )
        assertEquals(
            "Only original" to "",
            DynamicIslandLayout.resolveLines(LyricLine(1000, "Only original"), "Song", independent)
        )

        // Legacy islandDisplay upgrade migration across all 6 (legacyDisplay, legacyDualLine) combinations.
        assertEquals(Display.BOTH, migrateIslandDisplay(Display.BOTH, true))
        assertEquals(Display.ORIGINAL, migrateIslandDisplay(Display.BOTH, false))
        assertEquals(Display.BOTH, migrateIslandDisplay(Display.ORIGINAL, true))
        assertEquals(Display.ORIGINAL, migrateIslandDisplay(Display.ORIGINAL, false))
        assertEquals(Display.TRANSLATION, migrateIslandDisplay(Display.TRANSLATION, true))
        assertEquals(Display.TRANSLATION, migrateIslandDisplay(Display.TRANSLATION, false))

        // Locked double-tap desktop bar shrinks window width around visible ink with 96dp minimum and full-width cap.
        assertEquals(288, desktopBarTightWidthPx(maxBarWidthPx = 1008, maxActiveInkWidthPx = 60f, density = 3f))
        assertEquals(484, desktopBarTightWidthPx(maxBarWidthPx = 1008, maxActiveInkWidthPx = 400f, density = 3f))
        assertEquals(1008, desktopBarTightWidthPx(maxBarWidthPx = 1008, maxActiveInkWidthPx = 1200f, density = 3f))
    }

    @Test fun desktopBarTransitionClassifiesPromoteCrossSlideAndReveal() {
        assertEquals(
            DesktopBarTransitionKind.REVEAL,
            DesktopBarMotion.classify("", "", "第一句", "第二句", reset = false)
        )
        assertEquals(
            DesktopBarTransitionKind.REVEAL,
            DesktopBarMotion.classify("旧歌A", "旧歌B", "旧歌B", "新歌C", reset = true)
        )
        assertEquals(
            DesktopBarTransitionKind.PROMOTE,
            DesktopBarMotion.classify("那道光直叫人作呕", "我一次又一次攀登", "我一次又一次攀登", "我一次又一次坠落", reset = false)
        )
        assertEquals(
            DesktopBarTransitionKind.CROSS_SLIDE,
            DesktopBarMotion.classify("First", "第一句", "Next", "下一句", reset = false)
        )
        assertEquals(
            DesktopBarTransitionKind.NONE,
            DesktopBarMotion.classify("同句", "次句", "同句", "次句", reset = false)
        )

        val start = DesktopBarMotion.sample(DesktopBarTransitionKind.PROMOTE, 0f, 40f)
        val mid = DesktopBarMotion.sample(DesktopBarTransitionKind.PROMOTE, 0.5f, 40f)
        val end = DesktopBarMotion.sample(DesktopBarTransitionKind.PROMOTE, 1f, 40f)
        assertEquals(1f, start.outMainAlpha, 0.001f)
        assertEquals(0f, start.inMainProgress, 0.001f)
        assertEquals(0f, start.inSecondAlpha, 0.001f)
        assertTrue(mid.inMainProgress > 0.7f && mid.inMainProgress < 1f)
        assertTrue(mid.outMainAlpha in 0f..0.4f)
        assertTrue(mid.outMainOffset < 0f && mid.inSecondOffset > 0f)
        assertEquals(0f, end.outMainAlpha, 0.001f)
        assertEquals(1f, end.inMainProgress, 0.001f)
        assertEquals(1f, end.inSecondAlpha, 0.001f)
        assertEquals(0f, end.inSecondOffset, 0.001f)

        assertEquals(0xFF102030.toInt(), DesktopBarMotion.blendColor(0xFF102030.toInt(), 0xFF506070.toInt(), 0f))
        assertEquals(0xFF506070.toInt(), DesktopBarMotion.blendColor(0xFF102030.toInt(), 0xFF506070.toInt(), 1f))
        assertEquals(0xFF304050.toInt(), DesktopBarMotion.blendColor(0xFF102030.toInt(), 0xFF506070.toInt(), 0.5f))
    }

    private val versionJson = """
        {
          "latestVersion": "1.3.0", "latestVersionCode": 4, "releasedAt": "2026-12-15",
          "releasePage": "https://aiwuxian.cc/app/",
          "packages": {
            "release": {
              "certSha256": "D8FE3F072E63FBD1F0FEA7583FC25E75A5BDE793C392D4B52CE09C09503E885C",
              "url": "https://aiwuxian.cc/app/LimbusLyric_v1.3.0_install.apk",
              "sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
              "sizeBytes": 11211649
            },
            "legacy": {
              "certSha256": "02FAD9664C88DD8CEF9D2372D53DAFF95F6A1A170186613454975350154A3FF9",
              "url": "https://aiwuxian.cc/app/LimbusLyric_v1.3.0_update.apk",
              "sha256": "abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789",
              "sizeBytes": 11211650
            }
          },
          "changelog": [
            {"version":"1.3.0","date":"2026-12-15","title":"应用内自动更新与支持中心","notes":["检查更新","按签名选包"]},
            {"version":"1.2.0","date":"","title":"混合词源","notes":["歌词微调"]}
          ]
        }
    """.trimIndent()

    @Test fun parsesUpdatePackagesAndReleaseHistory() {
        val manifest = UpdateManifestParser.parseManifest(versionJson)
        assertEquals("1.3.0", manifest.latestVersion)
        assertEquals(4, manifest.latestVersionCode)
        assertEquals("2026-12-15", manifest.releasedAt)
        assertEquals(RELEASE_PAGE_URL, manifest.releasePage)
        assertEquals(setOf("release", "legacy"), manifest.packages.keys)
        val release = manifest.packages.getValue("release")
        val legacy = manifest.packages.getValue("legacy")
        assertEquals(RELEASE_CERT_SHA256, release.certSha256)
        assertEquals(LEGACY_CERT_SHA256, legacy.certSha256)
        assertEquals(11211649L, release.sizeBytes)
        assertEquals(11211650L, legacy.sizeBytes)
        assertEquals("0123456789ABCDEF".repeat(4), release.sha256)
        assertEquals("ABCDEF0123456789".repeat(4), legacy.sha256)
        assertEquals(2, manifest.changelog.size)
        assertEquals(ReleaseEntry("1.3.0", "2026-12-15", "应用内自动更新与支持中心",
            listOf("检查更新", "按签名选包")), manifest.changelog.first())
        assertEquals("1.2.0", manifest.changelog.last().version)
    }

    @Test fun updateSelectionRequiresMatchingInstalledCertificate() {
        val manifest = UpdateManifestParser.parseManifest(versionJson)
        val legacy = requireNotNull(UpdateManifestParser.pickPackage(manifest, LEGACY_CERT_SHA256))
        val release = requireNotNull(UpdateManifestParser.pickPackage(manifest, RELEASE_CERT_SHA256))
        assertTrue(legacy.signatureMatched && legacy.url.endsWith("_update.apk"))
        assertTrue(release.signatureMatched && release.url.endsWith("_install.apk"))
        assertEquals("legacy", legacy.channel)
        assertEquals("release", release.channel)
        val fallback = requireNotNull(UpdateManifestParser.pickPackage(manifest, "00".repeat(32)))
        assertEquals("release", fallback.channel)
        assertFalse(fallback.signatureMatched)
        val bad = UpdateManifestParser.parseManifest(versionJson.replace(LEGACY_CERT_SHA256, ""))
        assertFalse(UpdateManifestParser.pickPackage(bad, LEGACY_CERT_SHA256)!!.signatureMatched)
    }

    @Test fun updatesOnlyUseOfficialHttpsAndHigherBuildNumbers() {
        assertTrue(UpdateManifestParser.isAllowedUrl("https://aiwuxian.cc/app/update.apk"))
        listOf("http://aiwuxian.cc/app/update.apk", "file:///tmp/update.apk",
            "https://aiwuxian.cc.example.com/update.apk", "https://aiwuxian.cc@evil.example/app/",
            "https://user@aiwuxian.cc/app/", "https://aiwuxian.cc:8443/app/").forEach {
            assertFalse(it, UpdateManifestParser.isAllowedUrl(it))
        }
        val invalid = UpdateManifestParser.parseManifest(versionJson.replace("https://", "http://"))
        assertTrue(invalid.packages.isEmpty())
        val manifest = UpdateManifestParser.parseManifest(versionJson)
        assertTrue(manifest.isNewerThan(3L))
        assertFalse(manifest.isNewerThan(4L))
        assertFalse(manifest.isNewerThan(5L))
        assertFalse(UpdateManifestParser.parseManifest("{}").isNewerThan(1L))
    }

    @Test fun bilingualEditorKeepsTextAndMillisecondPrecision() {
        val lines = listOf(
            LyricLine(0, "风起"),
            LyricLine(62340, "Moonlight", "月光"),
            LyricLine(62345, "Over the river", "越过河流"),
            LyricLine(64780, "Luna", "Luna")
        )
        val lrc = LyricParser.format(lines)
        assertTrue(lrc.contains("[01:02.34] Moonlight\n[01:02.34] 月光"))
        assertTrue(lrc.contains("[01:02.345] Over the river"))
        assertEquals(lines, LyricParser.parse(lrc))
        assertEquals("", LyricParser.format(emptyList()))
    }

    @Test fun sourceOrderIsCompleteStableAndRouteSpecific() {
        val defaults = LyricStyle()
        val reordered = defaults.copy(sourcePriority = listOf(LyricSource.QQ, LyricSource.QQ, LyricSource.LRCLIB))
        assertEquals(listOf(LyricSource.QQ, LyricSource.LRCLIB, LyricSource.NETEASE, LyricSource.KUGOU),
            reordered.searchOrder)
        assertEquals(defaults.searchOrder, LyricSource.normalize(emptyList()))
        assertEquals(reordered.searchOrder, LyricSource.normalize(reordered.searchOrder))
        assertNotEquals(defaults.routeKey, reordered.routeKey)
        val single = reordered.copy(mixedSource = false, primarySource = LyricSource.QQ)
        assertEquals(listOf(LyricSource.QQ), single.searchOrder)
        assertNotEquals(single.routeKey, reordered.routeKey)
        assertEquals(single.routeKey, single.copy(spacing = 10).routeKey)
    }

    @Test fun songOffsetClampsBothDirectionsWithoutOverflow() {
        assertEquals(200, adjustedOffset(100, 100))
        assertEquals(10000, adjustedOffset(9900, 500))
        assertEquals(-10000, adjustedOffset(-9900, -500))
        assertEquals(10000, adjustedOffset(10000, Int.MAX_VALUE))
        assertEquals(-10000, adjustedOffset(-10000, Int.MIN_VALUE))
        assertEquals(0, adjustedOffset(-100, 100))
    }

    @Test fun parsesLrcAndStripsWordTiming() {
        val rows = LyricParser.parse("""
            [ar:演示]
            [01:02.34]<01:02.340>风<01:02.600>起
            [00:03.005](3005,200,0)月光
        """.trimIndent())
        assertEquals(listOf(LyricLine(3005, "月光"), LyricLine(62340, "风起")), rows)
    }

    @Test fun multipleTimestampsOffsetAndDuplicateTags() {
        val rows = LyricParser.parse("[offset:-100]\n[00:01.25][00:09.000][00:09.000]副歌")
        assertEquals(listOf(1150L, 8900L), rows.map { it.timeMs })
        assertTrue(rows.all { it.text == "副歌" })
    }

    @Test fun sameStampBilingualLines() {
        assertEquals(LyricLine(10000, "Moon", "月亮"),
            LyricParser.parse("[00:10.00]Moon\n[00:10.000]月亮").single())
    }

    @Test fun translationToleranceIsInclusiveAndOneToOne() {
        val result = LyricParser.parse("[00:01]One\n[00:03]Two\n[00:05]Three",
            "[00:01.450]一\n[00:03.451]二\n[00:04.600]三")
        assertEquals(listOf("一", "", "三"), result.map { it.translation })
        val close = LyricParser.parse("[00:01]A\n[00:01.300]B", "[00:01.300]乙")
        assertEquals(listOf("", "乙"), close.map { it.translation })
    }

    @Test fun baseAndRelativeLineSizesAreBoundedAndSeeded() {
        val basic = LyricStyle(charRandomEnabled = false)
        assertEquals(listOf(30, 30), TypographyEngine.resolve("歌", 0, 2, basic).sizes)
        val line = basic.copy(lineRandomEnabled = true, lineDelta = 20)
        val sizes = (0..50).map {
            val result = TypographyEngine.resolve("歌", it, 8, line)
            assertTrue(result.lineSp in 24..36)
            assertTrue(result.sizes.all { size -> size == result.lineSp })
            assertEquals(result, TypographyEngine.resolve("歌", it, 8, line))
            result.lineSp
        }
        assertTrue(sizes.distinct().size > 1)
    }

    @Test fun relativeCharactersFollowAbsoluteLine() {
        val style = LyricStyle(lineRandomEnabled = true, lineMode = SizeMode.ABSOLUTE,
            lineMin = 40, lineMax = 40, charMode = SizeMode.RELATIVE, charDelta = 25,
            pattern = Pattern.CENTER)
        val type = TypographyEngine.resolve("夜", 3, 3, style)
        assertEquals(40, type.lineSp)
        assertEquals(listOf(35, 50, 35), type.sizes)
        assertEquals(listOf(50, 35, 50),
            TypographyEngine.resolve("夜", 3, 3, style.copy(pattern = Pattern.EDGES)).sizes)
    }

    @Test fun absoluteCharactersOverrideBothLowerLayers() {
        val style = LyricStyle(baseFontSizeSp = 60, lineRandomEnabled = true,
            charMode = SizeMode.ABSOLUTE, charMin = 35, charMax = 40)
        for (pattern in Pattern.entries) {
            val a = TypographyEngine.resolve("歌", 2, 64, style.copy(pattern = pattern))
            val b = TypographyEngine.resolve("歌", 2, 64,
                style.copy(pattern = pattern, baseFontSizeSp = 16, lineRandomEnabled = false))
            assertEquals(a.sizes, b.sizes)
            assertTrue(a.sizes.all { it in 35..40 })
        }
    }

    @Test fun clampAndReroll() {
        val style = LyricStyle(baseFontSizeSp = 200, charDelta = 500)
        val first = TypographyEngine.resolve("A", 0, 80, style)
        assertEquals(64, first.lineSp)
        assertTrue(first.sizes.all { it in 16..64 })
        assertNotEquals(first.sizes, TypographyEngine.resolve("A", 0, 80, style.copy(seed = 42)).sizes)
        assertEquals(16, TypographyEngine.resolve("B", 5, 1, style.copy(baseFontSizeSp = -1)).lineSp)
    }

    @Test fun transformRangesAndIndependentSwitches() {
        val style = LyricStyle(maxTiltDeg = 18, perspectiveStrength = 26)
        for (i in 0..80) {
            val t = TypographyEngine.resolveTransform("风", i, style)
            assertTrue(kotlin.math.abs(t.tiltDeg) in (18f * 0.35f)..18f)
            assertTrue(kotlin.math.abs(t.rotX) <= 26f && kotlin.math.abs(t.rotY) in 0.01f..26f)
            assertEquals(t.copy(tiltDeg = 0f),
                TypographyEngine.resolveTransform("风", i, style.copy(tiltEnabled = false)))
            assertEquals(t.copy(rotX = 0f, rotY = 0f),
                TypographyEngine.resolveTransform("风", i, style.copy(perspectiveEnabled = false)))
        }
        assertEquals(LineTransform(0f, 0f, 0f), TypographyEngine.resolveTransform("风", 0,
            style.copy(maxTiltDeg = 0, perspectiveStrength = 0)))
    }

    @Test fun transformIsStablePerSongAndAlternatesAcrossLines() {
        val style = LyricStyle(seed = 37, maxTiltDeg = 70, perspectiveStrength = 100)
        val series = (0..31).map { TypographyEngine.resolveTransform("月", it, style) }
        assertEquals(series, (0..31).map { TypographyEngine.resolveTransform("月", it, style.copy()) })
        assertTrue(series.zipWithNext().all { (a, b) -> a.tiltDeg * b.tiltDeg < 0f })
        assertTrue(series.all { kotlin.math.abs(it.tiltDeg) <= 35f && kotlin.math.abs(it.rotY) <= 55f })
        assertNotEquals(series.first(), TypographyEngine.resolveTransform("月", 0, style.copy(seed = 38)))
        assertNotEquals(series.first(), TypographyEngine.resolveTransform("日", 0, style))
    }

    @Test fun earlyNextLineKeepsOldOneWithoutDelayingNewOne() {
        val state = MinStayController()
        state.change(0, 0, 1200)
        state.change(1, 300, 1200)
        assertEquals(1, state.current)
        val rows = state.visible(800, 400)
        assertEquals(listOf(0, 1), rows.map { it.index })
        assertEquals(1f, rows.first().opacity(1199, 400), 0.001f)
        assertEquals(0.5f, rows.first().opacity(1400, 400), 0.001f)
        assertEquals(1, state.visible(1600, 400).single().index)
    }

    @Test fun seekAndTrackChangeDropAllHeldRows() {
        val state = MinStayController()
        state.change(5, 10, 5000)
        state.change(6, 100, 5000)
        state.change(7, 200, 5000, discontinuity = true)
        assertEquals(7, state.visible(200, 600).single().index)
        state.change(1, 300, 5000)
        assertEquals(1, state.visible(300, 600).single().index)
        state.clear()
        assertTrue(state.visible(300, 600).isEmpty())
        assertEquals(-1, state.current)
    }

    @Test fun zeroStayAndFadeRetireImmediately() {
        val state = MinStayController()
        state.change(0, 0, 0)
        state.change(1, 100, 0)
        assertEquals(1, state.visible(100, 0).single().index)
    }

    @Test fun entranceStylesCoverAllEightModesAndBilingualLock() {
        val density = 2f
        // Attack durations & stagger rules.
        assertEquals(75L, LyricMotionEngine.attackDurationMs(EntranceStyle.TYPEWRITER))
        assertEquals(220L, LyricMotionEngine.attackDurationMs(EntranceStyle.SMART))
        assertEquals(240L, LyricMotionEngine.attackDurationMs(EntranceStyle.SOFT))
        assertEquals(240L, LyricMotionEngine.attackDurationMs(EntranceStyle.RISE))
        assertEquals(240L, LyricMotionEngine.attackDurationMs(EntranceStyle.SLIDE))
        assertEquals(280L, LyricMotionEngine.attackDurationMs(EntranceStyle.BOUNCE))
        assertEquals(220L, LyricMotionEngine.attackDurationMs(EntranceStyle.TOKEN))

        assertEquals(0L, LyricMotionEngine.glyphDelayMs(EntranceStyle.TOKEN, 7, 45))
        assertEquals(5 * 28L, LyricMotionEngine.glyphDelayMs(EntranceStyle.TYPEWRITER, 5, 0))
        assertEquals(5 * 45L, LyricMotionEngine.glyphDelayMs(EntranceStyle.SMART, 5, 45))

        // SMART: vertical lift & scale settle smoothly.
        val smartStart = LyricMotionEngine.sampleEntrance(EntranceStyle.SMART, 0L, 220L, density, false, false)
        val smartEnd = LyricMotionEngine.sampleEntrance(EntranceStyle.SMART, 220L, 220L, density, false, false)
        assertEquals(0.24f, smartStart.alpha, 0.001f)
        assertEquals(12f, smartStart.dy, 0.001f)
        assertEquals(0.86f, smartStart.scale, 0.001f)
        assertEquals(1f, smartEnd.alpha, 0.001f)
        assertEquals(0f, smartEnd.dy, 0.001f)
        assertEquals(1f, smartEnd.scale, 0.001f)

        // SOFT: pure fade in place.
        val softMid = LyricMotionEngine.sampleEntrance(EntranceStyle.SOFT, 120L, 240L, density, false, false)
        assertEquals(0f, softMid.dx, 0.001f)
        assertEquals(0f, softMid.dy, 0.001f)
        assertEquals(1f, softMid.scale, 0.001f)
        assertTrue(softMid.alpha in 0.5f..0.95f)

        // TYPEWRITER: caret only on leading glyph while typing (< 95%).
        val typeLeading = LyricMotionEngine.sampleEntrance(EntranceStyle.TYPEWRITER, 30L, 75L, density, false, true)
        val typeTrailing = LyricMotionEngine.sampleEntrance(EntranceStyle.TYPEWRITER, 30L, 75L, density, false, false)
        val typeDone = LyricMotionEngine.sampleEntrance(EntranceStyle.TYPEWRITER, 75L, 75L, density, false, true)
        assertTrue(typeLeading.showCaret)
        assertFalse(typeTrailing.showCaret)
        assertFalse(typeDone.showCaret)

        // RISE & SLIDE directional offsets.
        val riseStart = LyricMotionEngine.sampleEntrance(EntranceStyle.RISE, 0L, 240L, density, false, false)
        assertEquals(0f, riseStart.dx, 0.001f)
        assertEquals(26f, riseStart.dy, 0.001f)
        val slideStart = LyricMotionEngine.sampleEntrance(EntranceStyle.SLIDE, 0L, 240L, density, false, false)
        assertEquals(-30f, slideStart.dx, 0.001f)
        assertEquals(0f, slideStart.dy, 0.001f)

        // BOUNCE overshoots slightly past rest before settling.
        val bouncePeak = LyricMotionEngine.sampleEntrance(EntranceStyle.BOUNCE, 182L, 280L, density, false, false)
        val bounceEnd = LyricMotionEngine.sampleEntrance(EntranceStyle.BOUNCE, 280L, 280L, density, false, false)
        assertTrue(bouncePeak.scale > 1f)
        assertTrue(bouncePeak.dy < 0f)
        assertEquals(1f, bounceEnd.scale, 0.001f)
        assertEquals(0f, bounceEnd.dy, 0.001f)

        // TOKEN starts at zero alpha and lifts subtly together.
        val tokenStart = LyricMotionEngine.sampleEntrance(EntranceStyle.TOKEN, 0L, 220L, density, false, false)
        val tokenEnd = LyricMotionEngine.sampleEntrance(EntranceStyle.TOKEN, 220L, 220L, density, false, false)
        assertEquals(0f, tokenStart.alpha, 0.001f)
        assertEquals(8f, tokenStart.dy, 0.001f)
        assertEquals(1f, tokenEnd.alpha, 0.001f)
        assertEquals(0f, tokenEnd.dy, 0.001f)

        // Bilingual subtitle stays spatially locked across every style.
        for (style in EntranceStyle.entries) {
            val sub = LyricMotionEngine.sampleEntrance(style, 60L, 220L, density, isSub = true, isLeadingTyping = true)
            assertEquals(0f, sub.dx, 0.001f)
            assertEquals(0f, sub.dy, 0.001f)
            assertEquals(1f, sub.scale, 0.001f)
            assertFalse(sub.showCaret)
            assertTrue(sub.alpha in 0f..1f)
        }

        // RANDOM determinism & coverage.
        val resolved = (0..64).map { LyricMotionEngine.resolveEntrance(EntranceStyle.RANDOM, it) }
        assertEquals(resolved, (0..64).map { LyricMotionEngine.resolveEntrance(EntranceStyle.RANDOM, it) })
        assertTrue(resolved.none { it == EntranceStyle.RANDOM })
        assertTrue(resolved.distinct().size >= 5)
    }

    @Test fun exitStylesCoverAllTenModesWithPcFaithfulPhysics() {
        val density = 2f
        // INSTANT
        assertEquals(0L, LyricMotionEngine.effectiveExitDurationMs(ExitStyle.INSTANT, 520))
        assertEquals(0, LyricMotionEngine.maxVisibleExitMs(ExitStyle.INSTANT, 520))
        assertEquals(0f, LyricMotionEngine.sampleBlockExit(ExitStyle.INSTANT, 0.2f, 50, 1, density).alpha, 0.001f)

        // FADE upward drift scales with flavor.
        val fadeFlat = LyricMotionEngine.sampleBlockExit(ExitStyle.FADE, 0.5f, 0, 1, density)
        val fadeLift = LyricMotionEngine.sampleBlockExit(ExitStyle.FADE, 0.5f, 80, 1, density)
        assertEquals(0f, fadeFlat.dy, 0.001f)
        assertTrue(fadeLift.dy < -20f)
        assertEquals(0.5f, fadeLift.alpha, 0.01f)

        // SHRINK pre-tension swell followed by compact shrink.
        assertTrue(LyricMotionEngine.effectiveExitDurationMs(ExitStyle.SHRINK, 520) < 520L)
        val shrinkSwell = LyricMotionEngine.sampleBlockExit(ExitStyle.SHRINK, 0.17f, 80, 1, density)
        val shrinkLate = LyricMotionEngine.sampleBlockExit(ExitStyle.SHRINK, 0.85f, 80, 1, density)
        assertTrue(shrinkSwell.scale > 1f)
        assertTrue(shrinkLate.scale < 0.9f)
        assertTrue(shrinkLate.dy > 0f)

        // HOP_DROP arcs up with full early alpha, then drops down with deterministic tilt sign.
        val hopDuration = LyricMotionEngine.effectiveExitDurationMs(ExitStyle.HOP_DROP, 520)
        assertTrue(hopDuration > 520L)
        val hopEarly = LyricMotionEngine.sampleBlockExit(ExitStyle.HOP_DROP, 0.15f, 60, 0, density)
        val hopApex = LyricMotionEngine.sampleBlockExit(ExitStyle.HOP_DROP, 0.30f, 60, 0, density)
        val hopLateEven = LyricMotionEngine.sampleBlockExit(ExitStyle.HOP_DROP, 0.90f, 60, 0, density)
        val hopLateOdd = LyricMotionEngine.sampleBlockExit(ExitStyle.HOP_DROP, 0.90f, 60, 1, density)
        assertEquals(1f, hopEarly.alpha, 0.001f)
        assertTrue(hopApex.dy < -50f)
        assertTrue(hopLateEven.dy > 50f)
        assertTrue(hopLateEven.rotDeg * hopLateOdd.rotDeg < 0f)

        // SOFT_DRIFT gravity curve deepens with flavor.
        val driftLow = LyricMotionEngine.sampleBlockExit(ExitStyle.SOFT_DRIFT, 0.7f, 0, 1, density)
        val driftHigh = LyricMotionEngine.sampleBlockExit(ExitStyle.SOFT_DRIFT, 0.7f, 80, 1, density)
        assertTrue(driftLow.dy > 0f && driftHigh.dy > driftLow.dy * 3f)
        assertTrue(driftHigh.scale < 1f)

        // BLUR_DECAY scatter radius grows monotonically and scales with flavor.
        assertTrue(LyricMotionEngine.effectiveExitDurationMs(ExitStyle.BLUR_DECAY, 520) > 520L)
        val blurStart = LyricMotionEngine.sampleBlockExit(ExitStyle.BLUR_DECAY, 0f, 60, 1, density)
        val blurMid = LyricMotionEngine.sampleBlockExit(ExitStyle.BLUR_DECAY, 0.5f, 60, 1, density)
        val blurEnd = LyricMotionEngine.sampleBlockExit(ExitStyle.BLUR_DECAY, 1f, 60, 1, density)
        assertEquals(0f, blurStart.scatterRadiusPx, 0.001f)
        assertTrue(blurMid.scatterRadiusPx > 1f && blurEnd.scatterRadiusPx > blurMid.scatterRadiusPx)
        assertTrue(blurEnd.scale > 1f)

        // PER_CHAR shuffled ranks, per-glyph stagger, rotation, and echo ghost.
        assertTrue(LyricMotionEngine.isPerGlyphExit(ExitStyle.PER_CHAR))
        val ranksA = LyricMotionEngine.shuffleRanks(8, 1234)
        val ranksB = LyricMotionEngine.shuffleRanks(8, 1234)
        assertArrayEquals(ranksA, ranksB, 0.0001f)
        assertTrue(ranksA.all { it in 0f..1f })
        assertEquals(8, ranksA.toSet().size)
        val charEarly = LyricMotionEngine.sampleGlyphExit(ExitStyle.PER_CHAR, 0.28f, 60, 0f, 0.1f, 42, density)
        val charLate = LyricMotionEngine.sampleGlyphExit(ExitStyle.PER_CHAR, 0.28f, 60, 1f, 0.9f, 43, density)
        assertTrue(charEarly.alpha < charLate.alpha)
        assertTrue(charEarly.ghostAlpha > 0f)
        assertTrue(kotlin.math.abs(charEarly.rotDeg) <= 7.5f)
        assertEquals(0f, LyricMotionEngine.sampleGlyphExit(ExitStyle.PER_CHAR, 1f, 60, 0f, 0.1f, 42, density).ghostAlpha, 0.001f)

        // WIPE_LTR & WIPE_RTL directional mirror symmetry.
        assertTrue(LyricMotionEngine.isPerGlyphExit(ExitStyle.WIPE_LTR))
        assertTrue(LyricMotionEngine.isPerGlyphExit(ExitStyle.WIPE_RTL))
        val ltr = LyricMotionEngine.sampleGlyphExit(ExitStyle.WIPE_LTR, 0.40f, 50, 0f, 0.25f, 9, density)
        val rtl = LyricMotionEngine.sampleGlyphExit(ExitStyle.WIPE_RTL, 0.40f, 50, 0f, 0.75f, 9, density)
        assertEquals(ltr.alpha, rtl.alpha, 0.0001f)
        assertEquals(-ltr.dx, rtl.dx, 0.0001f)
        assertEquals(ltr.scale, rtl.scale, 0.0001f)
        assertEquals(ltr.ghostAlpha, rtl.ghostAlpha, 0.0001f)
        assertEquals(-ltr.ghostDx, rtl.ghostDx, 0.0001f)
        assertTrue(ltr.dx > 0f && rtl.dx < 0f)
        assertTrue(ltr.ghostAlpha > 0f)
        val ltrEnd = LyricMotionEngine.sampleGlyphExit(ExitStyle.WIPE_LTR, 1f, 50, 0f, 0.25f, 9, density)
        assertTrue(ltrEnd.dx in (6f * density)..(7.1f * density))
        assertEquals(0f, ltrEnd.ghostAlpha, 0.0001f)

        // RANDOM never returns INSTANT or RANDOM, and maxVisibleExitMs protects longest style.
        val randomExits = (0..80).map { LyricMotionEngine.resolveExit(ExitStyle.RANDOM, it) }
        assertEquals(randomExits, (0..80).map { LyricMotionEngine.resolveExit(ExitStyle.RANDOM, it) })
        assertTrue(randomExits.none { it == ExitStyle.INSTANT || it == ExitStyle.RANDOM })
        assertTrue(randomExits.distinct().size >= 6)
        assertTrue(LyricMotionEngine.maxVisibleExitMs(ExitStyle.RANDOM, 520) >= hopDuration.toInt())
    }

    @Test fun desktopBarMotionStylesCoverAllSixModes() {
        // Adaptive TYPEWRITER duration & progressive reveal fraction.
        val shortDur = DesktopBarMotion.durationFor(DesktopBarTransitionKind.PROMOTE, DesktopBarMotionStyle.TYPEWRITER, 4)
        val longDur = DesktopBarMotion.durationFor(DesktopBarTransitionKind.PROMOTE, DesktopBarMotionStyle.TYPEWRITER, 24)
        assertEquals(300L, shortDur)
        assertEquals(976L, longDur)
        val twStart = DesktopBarMotion.sample(DesktopBarTransitionKind.PROMOTE, 0f, 40f, DesktopBarMotionStyle.TYPEWRITER)
        val twMid = DesktopBarMotion.sample(DesktopBarTransitionKind.PROMOTE, 0.55f, 40f, DesktopBarMotionStyle.TYPEWRITER)
        val twEnd = DesktopBarMotion.sample(DesktopBarTransitionKind.PROMOTE, 1f, 40f, DesktopBarMotionStyle.TYPEWRITER)
        assertEquals(0f, twStart.inMainRevealFraction, 0.001f)
        assertTrue(twMid.inMainRevealFraction in 0.4f..0.6f)
        assertEquals(1f, twEnd.inMainRevealFraction, 0.001f)

        // BOUNCE spring overshoot on PROMOTE and CROSS_SLIDE.
        assertEquals(440L, DesktopBarMotion.durationFor(DesktopBarTransitionKind.PROMOTE, DesktopBarMotionStyle.BOUNCE))
        assertEquals(400L, DesktopBarMotion.durationFor(DesktopBarTransitionKind.CROSS_SLIDE, DesktopBarMotionStyle.BOUNCE))
        assertEquals(300L, DesktopBarMotion.durationFor(DesktopBarTransitionKind.REVEAL, DesktopBarMotionStyle.BOUNCE))
        val bouncePromoPeak = DesktopBarMotion.sample(DesktopBarTransitionKind.PROMOTE, 0.62f, 40f, DesktopBarMotionStyle.BOUNCE)
        val bouncePromoEnd = DesktopBarMotion.sample(DesktopBarTransitionKind.PROMOTE, 1f, 40f, DesktopBarMotionStyle.BOUNCE)
        assertTrue(bouncePromoPeak.inMainProgress > 1f)
        assertEquals(1f, bouncePromoEnd.inMainProgress, 0.001f)
        val bounceCrossPeak = DesktopBarMotion.sample(DesktopBarTransitionKind.CROSS_SLIDE, 0.65f, 40f, DesktopBarMotionStyle.BOUNCE)
        assertTrue(bounceCrossPeak.inMainOffset < 0f && bounceCrossPeak.inMainScale > 1f)

        // SLIDE horizontal translation with zero vertical travel.
        assertEquals(380L, DesktopBarMotion.durationFor(DesktopBarTransitionKind.PROMOTE, DesktopBarMotionStyle.SLIDE))
        val slideMid = DesktopBarMotion.sample(DesktopBarTransitionKind.PROMOTE, 0.30f, 40f, DesktopBarMotionStyle.SLIDE, slidePx = 60f)
        val slideEnd = DesktopBarMotion.sample(DesktopBarTransitionKind.PROMOTE, 1f, 40f, DesktopBarMotionStyle.SLIDE, slidePx = 60f)
        assertTrue(slideMid.outMainOffsetX < 0f && slideMid.inMainOffsetX > 0f)
        assertEquals(0f, slideMid.outMainOffset, 0.001f)
        assertEquals(0f, slideMid.inMainOffset, 0.001f)
        assertEquals(0f, slideEnd.inMainOffsetX, 0.001f)

        // FADE pure opacity cross-dissolve in place.
        assertEquals(320L, DesktopBarMotion.durationFor(DesktopBarTransitionKind.CROSS_SLIDE, DesktopBarMotionStyle.FADE))
        val fadeMid = DesktopBarMotion.sample(DesktopBarTransitionKind.CROSS_SLIDE, 0.40f, 40f, DesktopBarMotionStyle.FADE)
        assertEquals(0f, fadeMid.outMainOffset, 0.001f)
        assertEquals(0f, fadeMid.inMainOffset, 0.001f)
        assertEquals(0f, fadeMid.outMainOffsetX, 0.001f)
        assertEquals(0f, fadeMid.inMainOffsetX, 0.001f)
        assertEquals(1f, fadeMid.outMainScale, 0.001f)
        assertEquals(1f, fadeMid.inMainScale, 0.001f)
        assertTrue(fadeMid.outMainAlpha in 0.05f..0.95f && fadeMid.inMainAlpha in 0.05f..0.95f)

        // RANDOM determinism & concrete coverage.
        val seeds = (0..40).map { "line-$it|next-${it + 1}" }
        val resolved = seeds.map { DesktopBarMotion.resolveStyle(DesktopBarMotionStyle.RANDOM, it) }
        assertEquals(resolved, seeds.map { DesktopBarMotion.resolveStyle(DesktopBarMotionStyle.RANDOM, it) })
        assertTrue(resolved.none { it == DesktopBarMotionStyle.RANDOM })
        assertTrue(resolved.distinct().size >= 4)
    }

    @Test fun displayAreaMathCoversDanmakuAnchorsCustomAndSafeClamping() {
        val defaults = LyricStyle()
        assertEquals(DisplayAreaAnchor.TOP, defaults.displayAreaAnchor)
        assertEquals(100, defaults.displayAreaPercent)
        assertEquals(NormalizedArea(0f, 0f, 1f, 1f), DisplayAreaMath.resolveNormalized(defaults))
        assertEquals("全屏 100%", DisplayAreaMath.shortBadge(defaults))

        // Danmaku TOP presets: 25%, 50%, 75%, 100%.
        val topQuarter = defaults.copy(displayAreaAnchor = DisplayAreaAnchor.TOP, displayAreaPercent = 25)
        assertEquals(NormalizedArea(0f, 0f, 1f, 0.25f), DisplayAreaMath.resolveNormalized(topQuarter))
        assertEquals("顶部 25%", DisplayAreaMath.shortBadge(topQuarter))
        assertEquals(defaults.routeKey, topQuarter.routeKey)

        val centerHalf = defaults.copy(displayAreaAnchor = DisplayAreaAnchor.CENTER, displayAreaPercent = 50)
        val centerNorm = DisplayAreaMath.resolveNormalized(centerHalf)
        assertEquals(0.25f, centerNorm.top, 0.0001f)
        assertEquals(0.75f, centerNorm.bottom, 0.0001f)
        assertEquals("居中 50%", DisplayAreaMath.shortBadge(centerHalf))

        val bottom30 = defaults.copy(displayAreaAnchor = DisplayAreaAnchor.BOTTOM, displayAreaPercent = 30)
        val bottomNorm = DisplayAreaMath.resolveNormalized(bottom30)
        assertEquals(0.70f, bottomNorm.top, 0.0001f)
        assertEquals(1.0f, bottomNorm.bottom, 0.0001f)

        // Clamp out-of-range percent (<20 or >100).
        val tinyPct = defaults.copy(displayAreaPercent = 5)
        assertEquals(0.20f, DisplayAreaMath.resolveNormalized(tinyPct).bottom, 0.0001f)

        // Custom bounds: reversed, NaN, and below minimum span (min height 20%, min width 30%).
        val sanitizedReversed = DisplayAreaMath.sanitizeCustom(0.8f, 0.7f, 0.2f, 0.1f)
        assertEquals(0.2f, sanitizedReversed.left, 0.0001f)
        assertEquals(0.8f, sanitizedReversed.right, 0.0001f)
        assertEquals(0.1f, sanitizedReversed.top, 0.0001f)
        assertEquals(0.7f, sanitizedReversed.bottom, 0.0001f)

        val sanitizedTiny = DisplayAreaMath.sanitizeCustom(0.95f, 0.96f, 0.98f, 0.99f)
        assertTrue(sanitizedTiny.right - sanitizedTiny.left >= DisplayAreaMath.MIN_WIDTH_FRAC - 0.0001f)
        assertTrue(sanitizedTiny.bottom - sanitizedTiny.top >= DisplayAreaMath.MIN_HEIGHT_FRAC - 0.0001f)
        assertTrue(sanitizedTiny.left >= 0f && sanitizedTiny.right <= 1f)
        assertTrue(sanitizedTiny.top >= 0f && sanitizedTiny.bottom <= 1f)

        val sanitizedNan = DisplayAreaMath.sanitizeCustom(Float.NaN, Float.NEGATIVE_INFINITY, Float.POSITIVE_INFINITY, Float.NaN)
        assertTrue(sanitizedNan.left in 0f..1f && sanitizedNan.right in 0f..1f)
        assertTrue(sanitizedNan.top in 0f..1f && sanitizedNan.bottom in 0f..1f)
        assertTrue(sanitizedNan.right - sanitizedNan.left >= DisplayAreaMath.MIN_WIDTH_FRAC - 0.0001f)
        assertTrue(sanitizedNan.bottom - sanitizedNan.top >= DisplayAreaMath.MIN_HEIGHT_FRAC - 0.0001f)

        // Pixel projection inside safe insets.
        val px = DisplayAreaMath.computePixelBounds(40f, 100f, 1040f, 2100f, topQuarter)
        assertEquals(40f, px.left, 0.01f)
        assertEquals(100f, px.top, 0.01f)
        assertEquals(1040f, px.right, 0.01f)
        assertEquals(600f, px.bottom, 0.01f)
        assertFalse(px.isEmpty)

        val emptyPx = DisplayAreaMath.computePixelBounds(100f, 200f, 100f, 200f, defaults)
        assertTrue(emptyPx.isEmpty)
    }

    @Test fun feedbackLogBundlerRedactsFoldsAndCompressesWithinLimits() {
        val raw = """
            2026-12-24 10:00:01.100 [I] [Net] Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.secret
            2026-12-24 10:00:02.200 [I] [Auth] api_key=sk-proj-1234567890abcdef password=mySecret99
            2026-12-24 10:00:03.300 [I] [Path] file=/storage/emulated/0/Music/a.lrc cache=/data/user/0/com.limbuslyric.android/cache
        """.trimIndent()
        val redacted = FeedbackLogBundler.redact(raw)
        assertFalse(redacted.contains("eyJhbGci"))
        assertFalse(redacted.contains("sk-proj-1234567890abcdef"))
        assertFalse(redacted.contains("mySecret99"))
        assertTrue(redacted.contains("<REDACTED>"))
        assertTrue(redacted.contains("/storage/emulated/<USER>"))
        assertTrue(redacted.contains("/data/user/<USER>"))

        // Noise folding collapses repeated non-important lines while keeping [E]/[W] lines.
        val noisy = listOf(
            "2026-12-24 10:01:00.001 [I] [Tick] sync frame 1",
            "2026-12-24 10:01:00.100 [I] [Tick] sync frame 2",
            "2026-12-24 10:01:00.200 [I] [Tick] sync frame 3",
            "2026-12-24 10:01:00.300 [I] [Tick] sync frame 4",
            "2026-12-24 10:01:00.400 [I] [Tick] sync frame 5",
            "2026-12-24 10:01:00.500 [E] [Overlay] 悬浮窗异常 IOException",
            "2026-12-24 10:01:00.600 [E] [Overlay] 悬浮窗异常 IOException"
        )
        val folded = FeedbackLogBundler.foldNoise(noisy)
        assertTrue(folded.any { it.contains("已折叠 3 条重复诊断日志") })
        assertEquals(2, folded.count { it.contains("[E] [Overlay]") })

        // End-to-end bundle build with today + rotated + another date file.
        val tempDir = Files.createTempDirectory("limbus-logs-test").toFile()
        try {
            File(tempDir, "LimbusLyric_Android_20261223.log").writeText("2026-12-23 09:00:00.000 [I] [Old] yesterday\n")
            File(tempDir, "LimbusLyric_Android_20261224.log.1").writeText(
                "2026-12-24 08:00:00.000 [I] [App] rotated token=topsecret123\n"
            )
            File(tempDir, "LimbusLyric_Android_20261224.log").writeText(
                "2026-12-24 12:00:00.000 [I] [App] active session\n" +
                    "2026-12-24 12:00:05.000 [E] [LyricRepo] 请求超时 TimeoutException\n"
            )
            val bundle = FeedbackLogBundler.buildTodayBundle(tempDir, "2026-12-24")
            assertTrue(bundle.hasLog)
            assertEquals("2026-12-24", bundle.date)
            assertEquals(2, bundle.fileCount)
            assertFalse(bundle.previewText.contains("yesterday"))
            assertFalse(bundle.previewText.contains("topsecret123"))
            assertTrue(bundle.previewText.contains("请求超时"))
            assertTrue(bundle.summary.length <= FeedbackLogBundler.MAX_SUMMARY_CHARS)
            assertTrue(bundle.gzipBase64.isNotEmpty())
            assertTrue(bundle.gzipBase64.length <= FeedbackLogBundler.HARD_B64_LIMIT)
            assertFalse(bundle.gzipBase64.contains("\n"))

            // Verify Base64 -> single valid GZIP member -> valid UTF-8 matching previewText.
            val gzBytes = Base64.getDecoder().decode(bundle.gzipBase64)
            val unzipped = GZIPInputStream(ByteArrayInputStream(gzBytes)).use { it.readBytes().toString(Charsets.UTF_8) }
            assertEquals(bundle.previewText, unzipped)

            val emptyDir = Files.createTempDirectory("limbus-logs-empty").toFile()
            try {
                val empty = FeedbackLogBundler.buildTodayBundle(emptyDir, "2026-12-24")
                assertFalse(empty.hasLog)
                assertEquals("", empty.gzipBase64)
            } finally {
                emptyDir.deleteRecursively()
            }
        } finally {
            tempDir.deleteRecursively()
        }
    }

    @Test fun feedbackPayloadBuilderEnforcesServerProtocolAndSizeLimits() {
        val env = FeedbackEnvironment(
            versionName = "1.6.3",
            versionCode = 13L,
            envSummary = "Android 14 (API 34) | Xiaomi 14 | 1080x2400 | 3D艺术提词 | 网易云音乐",
            detailText = "【设备与播放器信息】\n系统：Android 14\n模式：3D艺术提词 · 显示区域：顶部 50%"
        )
        val draft = FeedbackDraft(
            category = "显示与悬浮窗",
            content = "希望把显示区域调成顶部半屏后切换横屏也能自适应。",
            contact = "123456789",
            attachLog = true
        )
        val tempDir = Files.createTempDirectory("limbus-payload-log").toFile()
        try {
            File(tempDir, "LimbusLyric_Android_20261224.log").writeText(
                "2026-12-24 14:00:00.000 [I] [App] test log line\n"
            )
            val bundle = FeedbackLogBundler.buildTodayBundle(tempDir, "2026-12-24")

            val built = FeedbackPayloadBuilder.build(env, draft, bundle)
            assertFalse(built.userTextTooLong)
            assertTrue(built.attachedLog)
            assertTrue(built.json.toByteArray(Charsets.UTF_8).size <= FeedbackPayloadBuilder.MAX_ATTACHED_BODY_BYTES)
            val obj = JSONObject(built.json)
            assertTrue(obj.getString("platform").contains("Android"))
            assertEquals("显示与悬浮窗", obj.getString("category"))
            assertEquals("v1.6.3", obj.getString("version"))
            assertTrue(obj.getString("content").startsWith(draft.content))
            assertTrue(obj.getString("content").contains("【设备与播放器信息】"))
            assertEquals(bundle.gzipBase64, obj.getString("log_gzip_b64"))
            assertTrue(obj.getString("log_summary").isNotBlank())

            // Without log: total UTF-8 JSON must stay <= 8192 bytes even with huge detail suffix.
            val hugeDetailEnv = env.copy(detailText = "诊断".repeat(5000))
            val plain = FeedbackPayloadBuilder.build(hugeDetailEnv, draft.copy(attachLog = false), bundle)
            assertFalse(plain.userTextTooLong)
            assertFalse(plain.attachedLog)
            assertTrue(plain.json.toByteArray(Charsets.UTF_8).size <= FeedbackPayloadBuilder.MAX_PLAIN_BODY_BYTES)
            val plainObj = JSONObject(plain.json)
            assertFalse(plainObj.has("log_gzip_b64"))
            assertTrue(plainObj.getString("content").startsWith(draft.content))
            assertTrue(plainObj.getString("content").length <= FeedbackPayloadBuilder.MAX_CONTENT_CHARS)

            // Over-limit user text rejected rather than silently truncated.
            val tooLong = FeedbackPayloadBuilder.build(env, draft.copy(content = "测".repeat(2005)), null)
            assertTrue(tooLong.userTextTooLong)

            // Server response parser checks.
            assertEquals(
                FeedbackSubmitResult.Success(42, true),
                FeedbackPayloadBuilder.parseServerResponse(200, """{"ok":true,"id":42}""", true)
            )
            val rateErr = FeedbackPayloadBuilder.parseServerResponse(
                429, """{"ok":false,"error":"提交太频繁啦，每小时最多提交 6 条，请稍后再试。"}""", false
            )
            assertTrue(rateErr is FeedbackSubmitResult.Failure && rateErr.message.contains("提交太频繁"))
            val badJson = FeedbackPayloadBuilder.parseServerResponse(502, "<html>bad gateway</html>", false)
            assertTrue(badJson is FeedbackSubmitResult.Failure)
        } finally {
            tempDir.deleteRecursively()
        }
    }

    @Test fun desktopBarBottomAnchorSurvivesWrappingAndOutgoingHeightRelease() {
        val area = 1000
        val safe = desktopBarMaxSafeHeightPx(2f, 60f, 40f, 88)
        assertEquals(435, safe) // 3 + 2 rows with line spacing, gap, padding and header
        assertEquals(249, desktopBarMaxSafeHeightPx(2f, 60f, null, 0))
        assertEquals(565, desktopBarTravelPx(area, safe))
        // Short, wrapped, outgoing height held, released, short again.
        for (height in listOf(180, 400, 400, 180, 180, safe)) {
            val y = desktopBarAnchorY(0.88f, area, height, safe)
            assertEquals(497, y)
            assertTrue(y + height <= area)
        }
        assertEquals(280, desktopBarAnchorY(0.88f, area, 720, safe))
        assertEquals(0, desktopBarTravelPx(320, safe))
        assertEquals(0, desktopBarAnchorY(0.88f, 320, 180, safe))
    }

    @Test fun desktopBarWidthResetsOnRotationAndEveryLayoutKeyChange() {
        val landscape = DesktopBarWidthKey(1800, "regular", 22, true, Display.BOTH, DesktopBarMotionStyle.SLIDE)
        val widths = DesktopBarWidthState(landscape)
        assertEquals(1500, widths.include(1500))
        fun change(next: DesktopBarWidthKey<String>) {
            assertTrue(widths.configure(next))
            assertEquals(0, widths.widestPx)
            assertEquals(300, widths.include(300))
            assertEquals(800, widths.include(800))
            assertFalse(widths.configure(next))
            assertEquals(800, widths.include(200))
        }
        change(landscape.copy(maxBarWidthPx = 900))
        change(widths.key.copy(dualLine = false))
        assertTrue(widths.key.reserveSlide)
        change(widths.key.copy(motion = DesktopBarMotionStyle.FADE))
        assertFalse(widths.key.reserveSlide)
        change(widths.key.copy(face = "bold"))
        change(widths.key.copy(sizeSp = 18))
        change(widths.key.copy(display = Display.ORIGINAL))
    }

    @Test fun desktopBarSeekResetsMotionButOnlyNewSongClearsWidth() {
        val key = DesktopBarWidthKey(900, "regular", 22, true, Display.ORIGINAL, DesktopBarMotionStyle.GLIDE)
        val widths = DesktopBarWidthState(key)
        widths.include(800)
        fun advance(resetAnimation: Boolean, resetWidth: Boolean): DesktopBarTransitionKind {
            val restart = widths.prepare(key, resetAnimation, resetWidth)
            return DesktopBarMotion.classify("A", "B", "B", "C", reset = restart)
        }
        assertEquals(DesktopBarTransitionKind.PROMOTE, advance(resetAnimation = false, resetWidth = false))
        assertEquals(DesktopBarTransitionKind.REVEAL, advance(resetAnimation = true, resetWidth = false))
        assertEquals(800, widths.include(300))
        assertEquals(DesktopBarTransitionKind.REVEAL, advance(resetAnimation = true, resetWidth = true))
        assertEquals(300, widths.include(300))
    }

    @Test fun desktopBarUnlockConsumesRemainderAndRequiresFreshDown() {
        for (cancelled in listOf(false, true)) {
            val gate = DesktopBarTouchGate()
            gate.onDoubleTapUnlock()
            gate.disarm() // locked -> unlocked render during the second tap
            assertTrue(gate.ignoreUntilUp)
            gate.pointerChanged(900f)
            assertNull(gate.move(940f, 4))
            assertFalse(gate.dragArmed)
            assertFalse(gate.dragging)
            assertFalse(gate.finish(cancelled))
            assertFalse(gate.ignoreUntilUp)
            assertNull(gate.move(100f, 4))
            gate.down(120f)
            assertNull(gate.move(122f, 4))
            assertEquals(12f, requireNotNull(gate.move(132f, 4)), 0f)
            assertTrue(gate.finish())
            assertFalse(gate.finish())
            gate.down(140f)
            gate.disarm() // re-lock mid-gesture
            assertNull(gate.move(200f, 4))
            assertFalse(gate.finish())
        }
    }

    @Test fun desktopBarMotionOffsetsUseTheRoundedRestingTarget() {
        for (offset in listOf(-1.25f, -0.125f, 0f)) {
            assertEquals(151f + offset, desktopBarCenterX(301, offset), 0f)
            assertEquals(58f + offset, desktopBarBaseline(42.25f, 1, 15.5f, offset), 0f)
        }
    }

    @Test fun desktopBarAnchorYAndTightWidthStayStableAcrossLineWrapping() {
        val areaH = 2200
        val refH = 160
        // Normal vertical positions keep params.y strictly identical (0px jump) across 1-, 2-, and 3-line view heights.
        val y1 = com.limbuslyric.android.overlay.desktopBarAnchorY(0.14f, areaH, 160, refH)
        val y2 = com.limbuslyric.android.overlay.desktopBarAnchorY(0.14f, areaH, 240, refH)
        val y3 = com.limbuslyric.android.overlay.desktopBarAnchorY(0.14f, areaH, 320, refH)
        assertEquals(y1, y2)
        assertEquals(y2, y3)

        // Near bottom edge: still clamps cleanly so tall wrapped lyrics never overflow off screen.
        val bottomClamped = com.limbuslyric.android.overlay.desktopBarAnchorY(0.95f, areaH, 320, refH)
        assertEquals(areaH - 320, bottomClamped)

        // Tight width is always even, bounded by maxBarWidthPx, and reserves horizontal slide headroom.
        val wOdd = com.limbuslyric.android.overlay.desktopBarTightWidthPx(1009, 413.2f, 3f, slidePx = 0f)
        val wSlide = com.limbuslyric.android.overlay.desktopBarTightWidthPx(1009, 413.2f, 3f, slidePx = 90f)
        val wCap = com.limbuslyric.android.overlay.desktopBarTightWidthPx(1009, 1200f, 3f, slidePx = 90f)
        assertEquals(0, wOdd % 2)
        assertEquals(0, wSlide % 2)
        assertEquals(0, wCap % 2)
        assertTrue(wSlide > wOdd)
        assertTrue(wCap <= 1009)
    }
}

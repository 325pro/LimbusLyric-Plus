package com.limbuslyric.android

import com.limbuslyric.android.community.CommunityPackage
import com.limbuslyric.android.community.CommunityRelease
import com.limbuslyric.android.lyrics.LyricLine
import com.limbuslyric.android.lyrics.LyricParser
import com.limbuslyric.android.overlay.*
import com.limbuslyric.android.update.*
import org.junit.Assert.*
import org.junit.Test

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

    @Test fun desktopBarDefaultsPreserveExistingStyles() {
        val defaults = LyricStyle()
        assertEquals(OverlayMode.TELEPROMPTER, defaults.overlayMode)
        assertFalse(defaults.desktopBarLocked)
        assertEquals(0.14f, defaults.desktopBarYFraction, 0.0001f)
        assertEquals(20, defaults.desktopBarFontSp)
        assertEquals(0xFFEF6B6B.toInt(), defaults.desktopBarHighlightColor)
        assertTrue(defaults.desktopBarDualLine)
        val desktop = defaults.copy(overlayMode = OverlayMode.DESKTOP_BAR, desktopBarLocked = true)
        assertEquals(OverlayMode.DESKTOP_BAR, desktop.overlayMode)
        assertEquals(defaults.routeKey, desktop.routeKey)
    }

    @Test fun desktopBarFollowsLanguageAndLinePreferences() {
        val lines = listOf(LyricLine(1000, "First", "第一句"), LyricLine(2000, "Next", "下一句"))
        val bar = LyricStyle(overlayMode = OverlayMode.DESKTOP_BAR)
        fun at(index: Int, style: LyricStyle) = desktopBarLines(lines, index, style, "歌名", "歌手")
        assertEquals("歌名" to "歌手", at(-1, bar))
        assertEquals("First" to "第一句", at(0, bar))
        assertEquals("First" to "Next", at(0, bar.copy(display = Display.ORIGINAL)))
        assertEquals("第一句" to "下一句", at(0, bar.copy(display = Display.TRANSLATION)))
        assertEquals("First" to "", at(0, bar.copy(desktopBarDualLine = false)))
        assertEquals("Next" to "", at(1, bar.copy(display = Display.ORIGINAL)))
        val noTranslation = listOf(LyricLine(1000, "First"), lines.last())
        assertEquals("First" to "Next", desktopBarLines(noTranslation, 0, bar, "歌名", "歌手"))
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
}

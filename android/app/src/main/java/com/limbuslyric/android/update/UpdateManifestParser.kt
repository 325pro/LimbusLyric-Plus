package com.limbuslyric.android.update

import org.json.JSONObject
import java.net.URI
import java.util.Locale

const val RELEASE_PAGE_URL = "https://aiwuxian.cc/app/"
const val VERSION_JSON_URL = "https://aiwuxian.cc/app/version.json"
const val LEGACY_CERT_SHA256 = "02FAD9664C88DD8CEF9D2372D53DAFF95F6A1A170186613454975350154A3FF9"
const val RELEASE_CERT_SHA256 = "D8FE3F072E63FBD1F0FEA7583FC25E75A5BDE793C392D4B52CE09C09503E885C"

data class UpdatePackage(
    val channel: String,
    val certSha256: String,
    val url: String,
    val sha256: String,
    val sizeBytes: Long,
    val signatureMatched: Boolean = false
)

data class ReleaseEntry(
    val version: String,
    val date: String,
    val title: String,
    val notes: List<String>
)

data class UpdateManifest(
    val latestVersion: String,
    val latestVersionCode: Int,
    val releasedAt: String,
    val releasePage: String,
    val packages: Map<String, UpdatePackage>,
    val changelog: List<ReleaseEntry>
) {
    fun isNewerThan(currentVersionCode: Long) = latestVersionCode.toLong() > currentVersionCode
}

object UpdateManifestParser {
    private fun JSONObject.text(key: String) = (opt(key) as? String)?.trim().orEmpty()
    private fun fingerprint(value: String) = value.trim().replace(":", "").uppercase(Locale.ROOT)

    fun isAllowedUrl(url: String): Boolean = runCatching {
        val uri = URI(url)
        uri.scheme.equals("https", true) && uri.host.equals("aiwuxian.cc", true) &&
            uri.rawUserInfo == null && uri.rawFragment == null &&
            (uri.port == -1 || uri.port == 443) && uri.rawPath.startsWith("/")
    }.getOrDefault(false)

    fun parseManifest(rawJson: String): UpdateManifest {
        val root = JSONObject(rawJson)
        val packages = buildMap {
            val source = root.optJSONObject("packages")
            for (channel in listOf("release", "legacy")) {
                val item = source?.optJSONObject(channel) ?: continue
                val url = item.text("url")
                if (!isAllowedUrl(url)) continue
                val hash = item.text("sha256").uppercase(Locale.ROOT)
                // Never treat an invalid, supplied checksum as an omitted checksum.
                if (!item.isNull("sha256") && item.opt("sha256") !is String) continue
                put(channel, UpdatePackage(channel, fingerprint(item.text("certSha256")), url,
                    hash, item.optLong("sizeBytes", 0L).coerceAtLeast(0L)))
            }
        }
        val log = buildList {
            val entries = root.optJSONArray("changelog") ?: return@buildList
            for (i in 0 until entries.length()) {
                val entry = entries.optJSONObject(i) ?: continue
                val version = entry.text("version").removePrefix("v")
                if (version.isBlank()) continue
                val notes = buildList {
                    val list = entry.optJSONArray("notes")
                    if (list != null) for (j in 0 until list.length()) {
                        val note = (list.opt(j) as? String)?.trim().orEmpty()
                        if (note.isNotBlank()) add(note)
                    }
                }
                add(ReleaseEntry(version, entry.text("date"), entry.text("title"), notes))
            }
        }
        return UpdateManifest(
            root.text("latestVersion").removePrefix("v"),
            root.opt("latestVersionCode")?.toString()?.toIntOrNull()?.coerceAtLeast(0) ?: 0,
            root.text("releasedAt"),
            root.text("releasePage").takeIf(::isAllowedUrl) ?: RELEASE_PAGE_URL,
            packages, log
        )
    }

    fun pickPackage(manifest: UpdateManifest, installedCertSha256: String): UpdatePackage? {
        val installed = fingerprint(installedCertSha256)
        val channel = when (installed) {
            RELEASE_CERT_SHA256 -> "release"
            LEGACY_CERT_SHA256 -> "legacy"
            else -> null
        }
        if (channel != null) {
            val pkg = manifest.packages[channel]
            if (pkg != null && pkg.certSha256 == installed) return pkg.copy(signatureMatched = true)
        }
        // Display the official option, but never attempt an incompatible in-place install.
        return manifest.packages["release"]?.copy(signatureMatched = false)
    }
}

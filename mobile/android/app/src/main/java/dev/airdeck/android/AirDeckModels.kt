package dev.airdeck.android

import java.net.URI
import java.net.URLDecoder

data class AirDeckConfig(
    val baseUrl: String,
    val token: String,
) {
    val normalizedBaseUrl: String
        get() = baseUrl.trim().trimEnd('/')

    fun webSocketUrl(): String {
        val base = normalizedBaseUrl
        val wsBase = when {
            base.startsWith("https://") -> "wss://" + base.removePrefix("https://")
            base.startsWith("http://") -> "ws://" + base.removePrefix("http://")
            else -> "wss://$base"
        }
        return "$wsBase/ws?token=${token.trim()}"
    }

    companion object {
        fun parsePairUrl(raw: String): AirDeckConfig? {
            val trimmed = raw.trim()
            val uri = runCatching { URI(trimmed) }.getOrNull() ?: return null
            val scheme = uri.scheme?.lowercase() ?: return null
            if (scheme != "http" && scheme != "https") return null
            val host = uri.host ?: return null
            if (host.isEmpty()) return null
            val query = uri.rawQuery ?: return null
            val token = query.split("&")
                .mapNotNull { kv ->
                    val parts = kv.split("=", limit = 2)
                    if (parts.size == 2 && parts[0] == "token") URLDecoder.decode(parts[1], "UTF-8") else null
                }
                .firstOrNull()
                ?.takeIf { it.isNotBlank() } ?: return null
            val portPart = if (uri.port > 0) ":${uri.port}" else ""
            return AirDeckConfig(baseUrl = "$scheme://$host$portPart", token = token)
        }
    }
}

enum class InputMode(val wire: String, val title: String) {
    BACKGROUND("background", "Background"),
    DRY_RUN("dry-run", "Dry-run"),
    DRIVE("drive", "Drive"),
    GUIDE("guide", "Guide");

    companion object {
        fun fromWire(value: String?): InputMode =
            entries.firstOrNull { it.wire == value } ?: BACKGROUND
    }
}

enum class AntigravityModel(val spec: String, val label: String) {
    FOLLOW_MAC("", "跟随 Mac"),
    HYDROGEN("antigravity:gemini-4-hydrogen-medium", "Hydrogen"),
    HELIUM("antigravity:gemini-helium-medium", "Helium"),
    NEON("antigravity:gemini-4-neon-medium", "Neon"),
    CARBON("antigravity:gemini-4-carbon-medium", "Carbon"),
    AGY_DEFAULT("antigravity:default", "AGY 默认"),
}

data class AirDeckTask(
    val id: Int,
    val title: String,
    val state: String,
    val note: String,
)

fun escapeFreefallType(text: String): String =
    text.replace("\\", "\\\\").replace("\"", "\\\"")

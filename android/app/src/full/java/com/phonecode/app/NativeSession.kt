package com.phonecode.app

import android.content.Context
import android.webkit.CookieManager
import java.net.HttpURLConnection

/**
 * Guarda os cookies de sessão do computador (os mesmos que o modo web usa), para a tela nativa
 * falar com o servidor sem passar pelo WebView.
 */
object NativeSession {
    private const val FILE = "phonecode_native"
    private const val KEY = "cookies"
    private val NAMES = setOf("ycp_session_secure", "ycp_device_secure")

    private fun prefs(context: Context) = context.getSharedPreferences(FILE, Context.MODE_PRIVATE)

    /** Cabeçalho "Cookie" a enviar; se o app nativo ainda não tem cookies, aproveita os do modo web. */
    fun cookieHeader(context: Context, origin: String): String {
        val own = prefs(context).getString(KEY, "") ?: ""
        if (own.isNotEmpty()) return own
        val fromWeb = try {
            CookieManager.getInstance().getCookie(origin) ?: ""
        } catch (e: RuntimeException) {
            ""
        }
        val kept = fromWeb.split(";").map { it.trim() }
            .filter { part -> NAMES.contains(part.substringBefore("=")) }
            .joinToString("; ")
        if (kept.isNotEmpty()) prefs(context).edit().putString(KEY, kept).apply()
        return kept
    }

    /** Guarda os cookies que o servidor mandou (Set-Cookie) na resposta. */
    fun storeFrom(context: Context, connection: HttpURLConnection) {
        val headers = connection.headerFields ?: return
        val setCookies = headers.entries
            .filter { it.key != null && it.key.equals("Set-Cookie", ignoreCase = true) }
            .flatMap { it.value ?: emptyList() }
        if (setCookies.isEmpty()) return
        val current = LinkedHashMap<String, String>()
        (prefs(context).getString(KEY, "") ?: "").split(";").map { it.trim() }.filter { it.contains("=") }
            .forEach { current[it.substringBefore("=")] = it.substringAfter("=") }
        for (line in setCookies) {
            val pair = line.substringBefore(";").trim()
            val name = pair.substringBefore("=")
            val value = pair.substringAfter("=", "")
            if (!NAMES.contains(name)) continue
            if (value.isEmpty()) current.remove(name) else current[name] = value
        }
        prefs(context).edit().putString(KEY, current.entries.joinToString("; ") { "${it.key}=${it.value}" }).apply()
    }

    fun clear(context: Context) {
        prefs(context).edit().clear().apply()
    }

    /** Passa os cookies do app nativo para o modo web (ao voltar para ele). */
    fun copyToWebView(context: Context, origin: String) {
        val own = prefs(context).getString(KEY, "") ?: ""
        if (own.isEmpty()) return
        try {
            val manager = CookieManager.getInstance()
            own.split(";").map { it.trim() }.filter { it.contains("=") }.forEach {
                manager.setCookie(origin, "$it; Path=/; Secure; HttpOnly")
            }
            manager.flush()
        } catch (e: RuntimeException) {
            // Sem problema: o modo web pede um QR novo.
        }
    }
}

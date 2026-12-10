package com.phonecode.app

import android.content.Context
import org.json.JSONException
import org.json.JSONObject
import java.io.BufferedReader
import java.io.IOException
import java.io.InputStream
import java.io.InputStreamReader
import java.net.URL
import java.net.URLEncoder
import java.security.GeneralSecurityException
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import javax.net.ssl.HostnameVerifier
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLSocketFactory
import javax.net.ssl.TrustManager
import javax.net.ssl.X509TrustManager

/** O servidor respondeu com erro (por exemplo 401 = sessão expirada). */
class ApiException(val status: Int, message: String) : Exception(message)

/** Não deu para falar com o computador (Wi-Fi, PC desligado, certificado diferente). */
class ConnectionLostException(message: String, cause: Throwable? = null) : Exception(message, cause)

/** O Codex avisou, dentro do stream, que a tarefa falhou. */
class TaskFailedException(message: String) : Exception(message)

/**
 * Conversa com o PhoneCóde do computador, confiando só na CA fixada pelo QR
 * (a mesma regra do modo web).
 */
class PcClient(private val context: Context, private val saved: Prefs.Saved) {
    private val ca: X509Certificate = PinnedCerts.parse(saved.caDer)

    private val sslFactory: SSLSocketFactory by lazy {
        val manager = object : X509TrustManager {
            override fun checkClientTrusted(chain: Array<X509Certificate>?, authType: String?) {
                throw CertificateException(tr("Não aceitamos certificados de cliente."))
            }

            override fun checkServerTrusted(chain: Array<X509Certificate>?, authType: String?) {
                if (chain == null || chain.isEmpty()) {
                    throw CertificateException(tr("O computador não enviou certificado."))
                }
                PinnedCerts.checkLeaf(chain[0], ca, saved.host)
            }

            override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
        }
        val ssl = SSLContext.getInstance("TLS")
        ssl.init(null, arrayOf<TrustManager>(manager), null)
        ssl.socketFactory
    }

    val host: String get() = saved.host
    val port: Int get() = saved.port
    val origin: String get() = saved.origin()

    private fun open(method: String, path: String, readTimeoutMs: Int, accept: String, connectTimeoutMs: Int = 8000): HttpsURLConnection {
        val connection = URL("https://${saved.host}:${saved.port}$path").openConnection() as HttpsURLConnection
        connection.sslSocketFactory = sslFactory
        connection.hostnameVerifier = HostnameVerifier { name, _ -> name == saved.host }
        connection.connectTimeout = connectTimeoutMs
        connection.readTimeout = readTimeoutMs
        connection.instanceFollowRedirects = false
        connection.requestMethod = method
        connection.setRequestProperty("Accept", accept)
        val cookie = NativeSession.cookieHeader(context, saved.origin())
        if (cookie.isNotEmpty()) connection.setRequestProperty("Cookie", cookie)
        return connection
    }

    private fun lost(e: IOException): ConnectionLostException {
        val text = if (e is javax.net.ssl.SSLException) {
            tr("O certificado do computador não confere. Escaneie o QR da tela do computador de novo.")
        } else {
            tr("Não consegui falar com o computador. Confira se o PhoneCóde está aberto e se o celular está no mesmo Wi-Fi.")
        }
        return ConnectionLostException(text, e)
    }

    private fun readText(stream: InputStream?): String {
        if (stream == null) return ""
        stream.use { input ->
            val out = java.io.ByteArrayOutputStream()
            val buffer = ByteArray(4096)
            while (true) {
                val read = input.read(buffer)
                if (read < 0) break
                if (out.size() + read > 2 * 1024 * 1024) throw IOException(tr("Resposta grande demais."))
                out.write(buffer, 0, read)
            }
            return out.toString("UTF-8")
        }
    }

    private fun parse(text: String): JSONObject = try {
        if (text.isBlank()) JSONObject() else JSONObject(text)
    } catch (e: JSONException) {
        JSONObject()
    }

    private fun request(
        method: String, path: String, body: JSONObject? = null, readTimeoutMs: Int = 20000, connectTimeoutMs: Int = 8000,
    ): JSONObject {
        val connection = open(method, path, readTimeoutMs, "application/json", connectTimeoutMs)
        try {
            if (body != null) {
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
                connection.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
            }
            val status = connection.responseCode
            val text = readText(if (status >= 400) connection.errorStream else connection.inputStream)
            NativeSession.storeFrom(context, connection)
            val json = parse(text)
            if (status >= 400) {
                throw ApiException(status, I18n.server(json.str("error", trf("Erro {0} do computador.", status))))
            }
            return json
        } catch (e: IOException) {
            throw lost(e)
        } catch (e: GeneralSecurityException) {
            throw ConnectionLostException(tr("Não foi possível iniciar a conexão segura."), e)
        } finally {
            connection.disconnect()
        }
    }

    fun pair(code: String, deviceName: String) {
        request("POST", "/api/pair", JSONObject().put("code", code).put("deviceName", deviceName))
    }

    fun status(): JSONObject = request("GET", "/api/status")

    fun conversation(): JSONObject = request("GET", "/api/conversation", readTimeoutMs = 30000)

    fun approvals(): JSONObject = request("GET", "/api/approvals", readTimeoutMs = 10000)

    fun decide(id: String, allow: Boolean) {
        request(
            "POST", "/api/approvals/" + URLEncoder.encode(id, "UTF-8"),
            JSONObject().put("decision", if (allow) "allow" else "deny")
        )
    }

    fun directories(path: String?): JSONObject {
        val suffix = "?path=" + URLEncoder.encode(if (path.isNullOrEmpty()) "~" else path, "UTF-8")
        return request("GET", "/api/admin/directories$suffix")
    }

    fun setWorkspace(path: String) {
        request("POST", "/api/admin/workspace", JSONObject().put("workspace", path).put("apply", true), 40000)
    }

    fun resetWorkspace() {
        request("POST", "/api/admin/workspace", JSONObject().put("reset", true).put("apply", true), 40000)
    }

    fun endConversation() {
        request("POST", "/api/conversation/end", JSONObject(), 40000)
    }

    fun updateStatus(): JSONObject = request("GET", "/api/admin/update", readTimeoutMs = 10000)

    fun updateAction(action: String): JSONObject =
        request("POST", "/api/admin/update", JSONObject().put("action", action), 40000)

    fun selectAgent(id: String) {
        request("POST", "/api/agents/select", JSONObject().put("agent", id))
    }

    fun remoteStatus(): JSONObject = request("GET", "/api/remote/status", readTimeoutMs = 8000)

    fun remoteEnable(enabled: Boolean): JSONObject =
        request("POST", "/api/remote/enable", JSONObject().put("enabled", enabled))

    // Prazo curto: se a conexão "dormiu" junto com o celular, falha logo e a próxima já funciona.
    fun remoteEvents(events: org.json.JSONArray) {
        request("POST", "/api/remote/events", JSONObject().put("events", events), readTimeoutMs = 3000, connectTimeoutMs = 3000)
    }

    fun revokeSelf() {
        request("POST", "/api/devices/revoke-self", JSONObject())
    }

    /**
     * Envia uma instrução e entrega cada evento do stream (status, delta, metrics, heartbeat).
     * Só retorna quando o servidor confirma "done"; senão lança uma exceção.
     */
    fun streamChat(message: String, onEvent: (JSONObject) -> Unit) {
        val connection = open("POST", "/api/chat/stream", 45000, "application/x-ndjson")
        try {
            connection.doOutput = true
            connection.setRequestProperty("Content-Type", "application/json; charset=utf-8")
            connection.outputStream.use {
                it.write(JSONObject().put("message", message).toString().toByteArray(Charsets.UTF_8))
            }
            val status = connection.responseCode
            if (status >= 400) {
                val json = parse(readText(connection.errorStream))
                throw ApiException(status, I18n.server(json.str("error", tr("Não foi possível iniciar a tarefa."))))
            }
            var completed = false
            BufferedReader(InputStreamReader(connection.inputStream, Charsets.UTF_8)).use { reader ->
                while (true) {
                    val line = reader.readLine() ?: break
                    if (line.isBlank()) continue
                    val event = try {
                        JSONObject(line)
                    } catch (e: JSONException) {
                        continue
                    }
                    val type = event.str("type")
                    if (type == "error") throw TaskFailedException(I18n.server(event.str("message", tr("Falha durante a execução."))))
                    if (type == "done") completed = true
                    onEvent(event)
                }
            }
            if (!completed) {
                throw ConnectionLostException(tr("A transmissão foi interrompida antes da confirmação de conclusão."))
            }
        } catch (e: IOException) {
            throw lost(e)
        } finally {
            connection.disconnect()
        }
    }
}

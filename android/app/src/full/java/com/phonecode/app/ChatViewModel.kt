package com.phonecode.app

import android.app.Application
import android.os.Build
import android.os.SystemClock
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject

/** Como optString, mas trata o null do JSON como vazio (o org.json devolveria o texto "null"). */
internal fun JSONObject.str(key: String, fallback: String = ""): String =
    if (isNull(key)) fallback else optString(key, fallback)

enum class Phase { Loading, Ready, Offline, NeedsPairing }

data class ChatMessage(
    val id: String,
    val role: String,
    val text: String,
    val partial: Boolean = false,
    val streaming: Boolean = false,
    /** Mensagens criadas agora entram com animação; as do histórico aparecem direto. */
    val fresh: Boolean = false,
)

data class ApprovalItem(
    val id: String,
    val kind: String,
    val title: String,
    val reason: String,
    val command: String,
    val cwd: String,
    val target: String,
    val canAllow: Boolean,
)

data class Failure(val message: String, val detail: String)

data class FolderEntry(val name: String, val path: String)

data class FolderState(
    val loading: Boolean = false,
    val current: String = "",
    val parent: String? = null,
    val entries: List<FolderEntry> = emptyList(),
    val canChoose: Boolean = false,
    val error: String? = null,
)

data class AgentOption(val id: String, val name: String, val available: Boolean, val message: String?, val active: Boolean)

data class RemoteUi(
    val loaded: Boolean = false,
    val enabled: Boolean = false,
    val available: Boolean = true,
    val message: String? = null,
    val error: String? = null,
)

data class UpdateUi(val busy: Boolean = false, val text: String = "", val canApply: Boolean = false)

data class ChatUiState(
    val phase: Phase = Phase.Loading,
    val notice: String? = null,
    val messages: List<ChatMessage> = emptyList(),
    val sending: Boolean = false,
    val status: String = "",
    val workspace: String = "",
    val codexAvailable: Boolean = true,
    val codexMessage: String? = null,
    val approvals: List<ApprovalItem> = emptyList(),
    val failure: Failure? = null,
    val failedDraft: String? = null,
    val metrics: List<Pair<String, String>> = emptyList(),
    val folder: FolderState = FolderState(),
    val busyMessage: String? = null,
    val settingsError: String? = null,
    val update: UpdateUi = UpdateUi(),
    val agentName: String = "Codex",
    val agents: List<AgentOption> = emptyList(),
    val remote: RemoteUi = RemoteUi(),
)

class ChatViewModel(app: Application) : AndroidViewModel(app) {
    private val _state = MutableStateFlow(ChatUiState())
    val state: StateFlow<ChatUiState> = _state.asStateFlow()

    private var client: PcClient? = null
    private var started = false
    private var counter = 0L

    val host: String get() = client?.host ?: ""
    val port: Int get() = client?.port ?: 0
    val origin: String get() = client?.origin ?: ""

    private fun nextId(): String = "local-${++counter}"

    /** Chamado quando a tela abre; [pairCode] só vem logo depois de escanear um QR. */
    fun start(pairCode: String?) {
        if (started) return
        started = true
        viewModelScope.launch {
            val saved = Prefs.load(getApplication())
            if (saved == null) {
                _state.update { it.copy(phase = Phase.NeedsPairing) }
                return@launch
            }
            val pc = try {
                PcClient(getApplication(), saved)
            } catch (e: Exception) {
                Prefs.clear(getApplication())
                _state.update { it.copy(phase = Phase.NeedsPairing, notice = tr("O pareamento guardado está inválido. Escaneie o QR de novo.")) }
                return@launch
            }
            if (pairCode != null) {
                val pairError = io {
                    try {
                        pc.pair(pairCode, Build.MODEL ?: tr("Meu celular"))
                        null
                    } catch (e: ApiException) {
                        e.message
                    } catch (e: ConnectionLostException) {
                        e.message
                    }
                }
                if (pairError != null) {
                    _state.update { it.copy(phase = Phase.NeedsPairing, notice = pairError) }
                    return@launch
                }
            }
            client = pc
            refresh()
        }
    }

    /** Recomeça do zero (depois de escanear um QR novo). */
    fun restart(pairCode: String?) {
        started = false
        client = null
        _state.value = ChatUiState()
        start(pairCode)
    }

    private suspend fun <T> io(block: () -> T): T = withContext(Dispatchers.IO) { block() }

    /** Recarrega estado do computador, conversa e pedidos de aprovação. */
    fun refresh() {
        val pc = client ?: return
        viewModelScope.launch {
            if (_state.value.sending) return@launch
            try {
                val status = io { pc.status() }
                val agent = status.optJSONObject("agent")
                val agentStatus = agent?.optJSONObject("status")
                val available = agentStatus?.optBoolean("available", true) ?: true
                val message = agentStatus?.str("message")?.ifEmpty { null }?.let { I18n.server(it) }
                val agentName = agent?.str("name")?.ifEmpty { null } ?: "Codex"
                val agentList = mutableListOf<AgentOption>()
                val rawAgents = status.optJSONArray("agents")
                if (rawAgents != null) {
                    for (i in 0 until rawAgents.length()) {
                        val a = rawAgents.optJSONObject(i) ?: continue
                        val st = a.optJSONObject("status")
                        agentList.add(
                            AgentOption(
                                id = a.str("id"),
                                name = a.str("name"),
                                available = st?.optBoolean("available", true) ?: true,
                                message = st?.str("message")?.ifEmpty { null }?.let { I18n.server(it) },
                                active = a.optBoolean("active", false),
                            )
                        )
                    }
                }
                val history = io { pc.conversation() }
                val messages = parseMessages(history.optJSONArray("messages"))
                val approvals = io { parseApprovals(pc.approvals().optJSONArray("approvals")) }
                _state.update {
                    it.copy(
                        phase = Phase.Ready,
                        notice = null,
                        workspace = status.str("workspace"),
                        codexAvailable = available,
                        codexMessage = message,
                        messages = messages,
                        approvals = approvals,
                        agentName = agentName,
                        agents = agentList,
                    )
                }
            } catch (e: ApiException) {
                handleApi(e)
            } catch (e: ConnectionLostException) {
                _state.update {
                    if (it.phase == Phase.Ready) it.copy(notice = e.message) else it.copy(phase = Phase.Offline, notice = e.message)
                }
            }
        }
    }

    private fun handleApi(e: ApiException) {
        if (e.status == 401) {
            _state.update { it.copy(phase = Phase.NeedsPairing, notice = tr("Sua sessão expirou. Escaneie o QR do computador de novo.")) }
        } else {
            _state.update { it.copy(notice = e.message) }
        }
    }

    /** Fica verificando pedidos de autorização enquanto a tela está aberta. */
    suspend fun pollLoop() {
        while (true) {
            val pc = client
            if (pc != null && _state.value.phase == Phase.Ready) {
                try {
                    val list = withContext(Dispatchers.IO) { parseApprovals(pc.approvals().optJSONArray("approvals")) }
                    _state.update { if (it.approvals == list) it else it.copy(approvals = list) }
                } catch (e: ApiException) {
                    handleApi(e)
                } catch (e: ConnectionLostException) {
                    // A próxima volta tenta de novo.
                }
            }
            delay(if (_state.value.sending) 1500 else 6000)
        }
    }

    fun decide(id: String, allow: Boolean) {
        val pc = client ?: return
        _state.update { s -> s.copy(approvals = s.approvals.filterNot { it.id == id }) }
        viewModelScope.launch {
            try {
                io { pc.decide(id, allow) }
            } catch (e: ApiException) {
                if (e.status != 404) handleApi(e)
            } catch (e: ConnectionLostException) {
                _state.update { it.copy(notice = e.message) }
            }
        }
    }

    fun send(text: String) {
        val pc = client ?: return
        val clean = text.trim()
        val current = _state.value
        if (clean.isEmpty() || current.sending || current.phase != Phase.Ready || !current.codexAvailable) return
        val assistantId = nextId()
        Speaker.stop()
        _state.update {
            it.copy(
                sending = true,
                failure = null,
                metrics = emptyList(),
                status = trf("{0} está preparando a tarefa…", current.agentName),
                messages = it.messages +
                    ChatMessage(nextId(), "user", clean, fresh = true) +
                    ChatMessage(assistantId, "assistant", "", streaming = true, fresh = true),
            )
        }
        viewModelScope.launch {
            var received = false
            try {
                io {
                    pc.streamChat(clean) { event ->
                        when (event.str("type")) {
                            "status" -> _state.update { it.copy(status = I18n.server(event.str("message", tr("Trabalhando…")))) }
                            "delta" -> {
                                val piece = event.str("text")
                                if (piece.isNotEmpty()) {
                                    received = true
                                    _state.update { s ->
                                        s.copy(
                                            status = tr("Resposta em andamento…"),
                                            messages = s.messages.map { m ->
                                                if (m.id == assistantId) m.copy(text = m.text + piece) else m
                                            },
                                        )
                                    }
                                }
                            }
                            "metrics" -> _state.update {
                                it.copy(metrics = flatten(event.optJSONObject("metrics")), status = tr("Tarefa concluída."))
                            }
                        }
                    }
                }
                _state.update { s ->
                    s.copy(
                        sending = false,
                        status = if (s.status == tr("Resposta em andamento…") || s.status.isEmpty()) tr("Concluído.") else s.status,
                        messages = s.messages.map { m ->
                            if (m.id == assistantId) {
                                m.copy(
                                    streaming = false,
                                    text = if (m.text.isEmpty()) trf("{0} concluiu a tarefa sem enviar texto.", s.agentName) else m.text,
                                )
                            } else m
                        },
                    )
                }
                // Assist: lê a resposta em voz alta, se a opção estiver ligada.
                if (Speaker.enabled) {
                    _state.value.messages.firstOrNull { it.id == assistantId }?.let { Speaker.speak(it.text) }
                }
            } catch (e: Exception) {
                val interrupted = e is ConnectionLostException
                val detail = (e.message ?: "Erro sem detalhes.").replace(Regex("[\\r\\n]+"), " ").take(1200)
                val friendly = if (interrupted) {
                    trf("A conexão foi interrompida. O {0} pode ter continuado no computador. Confira o computador e os arquivos antes de tentar de novo.", current.agentName)
                } else {
                    trf("O {0} não confirmou a conclusão desta instrução. Veja o detalhe abaixo antes de tentar de novo.", current.agentName)
                }
                _state.update { s ->
                    s.copy(
                        sending = false,
                        status = tr("Falha na tarefa; a instrução foi preservada e não será reenviada."),
                        failure = Failure(friendly, detail),
                        failedDraft = clean,
                        messages = s.messages.mapNotNull { m ->
                            when {
                                m.id != assistantId -> m
                                received -> m.copy(streaming = false, partial = true)
                                else -> null
                            }
                        },
                    )
                }
                if (e is ApiException) handleApi(e)
            }
        }
    }

    fun consumeFailedDraft() {
        _state.update { it.copy(failedDraft = null) }
    }

    fun dismissNotice() {
        _state.update { it.copy(notice = null) }
    }

    // ---- Pasta de trabalho ----

    fun browse(path: String?) {
        val pc = client ?: return
        _state.update { it.copy(folder = it.folder.copy(loading = true, error = null)) }
        viewModelScope.launch {
            try {
                val json = io { pc.directories(path) }
                val entries = mutableListOf<FolderEntry>()
                val array = json.optJSONArray("directories") ?: json.optJSONArray("entries") ?: JSONArray()
                for (i in 0 until array.length()) {
                    val item = array.opt(i)
                    if (item is JSONObject) {
                        val p = item.str("path")
                        val n = item.str("name", p.substringAfterLast('/'))
                        if (p.isNotEmpty()) entries.add(FolderEntry(n, p))
                    }
                }
                _state.update {
                    it.copy(
                        folder = FolderState(
                            current = json.str("current"),
                            parent = json.str("parent").ifEmpty { null },
                            entries = entries,
                            canChoose = json.optBoolean("canChoose", false),
                        )
                    )
                }
            } catch (e: ApiException) {
                if (e.status == 400 && path != "~") {
                    // Pasta que não dá para abrir (por exemplo a pasta interna padrão): começa da pasta pessoal.
                    browse("~")
                    return@launch
                }
                _state.update { it.copy(folder = it.folder.copy(loading = false, error = e.message)) }
                if (e.status == 401) handleApi(e)
            } catch (e: ConnectionLostException) {
                _state.update { it.copy(folder = it.folder.copy(loading = false, error = e.message)) }
            }
        }
    }

    fun chooseWorkspace(path: String?) {
        val pc = client ?: return
        _state.update { it.copy(busyMessage = tr("Trocando a pasta de trabalho…"), settingsError = null) }
        viewModelScope.launch {
            try {
                io { if (path == null) pc.resetWorkspace() else pc.setWorkspace(path) }
                _state.update { it.copy(busyMessage = null) }
                refresh()
            } catch (e: ApiException) {
                _state.update { it.copy(busyMessage = null, settingsError = e.message) }
                if (e.status == 401) handleApi(e)
            } catch (e: ConnectionLostException) {
                _state.update { it.copy(busyMessage = null, settingsError = e.message) }
            }
        }
    }

    fun endConversation(onDone: () -> Unit) {
        val pc = client ?: return
        _state.update { it.copy(busyMessage = tr("Apagando a conversa…"), settingsError = null) }
        viewModelScope.launch {
            try {
                io { pc.endConversation() }
                // O servidor revoga todas as sessões ao apagar a conversa: é preciso parear de novo.
                io { NativeSession.clear(getApplication()) }
                _state.update { it.copy(busyMessage = null, messages = emptyList(), phase = Phase.NeedsPairing, notice = tr("Conversa apagada. Escaneie o QR do computador para continuar.")) }
                onDone()
            } catch (e: ApiException) {
                _state.update { it.copy(busyMessage = null, settingsError = e.message) }
            } catch (e: ConnectionLostException) {
                _state.update { it.copy(busyMessage = null, settingsError = e.message) }
            }
        }
    }

    fun disconnect(onDone: () -> Unit) {
        val pc = client
        viewModelScope.launch {
            if (pc != null) {
                try {
                    io { pc.revokeSelf() }
                } catch (e: Exception) {
                    // Mesmo sem falar com o computador, este celular esquece o pareamento.
                }
            }
            NativeSession.clear(getApplication())
            Prefs.clear(getApplication())
            onDone()
        }
    }

    // ---- Agente (Codex ou Claude) ----

    fun selectAgent(id: String) {
        val pc = client ?: return
        _state.update { it.copy(busyMessage = tr("Trocando de agente…"), settingsError = null) }
        viewModelScope.launch {
            try {
                io { pc.selectAgent(id) }
                _state.update { it.copy(busyMessage = null) }
                refresh()
            } catch (e: ApiException) {
                _state.update { it.copy(busyMessage = null, settingsError = e.message) }
            } catch (e: ConnectionLostException) {
                _state.update { it.copy(busyMessage = null, settingsError = e.message) }
            }
        }
    }

    // ---- Mouse e teclado do computador (touchpad) ----

    private val remoteLock = Any()
    private val remoteQueue = mutableListOf<JSONObject>()
    private var moveX = 0f
    private var moveY = 0f
    private var scrollY = 0f

    /** Hora do último comando enviado ao PC (usado para escurecer a tela quando o touchpad fica parado). */
    @Volatile var lastRemoteActivity = 0L
        private set

    private fun applyRemote(json: JSONObject) {
        _state.update {
            it.copy(
                remote = RemoteUi(
                    loaded = true,
                    enabled = json.optBoolean("enabled", false),
                    available = json.optBoolean("available", true),
                    message = json.str("message").ifEmpty { null }?.let { I18n.server(it) },
                )
            )
        }
    }

    fun loadRemote() {
        val pc = client ?: return
        viewModelScope.launch {
            try {
                applyRemote(io { pc.remoteStatus() })
            } catch (e: Exception) {
                _state.update { it.copy(remote = it.remote.copy(loaded = true, error = e.message)) }
            }
        }
    }

    fun setRemoteEnabled(enabled: Boolean) {
        val pc = client ?: return
        viewModelScope.launch {
            try {
                applyRemote(io { pc.remoteEnable(enabled) })
            } catch (e: Exception) {
                _state.update { it.copy(remote = it.remote.copy(error = e.message)) }
            }
        }
    }

    fun remoteMove(dx: Float, dy: Float) {
        synchronized(remoteLock) {
            moveX += dx
            moveY += dy
        }
        kickRemote()
    }

    fun remoteScroll(dy: Float) {
        synchronized(remoteLock) { scrollY += dy }
        kickRemote()
    }

    fun remoteEvent(event: JSONObject) {
        synchronized(remoteLock) { remoteQueue.add(event) }
        kickRemote()
    }

    fun remoteClick(button: String) = remoteEvent(JSONObject().put("t", "click").put("b", button))

    fun remoteKey(key: String) = remoteEvent(JSONObject().put("t", "key").put("k", key))

    fun remoteText(text: String) {
        if (text.isNotEmpty()) remoteEvent(JSONObject().put("t", "text").put("s", text.take(500)))
    }

    /** Junta os movimentos e manda em lotes (umas 40 vezes por segundo), um lote por vez, na ordem. */
    private fun drainRemote(): JSONArray {
        val batch = JSONArray()
        synchronized(remoteLock) {
            val dx = moveX.toInt()
            val dy = moveY.toInt()
            if (dx != 0 || dy != 0) {
                batch.put(JSONObject().put("t", "move").put("dx", dx).put("dy", dy))
                moveX -= dx
                moveY -= dy
            }
            val steps = (scrollY / 40f).toInt()
            if (steps != 0) {
                batch.put(JSONObject().put("t", "scroll").put("dy", steps))
                scrollY -= steps * 40f
            }
            remoteQueue.forEach { batch.put(it) }
            remoteQueue.clear()
        }
        return batch
    }

    private fun kickRemote() {
        // O envio é feito por remoteLoop(), que roda enquanto a tela do touchpad está aberta.
    }

    /** Manda os eventos acumulados, um lote por vez e na ordem, enquanto a tela do touchpad estiver aberta. */
    suspend fun remoteLoop() {
        // Recomeça limpo (ao abrir o touchpad ou ao acender a tela): descarta movimentos antigos.
        synchronized(remoteLock) {
            remoteQueue.clear()
            moveX = 0f
            moveY = 0f
            scrollY = 0f
        }
        withContext(Dispatchers.IO) {
            while (true) {
                val pc = client
                val batch = drainRemote()
                if (pc == null || batch.length() == 0) {
                    delay(16)
                    continue
                }
                try {
                    pc.remoteEvents(batch)
                    lastRemoteActivity = SystemClock.uptimeMillis()
                    // No máximo ~30 envios por segundo: os movimentos do intervalo vão juntos no próximo.
                    delay(33)
                    if (_state.value.remote.error != null) {
                        _state.update { it.copy(remote = it.remote.copy(error = null)) }
                    }
                } catch (e: kotlinx.coroutines.CancellationException) {
                    throw e
                } catch (e: Exception) {
                    synchronized(remoteLock) {
                        remoteQueue.clear()
                        moveX = 0f
                        moveY = 0f
                        scrollY = 0f
                    }
                    _state.update { it.copy(remote = it.remote.copy(error = e.message)) }
                    delay(500)
                }
            }
        }
    }

    // ---- Atualizar o PhoneCóde do computador ----

    private fun describeUpdate(json: JSONObject): UpdateUi {
        if (json.str("phase") == "error") return UpdateUi(text = I18n.server(json.str("message")))
        if (json.optBoolean("updateAvailable", false)) {
            val build = json.optJSONObject("latest")?.optInt("build", 0) ?: 0
            return UpdateUi(text = tr("Há uma versão nova para instalar") + (if (build > 0) trf(" (compilação {0}).", build) else "."), canApply = true)
        }
        return UpdateUi(text = if (json.isNull("updateAvailable")) "" else tr("O computador já está na versão mais nova."))
    }

    fun checkUpdate() {
        val pc = client ?: return
        _state.update { it.copy(update = UpdateUi(busy = true, text = tr("Procurando atualização…"))) }
        viewModelScope.launch {
            val ui = try {
                describeUpdate(io { pc.updateAction("check") })
            } catch (e: Exception) {
                UpdateUi(text = e.message ?: tr("Não consegui procurar atualização."))
            }
            _state.update { it.copy(update = ui) }
        }
    }

    fun applyUpdate() {
        val pc = client ?: return
        _state.update { it.copy(update = UpdateUi(busy = true, text = tr("Baixando a versão nova…"))) }
        viewModelScope.launch {
            try {
                io { pc.updateAction("apply") }
            } catch (e: Exception) {
                _state.update { it.copy(update = UpdateUi(text = e.message ?: tr("Não consegui começar a atualização."), canApply = true)) }
                return@launch
            }
            // Depois de instalar, o PhoneCóde fecha por completo no computador; o usuário abre de novo lá.
            val closed = tr("Atualizado. O PhoneCóde fechou no computador; abra de novo lá para usar a versão nova.")
            repeat(300) {
                delay(2000)
                try {
                    val json = io { pc.updateStatus() }
                    val phase = json.str("phase")
                    if (phase == "error") {
                        _state.update { it.copy(update = UpdateUi(text = I18n.server(json.str("message")))) }
                        return@launch
                    }
                    if (phase == "closing") {
                        _state.update { it.copy(update = UpdateUi(text = closed)) }
                        return@launch
                    }
                    _state.update { it.copy(update = UpdateUi(busy = true, text = I18n.server(json.str("message", tr("Atualizando…"))))) }
                } catch (e: ConnectionLostException) {
                    _state.update { it.copy(update = UpdateUi(text = closed)) }
                    return@launch
                } catch (e: ApiException) {
                    // Resposta de erro passageira: continua acompanhando.
                }
            }
            _state.update { it.copy(update = UpdateUi(text = tr("A atualização está demorando. Confira o PhoneCóde no computador."))) }
        }
    }

    // ---- Leitura de JSON ----

    private fun parseMessages(array: JSONArray?): List<ChatMessage> {
        if (array == null) return emptyList()
        val out = mutableListOf<ChatMessage>()
        for (i in 0 until array.length()) {
            val item = array.optJSONObject(i) ?: continue
            val role = item.str("role")
            val text = item.str("text")
            if ((role != "user" && role != "assistant") || text.isEmpty()) continue
            out.add(
                ChatMessage(
                    id = item.str("id", "h$i"),
                    role = role,
                    text = text,
                    partial = item.str("status") == "partial",
                )
            )
        }
        return out
    }

    private fun parseApprovals(array: JSONArray?): List<ApprovalItem> {
        if (array == null) return emptyList()
        val out = mutableListOf<ApprovalItem>()
        for (i in 0 until array.length()) {
            val item = array.optJSONObject(i) ?: continue
            val id = item.str("id")
            if (id.isEmpty()) continue
            out.add(
                ApprovalItem(
                    id = id,
                    kind = item.str("kind"),
                    title = I18n.server(item.str("title")),
                    reason = I18n.server(item.str("reason")),
                    command = item.str("command"),
                    cwd = item.str("cwd"),
                    target = item.str("target"),
                    canAllow = item.optBoolean("canAllow", true),
                )
            )
        }
        return out
    }

    private fun flatten(json: JSONObject?): List<Pair<String, String>> {
        if (json == null) return emptyList()
        val out = mutableListOf<Pair<String, String>>()
        val keys = json.keys()
        while (keys.hasNext()) {
            val key = keys.next()
            val value = json.opt(key)
            if (value is JSONObject || value is JSONArray || value == null || value == JSONObject.NULL) continue
            out.add(key to value.toString())
        }
        return out.take(8)
    }
}

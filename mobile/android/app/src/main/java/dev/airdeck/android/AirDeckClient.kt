package dev.airdeck.android

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.Base64
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.TimeUnit

data class AirDeckUiState(
    val config: AirDeckConfig? = null,
    val connected: Boolean = false,
    val statusLabel: String = "未连接",
    val mode: InputMode = InputMode.BACKGROUND,
    val selectedModel: AntigravityModel = AntigravityModel.HYDROGEN,
    val screenBitmap: Bitmap? = null,
    val frameWidth: Int = 1280,
    val frameHeight: Int = 800,
    val tasks: List<AirDeckTask> = emptyList(),
    val toast: String? = null,
)

class AirDeckClient(context: Context) {
    private val prefs = context.getSharedPreferences("airdeck_prefs", Context.MODE_PRIVATE)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val http = OkHttpClient.Builder()
        .connectTimeout(12, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS) // keep WebSocket alive
        .pingInterval(20, TimeUnit.SECONDS)
        .build()

    private val _state = MutableStateFlow(AirDeckUiState())
    val state: StateFlow<AirDeckUiState> = _state.asStateFlow()

    private var ws: WebSocket? = null
    private var reconnectJob: Job? = null
    private var toastJob: Job? = null

    init {
        val savedUrl = prefs.getString("base_url", null)
        val savedToken = prefs.getString("token", null)
        if (!savedUrl.isNullOrBlank() && !savedToken.isNullOrBlank()) {
            val cfg = AirDeckConfig(savedUrl, savedToken)
            _state.update { it.copy(config = cfg) }
            connect()
        }
    }

    fun pair(cfg: AirDeckConfig) {
        prefs.edit()
            .putString("base_url", cfg.normalizedBaseUrl)
            .putString("token", cfg.token.trim())
            .apply()
        _state.update { it.copy(config = cfg) }
        connect()
    }

    fun unpair() {
        disconnect()
        prefs.edit().clear().apply()
        _state.update { AirDeckUiState(statusLabel = "未配对") }
    }

    fun selectModel(model: AntigravityModel) {
        _state.update { it.copy(selectedModel = model) }
    }

    fun showToast(msg: String) {
        _state.update { it.copy(toast = msg) }
        toastJob?.cancel()
        toastJob = scope.launch {
            delay(2200)
            _state.update { if (it.toast == msg) it.copy(toast = null) else it }
        }
    }

    fun connect() {
        disconnect()
        val cfg = _state.value.config ?: return
        _state.update { it.copy(statusLabel = "连接 Mac 中…") }
        val req = Request.Builder()
            .url(cfg.webSocketUrl())
            .header("Authorization", "Bearer ${cfg.token}")
            .build()
        ws = http.newWebSocket(req, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                _state.update { it.copy(connected = true, statusLabel = "已连接 Mac") }
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                handleWsMessage(text)
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                _state.update { it.copy(connected = false, statusLabel = "连接断开，重连中…") }
                scheduleReconnect()
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                _state.update { it.copy(connected = false, statusLabel = "连接已关闭") }
                if (_state.value.config != null && code != 1000) scheduleReconnect()
            }
        })
    }

    private fun scheduleReconnect() {
        reconnectJob?.cancel()
        reconnectJob = scope.launch {
            delay(1800)
            if (_state.value.config != null) connect()
        }
    }

    fun disconnect() {
        reconnectJob?.cancel()
        reconnectJob = null
        ws?.close(1000, "bye")
        ws = null
        _state.update { it.copy(connected = false) }
    }

    private fun handleWsMessage(raw: String) {
        val msg = runCatching { JSONObject(raw) }.getOrNull() ?: return
        when (msg.optString("type")) {
            "observe" -> {
                val data = msg.optJSONObject("data") ?: return
                applyObservation(data)
            }
            "error" -> {
                val err = msg.optString("message")
                if (err.isNotBlank()) showToast(err)
            }
        }
    }

    private fun applyObservation(data: JSONObject) {
        val label = data.optString("label").takeIf { it.isNotBlank() }
        val mode = data.optString("mode").takeIf { it.isNotBlank() }?.let(InputMode::fromWire)
        val jpegB64 = data.optString("jpeg").takeIf { it.isNotBlank() }
        val bmp: Bitmap? = jpegB64?.let {
            runCatching {
                val bytes = Base64.decode(it, Base64.DEFAULT)
                BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
            }.getOrNull()
        }
        val parsedTasks = data.optJSONArray("tasks")?.let { arr ->
            (0 until arr.length()).mapNotNull { i ->
                val o = arr.optJSONObject(i) ?: return@mapNotNull null
                val notes = o.optJSONArray("notes")
                val latest = if (notes != null && notes.length() > 0) {
                    notes.optString(notes.length() - 1)
                } else {
                    o.optString("outcome").ifBlank { o.optString("state") }
                }
                AirDeckTask(
                    id = o.optInt("id"),
                    title = o.optString("title"),
                    state = o.optString("state"),
                    note = latest,
                )
            }
        }
        _state.update { cur ->
            cur.copy(
                connected = true,
                statusLabel = label ?: cur.statusLabel,
                mode = mode ?: cur.mode,
                screenBitmap = bmp ?: cur.screenBitmap,
                frameWidth = bmp?.width ?: cur.frameWidth,
                frameHeight = bmp?.height ?: cur.frameHeight,
                tasks = parsedTasks ?: cur.tasks,
            )
        }
    }

    private fun postJson(path: String, payload: JSONObject, onOk: (() -> Unit)? = null) {
        val cfg = _state.value.config ?: return
        scope.launch {
            val req = Request.Builder()
                .url("${cfg.normalizedBaseUrl}$path")
                .header("Authorization", "Bearer ${cfg.token}")
                .post(payload.toString().toRequestBody("application/json; charset=utf-8".toMediaType()))
                .build()
            runCatching {
                http.newCall(req).execute().use { resp ->
                    val text = resp.body?.string().orEmpty()
                    if (!resp.isSuccessful) {
                        val err = runCatching { JSONObject(text).optString("error") }.getOrNull()
                        throw IllegalStateException(err?.ifBlank { null } ?: "HTTP ${resp.code}")
                    }
                    onOk?.invoke()
                }
            }.onFailure { e ->
                showToast(e.message ?: "请求失败")
            }
        }
    }

    fun refreshObserve() {
        val cfg = _state.value.config ?: return
        scope.launch {
            val req = Request.Builder()
                .url("${cfg.normalizedBaseUrl}/api/observe")
                .header("Authorization", "Bearer ${cfg.token}")
                .get()
                .build()
            runCatching {
                http.newCall(req).execute().use { resp ->
                    val text = resp.body?.string().orEmpty()
                    if (!resp.isSuccessful) throw IllegalStateException("HTTP ${resp.code}")
                    applyObservation(JSONObject(text))
                }
            }.onFailure { showToast(it.message ?: "刷新失败") }
        }
    }

    fun sendTask(text: String) {
        val clean = text.trim()
        if (clean.isEmpty()) return
        val st = _state.value
        val body = JSONObject().apply {
            put("text", clean)
            put("mode", st.mode.wire)
            if (st.selectedModel.spec.isNotEmpty()) put("provider", st.selectedModel.spec)
        }
        postJson("/api/task", body) { showToast("已发送给 Antigravity") }
    }

    fun sendAct(lines: List<String>, toastMsg: String? = null) {
        val body = JSONObject().apply { put("lines", JSONArray(lines)) }
        postJson("/api/act", body) { if (toastMsg != null) showToast(toastMsg) }
    }

    fun setMode(mode: InputMode) {
        postJson("/api/mode", JSONObject().put("mode", mode.wire)) {
            _state.update { it.copy(mode = mode) }
            showToast("已切换至 ${mode.title}")
        }
    }

    fun emergencyStop() {
        postJson("/api/stop", JSONObject()) { showToast("已发送紧急停止 (Esc×2)") }
    }
}

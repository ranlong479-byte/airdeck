package dev.airdeck.android

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.QrCodeScanner
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlin.math.max
import kotlin.math.min

private val BgDark = Color(0xFF0B0E14)
private val SurfaceDark = Color(0xFF161B26)
private val SurfaceAlt = Color(0xFF1F2636)
private val AccentCyan = Color(0xFF38BDF8)
private val DangerRed = Color(0xFFEF4444)

@Composable
fun AirDeckRoot(
    client: AirDeckClient,
    onScanQr: () -> Unit,
    onToggleVoice: (String, (String) -> Unit, (Boolean) -> Unit) -> Unit,
) {
    val ui by client.state.collectAsState()
    var showPairingSheet by remember { mutableStateOf(false) }

    Surface(modifier = Modifier.fillMaxSize(), color = BgDark, contentColor = Color(0xFFF1F5F9)) {
        if (ui.config == null || showPairingSheet) {
            PairingScreen(
                existing = ui.config,
                onScanQr = onScanQr,
                onPair = { cfg ->
                    client.pair(cfg)
                    showPairingSheet = false
                },
                onUnpair = {
                    client.unpair()
                    showPairingSheet = false
                },
                onCancel = if (ui.config != null) ({ showPairingSheet = false }) else null,
            )
        } else {
            MainControlScreen(
                ui = ui,
                client = client,
                onOpenPairing = { showPairingSheet = true },
                onToggleVoice = onToggleVoice,
            )
        }
    }
}

@Composable
private fun PairingScreen(
    existing: AirDeckConfig?,
    onScanQr: () -> Unit,
    onPair: (AirDeckConfig) -> Unit,
    onUnpair: () -> Unit,
    onCancel: (() -> Unit)?,
) {
    var pairLink by remember { mutableStateOf("") }
    var host by remember { mutableStateOf(existing?.baseUrl ?: "https://airdeck-mac.tailnet.ts.net") }
    var token by remember { mutableStateOf(existing?.token ?: "") }
    var err by remember { mutableStateOf<String?>(null) }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .systemBarsPadding()
            .verticalScroll(rememberScrollState())
            .padding(20.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
            Text("AirDeck 配对", fontSize = 22.sp, fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
            if (onCancel != null) {
                TextButton(onClick = onCancel) { Text("返回", color = AccentCyan) }
            }
        }
        Text(
            "手机开启官方 Tailscale App 后，扫描 Mac 控制台二维码即可跨网安全遥控 Mac 上的 Antigravity。",
            fontSize = 13.sp,
            color = Color(0xFF94A3B8),
        )

        Button(
            onClick = onScanQr,
            modifier = Modifier.fillMaxWidth().height(50.dp),
            colors = ButtonDefaults.buttonColors(containerColor = AccentCyan, contentColor = BgDark),
            shape = RoundedCornerShape(14.dp),
        ) {
            Icon(Icons.Default.QrCodeScanner, contentDescription = null)
            Spacer(Modifier.width(8.dp))
            Text("扫描 Mac 配对二维码", fontWeight = FontWeight.Bold)
        }

        Column(
            modifier = Modifier.fillMaxWidth().background(SurfaceDark, RoundedCornerShape(16.dp)).padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text("或粘贴配对链接 (/pair?token=...)", fontSize = 12.sp, color = Color(0xFF94A3B8))
            OutlinedTextField(
                value = pairLink,
                onValueChange = { pairLink = it; err = null },
                placeholder = { Text("https://airdeck-mac....ts.net/pair?token=...") },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
            Button(
                onClick = {
                    val cfg = AirDeckConfig.parsePairUrl(pairLink)
                    if (cfg != null) onPair(cfg) else err = "配对链接格式不正确，请粘贴完整 /pair?token=... 链接"
                },
                modifier = Modifier.fillMaxWidth(),
            ) { Text("通过链接配对") }
        }

        Column(
            modifier = Modifier.fillMaxWidth().background(SurfaceDark, RoundedCornerShape(16.dp)).padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text("手动填写 Mac 地址与 Token", fontSize = 12.sp, color = Color(0xFF94A3B8))
            OutlinedTextField(value = host, onValueChange = { host = it }, label = { Text("Mac 地址") }, singleLine = true, modifier = Modifier.fillMaxWidth())
            OutlinedTextField(value = token, onValueChange = { token = it }, label = { Text("Token") }, singleLine = true, modifier = Modifier.fillMaxWidth())
            Button(
                onClick = {
                    if (host.isBlank() || token.isBlank()) err = "请填写完整地址和 Token"
                    else onPair(AirDeckConfig(host.trim(), token.trim()))
                },
                modifier = Modifier.fillMaxWidth(),
            ) { Text("保存并连接") }
        }

        if (err != null) Text(err!!, color = DangerRed, fontSize = 13.sp)
        if (existing != null) {
            OutlinedButton(onClick = onUnpair, modifier = Modifier.fillMaxWidth()) {
                Text("断开并清除当前配对", color = DangerRed)
            }
        }
    }
}

@Composable
private fun MainControlScreen(
    ui: AirDeckUiState,
    client: AirDeckClient,
    onOpenPairing: () -> Unit,
    onToggleVoice: (String, (String) -> Unit, (Boolean) -> Unit) -> Unit,
) {
    var activeTab by remember { mutableIntStateOf(0) }
    var tapClickEnabled by remember { mutableStateOf(true) }
    var draftText by remember { mutableStateOf("") }
    var speechLang by remember { mutableStateOf("zh-CN") }
    var recording by remember { mutableStateOf(false) }
    var typeText by remember { mutableStateOf("") }
    var pointerX by remember { mutableIntStateOf(640) }
    var pointerY by remember { mutableIntStateOf(400) }
    var modeMenuOpen by remember { mutableStateOf(false) }
    var modelMenuOpen by remember { mutableStateOf(false) }
    var imageSize by remember { mutableStateOf(IntSize(1, 1)) }

    Box(modifier = Modifier.fillMaxSize().systemBarsPadding()) {
        Column(modifier = Modifier.fillMaxSize()) {
            // Top bar
            Row(
                modifier = Modifier.fillMaxWidth().background(SurfaceDark).padding(horizontal = 10.dp, vertical = 8.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Box(
                    modifier = Modifier.size(8.dp).clip(CircleShape)
                        .background(if (ui.connected) Color(0xFF22C55E) else Color(0xFFF59E0B))
                )
                Text(
                    ui.statusLabel,
                    fontSize = 12.sp,
                    fontWeight = FontWeight.SemiBold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f),
                )

                Box {
                    TextButton(onClick = { modeMenuOpen = true }, contentPadding = PaddingValues(horizontal = 8.dp, vertical = 2.dp)) {
                        Text(ui.mode.title, fontSize = 11.sp, color = Color(0xFFE2E8F0))
                    }
                    DropdownMenu(expanded = modeMenuOpen, onDismissRequest = { modeMenuOpen = false }) {
                        InputMode.entries.forEach { m ->
                            DropdownMenuItem(text = { Text(m.title) }, onClick = { modeMenuOpen = false; client.setMode(m) })
                        }
                    }
                }

                Box {
                    TextButton(onClick = { modelMenuOpen = true }, contentPadding = PaddingValues(horizontal = 8.dp, vertical = 2.dp)) {
                        Text(ui.selectedModel.label, fontSize = 11.sp, color = AccentCyan)
                    }
                    DropdownMenu(expanded = modelMenuOpen, onDismissRequest = { modelMenuOpen = false }) {
                        AntigravityModel.entries.forEach { m ->
                            DropdownMenuItem(text = { Text(m.label) }, onClick = { modelMenuOpen = false; client.selectModel(m) })
                        }
                    }
                }

                Button(
                    onClick = { client.emergencyStop() },
                    colors = ButtonDefaults.buttonColors(containerColor = DangerRed, contentColor = Color.White),
                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                    shape = RoundedCornerShape(8.dp),
                    modifier = Modifier.height(30.dp),
                ) { Text("停止", fontSize = 11.sp, fontWeight = FontWeight.Bold) }

                IconButton(onClick = onOpenPairing, modifier = Modifier.size(30.dp)) {
                    Icon(Icons.Default.Settings, contentDescription = "配对设置", tint = Color(0xFF94A3B8))
                }
            }

            // Live Mac Screen Canvas
            Box(
                modifier = Modifier.fillMaxWidth().weight(1f).background(Color(0xFF05070B)),
                contentAlignment = Alignment.Center,
            ) {
                val bmp = ui.screenBitmap
                if (bmp != null) {
                    Image(
                        bitmap = bmp.asImageBitmap(),
                        contentDescription = "Mac Screen",
                        contentScale = ContentScale.Fit,
                        modifier = Modifier
                            .fillMaxSize()
                            .onSizeChanged { imageSize = it }
                            .pointerInput(tapClickEnabled, ui.frameWidth, ui.frameHeight) {
                                detectTapGestures { offset ->
                                    if (!tapClickEnabled || imageSize.width <= 0 || imageSize.height <= 0) return@detectTapGestures
                                    val boxW = imageSize.width.toFloat()
                                    val boxH = imageSize.height.toFloat()
                                    val imgAspect = ui.frameWidth.toFloat() / max(1, ui.frameHeight)
                                    val boxAspect = boxW / max(1f, boxH)
                                    val (dispW, dispH, padX, padY) = if (imgAspect > boxAspect) {
                                        val h = boxW / imgAspect
                                        listOf(boxW, h, 0f, (boxH - h) / 2f)
                                    } else {
                                        val w = boxH * imgAspect
                                        listOf(w, boxH, (boxW - w) / 2f, 0f)
                                    }
                                    val rx = ((offset.x - padX) / dispW).coerceIn(0f, 1f)
                                    val ry = ((offset.y - padY) / dispH).coerceIn(0f, 1f)
                                    pointerX = (rx * ui.frameWidth).toInt().coerceIn(0, ui.frameWidth - 1)
                                    pointerY = (ry * ui.frameHeight).toInt().coerceIn(0, ui.frameHeight - 1)
                                    client.sendAct(listOf("click $pointerX $pointerY"), "点击 ($pointerX, $pointerY)")
                                }
                            },
                    )
                } else {
                    Text("等待 Mac 画面帧…\n请确认 Mac 已运行 AirDeck.app", fontSize = 13.sp, color = Color(0xFF94A3B8))
                }

                Row(
                    modifier = Modifier.align(Alignment.TopEnd).padding(8.dp),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    Text(
                        if (tapClickEnabled) "点屏: 开" else "点屏: 关",
                        fontSize = 11.sp,
                        modifier = Modifier
                            .clip(RoundedCornerShape(999.dp))
                            .background(if (tapClickEnabled) AccentCyan.copy(alpha = 0.35f) else Color.Black.copy(alpha = 0.65f))
                            .clickable { tapClickEnabled = !tapClickEnabled }
                            .padding(horizontal = 10.dp, vertical = 5.dp),
                    )
                    IconButton(
                        onClick = { client.refreshObserve() },
                        modifier = Modifier.size(28.dp).clip(CircleShape).background(Color.Black.copy(alpha = 0.65f)),
                    ) {
                        Icon(Icons.Default.Refresh, contentDescription = "刷新", tint = Color.White, modifier = Modifier.size(16.dp))
                    }
                }
            }

            // Bottom Tabs
            Row(
                modifier = Modifier.fillMaxWidth().background(SurfaceDark).padding(horizontal = 10.dp, vertical = 6.dp),
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                listOf("AI 语音草稿", "虚拟触摸板", "键盘快捷键").forEachIndexed { idx, title ->
                    Box(
                        modifier = Modifier
                            .weight(1f)
                            .clip(RoundedCornerShape(10.dp))
                            .background(if (activeTab == idx) AccentCyan.copy(alpha = 0.25f) else SurfaceAlt)
                            .clickable { activeTab = idx }
                            .padding(vertical = 8.dp),
                        contentAlignment = Alignment.Center,
                    ) { Text(title, fontSize = 12.sp, fontWeight = FontWeight.SemiBold) }
                }
            }

            // Control Deck
            Column(modifier = Modifier.fillMaxWidth().background(SurfaceDark).padding(12.dp)) {
                when (activeTab) {
                    0 -> {
                        if (ui.tasks.isNotEmpty()) {
                            Column(verticalArrangement = Arrangement.spacedBy(4.dp), modifier = Modifier.padding(bottom = 8.dp)) {
                                ui.tasks.takeLast(2).reversed().forEach { t ->
                                    Column(
                                        modifier = Modifier.fillMaxWidth().background(SurfaceAlt, RoundedCornerShape(10.dp)).padding(8.dp)
                                    ) {
                                        Text("#${t.id} · ${t.title}", fontSize = 11.sp, fontWeight = FontWeight.Bold, color = AccentCyan, maxLines = 1)
                                        if (t.note.isNotBlank()) Text(t.note, fontSize = 11.sp, color = Color(0xFFCBD5E1), maxLines = 2)
                                    }
                                }
                            }
                        }
                        OutlinedTextField(
                            value = draftText,
                            onValueChange = { draftText = it },
                            placeholder = { Text("语音转可编辑草稿，或直接输入发给 Antigravity…", fontSize = 13.sp) },
                            maxLines = 3,
                            modifier = Modifier.fillMaxWidth(),
                        )
                        Spacer(Modifier.height(8.dp))
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                            OutlinedButton(onClick = { speechLang = if (speechLang == "zh-CN") "en-US" else "zh-CN" }) {
                                Text(if (speechLang == "zh-CN") "中文" else "EN", fontSize = 12.sp)
                            }
                            Button(
                                onClick = {
                                    val prefix = if (draftText.isBlank()) "" else "$draftText "
                                    onToggleVoice(
                                        speechLang,
                                        { spoken -> draftText = (prefix + spoken).trim() },
                                        { rec -> recording = rec },
                                    )
                                },
                                modifier = Modifier.weight(1f),
                                colors = ButtonDefaults.buttonColors(
                                    containerColor = if (recording) DangerRed else AccentCyan.copy(alpha = 0.28f),
                                    contentColor = Color.White,
                                ),
                            ) { Text(if (recording) "正在听写…点此停止" else "语音生成草稿") }
                            Button(
                                onClick = {
                                    val msg = draftText
                                    draftText = ""
                                    client.sendTask(msg)
                                },
                                colors = ButtonDefaults.buttonColors(containerColor = AccentCyan, contentColor = BgDark),
                            ) { Text("发送", fontWeight = FontWeight.Bold) }
                        }
                    }

                    1 -> {
                        Box(
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(145.dp)
                                .clip(RoundedCornerShape(14.dp))
                                .background(SurfaceAlt)
                                .border(1.dp, AccentCyan.copy(alpha = 0.35f), RoundedCornerShape(14.dp))
                                .pointerInput(ui.frameWidth, ui.frameHeight) {
                                    detectTapGestures {
                                        client.sendAct(listOf("click $pointerX $pointerY"), "点击 ($pointerX, $pointerY)")
                                    }
                                }
                                .pointerInput(ui.frameWidth, ui.frameHeight) {
                                    detectDragGestures(
                                        onDrag = { change, dragAmount ->
                                            change.consume()
                                            pointerX = min(ui.frameWidth - 1, max(0, pointerX + (dragAmount.x * 1.6f).toInt()))
                                            pointerY = min(ui.frameHeight - 1, max(0, pointerY + (dragAmount.y * 1.6f).toInt()))
                                        },
                                        onDragEnd = { client.sendAct(listOf("move $pointerX $pointerY")) },
                                    )
                                },
                            contentAlignment = Alignment.Center,
                        ) {
                            Text("单指拖动移动指针 · 轻点左键\n($pointerX, $pointerY)", fontSize = 12.sp, color = Color(0xFF94A3B8))
                        }
                        Spacer(Modifier.height(8.dp))
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            listOf("上滚" to "scroll up 4", "下滚" to "scroll down 4", "回车" to "press return", "Esc" to "press escape").forEach { (lbl, cmd) ->
                                Button(
                                    onClick = { client.sendAct(listOf(cmd), lbl) },
                                    modifier = Modifier.weight(1f),
                                    colors = ButtonDefaults.buttonColors(containerColor = SurfaceAlt),
                                    contentPadding = PaddingValues(vertical = 8.dp),
                                ) { Text(lbl, fontSize = 12.sp) }
                            }
                        }
                    }

                    else -> {
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                            OutlinedTextField(
                                value = typeText,
                                onValueChange = { typeText = it },
                                placeholder = { Text("直接键入 Mac 焦点窗口…", fontSize = 13.sp) },
                                singleLine = true,
                                modifier = Modifier.weight(1f),
                            )
                            Button(
                                onClick = {
                                    if (typeText.isNotEmpty()) {
                                        val esc = escapeFreefallType(typeText)
                                        typeText = ""
                                        client.sendAct(listOf("type \"$esc\""), "已输入文字")
                                    }
                                },
                                colors = ButtonDefaults.buttonColors(containerColor = AccentCyan, contentColor = BgDark),
                            ) { Text("键入", fontWeight = FontWeight.Bold) }
                        }
                        Spacer(Modifier.height(8.dp))
                        val shortcuts = listOf(
                            "Return" to "press return", "Tab" to "press tab", "⌫" to "press backspace", "Esc" to "press escape", "Space" to "press space",
                            "⌘C" to "press cmd+c", "⌘V" to "press cmd+v", "⌘Z" to "press cmd+z", "⌘T" to "press cmd+t", "⌘W" to "press cmd+w",
                            "↑" to "press up", "↓" to "press down", "←" to "press left", "→" to "press right", "⌘A" to "press cmd+a",
                        )
                        LazyVerticalGrid(
                            columns = GridCells.Fixed(5),
                            horizontalArrangement = Arrangement.spacedBy(6.dp),
                            verticalArrangement = Arrangement.spacedBy(6.dp),
                            modifier = Modifier.height(132.dp),
                        ) {
                            items(shortcuts) { (lbl, cmd) ->
                                Box(
                                    modifier = Modifier
                                        .clip(RoundedCornerShape(9.dp))
                                        .background(SurfaceAlt)
                                        .clickable { client.sendAct(listOf(cmd), lbl) }
                                        .padding(vertical = 10.dp),
                                    contentAlignment = Alignment.Center,
                                ) { Text(lbl, fontSize = 11.sp, fontWeight = FontWeight.SemiBold) }
                            }
                        }
                    }
                }
            }
        }

        val toast = ui.toast
        if (toast != null) {
            Text(
                toast,
                fontSize = 12.sp,
                modifier = Modifier
                    .align(Alignment.BottomCenter)
                    .padding(bottom = 16.dp)
                    .clip(RoundedCornerShape(999.dp))
                    .background(Color(0xEE0F172A))
                    .padding(horizontal = 14.dp, vertical = 8.dp),
            )
        }
    }
}

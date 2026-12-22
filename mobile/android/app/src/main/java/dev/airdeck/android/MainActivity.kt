package dev.airdeck.android

import android.Manifest
import android.content.pm.PackageManager
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.core.content.ContextCompat
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions

class MainActivity : ComponentActivity() {
    private lateinit var client: AirDeckClient
    private lateinit var speech: SpeechDraftHelper
    private var listening = false

    private val qrLauncher = registerForActivityResult(ScanContract()) { result ->
        val raw = result.contents ?: return@registerForActivityResult
        val cfg = AirDeckConfig.parsePairUrl(raw)
        if (cfg != null) {
            client.pair(cfg)
            client.showToast("扫码配对成功")
        } else {
            client.showToast("未识别为 AirDeck 配对二维码")
        }
    }

    private val audioPermLauncher = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (!granted) client.showToast("需要麦克风权限才能语音生成草稿")
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        client = AirDeckClient(applicationContext)
        speech = SpeechDraftHelper(this)

        setContent {
            MaterialTheme(colorScheme = darkColorScheme()) {
                AirDeckRoot(
                    client = client,
                    onScanQr = {
                        val opts = ScanOptions().apply {
                            setDesiredBarcodeFormats(ScanOptions.QR_CODE)
                            setPrompt("请扫描 Mac AirDeck 配对二维码")
                            setBeepEnabled(false)
                            setOrientationLocked(true)
                        }
                        qrLauncher.launch(opts)
                    },
                    onToggleVoice = { lang, onPartial, onState ->
                        if (listening) {
                            speech.stop()
                            listening = false
                            onState(false)
                        } else {
                            if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
                                audioPermLauncher.launch(Manifest.permission.RECORD_AUDIO)
                                return@AirDeckRoot
                            }
                            listening = true
                            speech.start(
                                languageTag = lang,
                                onPartial = onPartial,
                                onState = { active -> listening = active; onState(active) },
                                onError = { msg -> listening = false; onState(false); client.showToast(msg) },
                            )
                        }
                    },
                )
            }
        }
    }

    override fun onDestroy() {
        super.onDestroy()
        speech.stop()
        client.disconnect()
    }
}

package com.phonecode.app

import android.content.ActivityNotFoundException
import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import android.speech.RecognizerIntent
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.animation.togetherWith
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.repeatOnLifecycle

/** Tela nativa (Jetpack Compose) do PhoneCóde: o mesmo chat do modo web, com animações. */
class NativeActivity : ComponentActivity() {
    companion object {
        @Volatile
        private var visible = false

        /** O serviço de avisos só notifica quando o app não está na tela. */
        @JvmStatic
        fun isVisible(): Boolean = visible

        /** Aberto pelo HeyPhone: já liga o microfone. */
        const val EXTRA_LISTEN = "com.phonecode.app.LISTEN"
    }

    private var pendingListen = false

    private val vm: ChatViewModel by viewModels()
    private var voiceText by mutableStateOf<String?>(null)

    private val voiceLauncher = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        if (result.resultCode == RESULT_OK) {
            val heard = result.data?.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)
            voiceText = heard?.firstOrNull()
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.dark(Color.TRANSPARENT),
            navigationBarStyle = SystemBarStyle.dark(Color.TRANSPARENT),
        )
        super.onCreate(savedInstanceState)
        TextSize.load(this)
        Speaker.load(this)

        if (Prefs.load(this) == null) {
            startActivity(Intent(this, ConnectActivity::class.java))
            finish()
            return
        }
        // O código do QR só vale uma vez: depois de recriar a tela (processo morto) ele não vem de novo.
        val pairCode = if (savedInstanceState == null) intent.getStringExtra(ConnectActivity.EXTRA_PAIR_CODE) else null
        intent.removeExtra(ConnectActivity.EXTRA_PAIR_CODE)
        vm.start(pairCode)
        pendingListen = savedInstanceState == null && intent.getBooleanExtra(EXTRA_LISTEN, false)
        intent.removeExtra(EXTRA_LISTEN)
        if (HeyPhoneService.isEnabled(this)) HeyPhoneService.start(this)

        val micAvailable = packageManager.queryIntentActivities(Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH), 0).isNotEmpty()

        setContent {
            PhoneCodeTheme {
                val state by vm.state.collectAsStateWithLifecycle()
                var screen by rememberSaveable { mutableStateOf("chat") }
                val lifecycleOwner = LocalLifecycleOwner.current

                LaunchedEffect(lifecycleOwner) {
                    lifecycleOwner.lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) {
                        vm.refresh()
                        vm.pollLoop()
                    }
                }

                AnimatedContent(
                    targetState = screen,
                    transitionSpec = {
                        if (targetState != "chat") {
                            (slideInHorizontally { it } + fadeIn()) togetherWith (slideOutHorizontally { -it / 3 } + fadeOut())
                        } else {
                            (slideInHorizontally { -it / 3 } + fadeIn()) togetherWith (slideOutHorizontally { it } + fadeOut())
                        }
                    },
                    label = "screens",
                ) { target ->
                    if (target == "touchpad") {
                        BackHandler { screen = "chat" }
                        TouchpadScreen(vm = vm, state = state, onBack = { screen = "chat" })
                    } else if (target == "settings") {
                        BackHandler { screen = "chat" }
                        SettingsScreen(
                            vm = vm,
                            state = state,
                            onBack = { screen = "chat" },
                            onDisconnected = { openConnect(autoScan = false) },
                        )
                    } else {
                        ChatScreen(
                            vm = vm,
                            state = state,
                            micAvailable = micAvailable,
                            voiceText = voiceText,
                            onVoiceConsumed = { voiceText = null },
                            onMic = { listen() },
                            onOpenSettings = { screen = "settings" },
                            onScan = { openConnect(autoScan = true) },
                            onOpenTouchpad = { screen = "touchpad" },
                        )
                    }
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        if (intent.getBooleanExtra(EXTRA_LISTEN, false)) {
            intent.removeExtra(EXTRA_LISTEN)
            pendingListen = true
        }
        // Voltando da tela de conexão depois de escanear um QR novo.
        val code = intent.getStringExtra(ConnectActivity.EXTRA_PAIR_CODE)
        if (code != null) {
            intent.removeExtra(ConnectActivity.EXTRA_PAIR_CODE)
            vm.restart(code)
        }
    }

    override fun onStart() {
        super.onStart()
        HeyPhoneService.pauseListening()
    }

    override fun onResume() {
        super.onResume()
        visible = true
        HeyPhoneService.cancelAlert(this)
        AppUpdater.autoCheck(this)
        if (pendingListen) {
            pendingListen = false
            listen()
        }
    }

    override fun onStop() {
        super.onStop()
        Speaker.stop()
        HeyPhoneService.resumeListening()
    }

    override fun onPause() {
        visible = false
        super.onPause()
    }

    private fun listen() {
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_PROMPT, tr("Fale o seu pedido"))
        }
        try {
            voiceLauncher.launch(intent)
        } catch (e: ActivityNotFoundException) {
            // O botão só aparece quando há reconhecimento de voz; se sumiu, nada a fazer.
        }
    }

    private fun openConnect(autoScan: Boolean) {
        val intent = Intent(this, ConnectActivity::class.java)
        intent.putExtra(ConnectActivity.EXTRA_AUTO_SCAN, autoScan)
        startActivity(intent)
        if (!autoScan) finish()
    }

}

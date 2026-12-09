package com.phonecode.app

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.provider.Settings
import org.json.JSONArray
import org.json.JSONObject
import org.vosk.Model
import org.vosk.Recognizer
import org.vosk.android.RecognitionListener
import org.vosk.android.SpeechService
import org.vosk.android.StorageService
import java.io.IOException

/**
 * HeyPhone: escuta o microfone no próprio celular (Vosk, sem internet) e abre o PhoneCode
 * já ouvindo quando a pessoa diz "HeyPhone". Só roda se o usuário ligar em Ajustes.
 */
class HeyPhoneService : Service(), RecognitionListener {
    companion object {
        private const val ACTION_START = "com.phonecode.app.heyphone.START"
        private const val ACTION_STOP = "com.phonecode.app.heyphone.STOP"
        private const val CHANNEL_LISTEN = "heyphone_listen"
        private const val CHANNEL_ALERT = "heyphone_alert"
        private const val ID_LISTEN = 4201
        private const val ID_ALERT = 4202
        private const val PREFS = "phonecode_settings"
        private const val KEY_ENABLED = "hey_phone"

        /** "HeyPhone" dito em português: o modelo pequeno às vezes só entende "fone", então isso também vale. */
        private val DEFAULT_PHRASES = listOf("ei fone", "rei fone", "hei fone", "hey phone", "fone")

        @Volatile
        private var instance: HeyPhoneService? = null

        fun isEnabled(context: Context): Boolean =
            context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(KEY_ENABLED, false)

        fun setEnabled(context: Context, value: Boolean) {
            context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putBoolean(KEY_ENABLED, value).apply()
        }

        fun hasMicPermission(context: Context): Boolean =
            context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

        /** Precisa ser chamado com o app na tela (regra do Android para usar o microfone em segundo plano). */
        fun start(context: Context) {
            if (!hasMicPermission(context)) return
            try {
                context.startForegroundService(Intent(context, HeyPhoneService::class.java).setAction(ACTION_START))
            } catch (e: RuntimeException) {
                // O Android recusou (app fora da tela): tenta de novo na próxima abertura.
            }
        }

        fun stop(context: Context) {
            context.stopService(Intent(context, HeyPhoneService::class.java))
        }

        /** Com o app aberto, o microfone fica livre para o botão de voz. */
        fun pauseListening() {
            instance?.setPaused(true)
        }

        fun resumeListening() {
            instance?.setPaused(false)
        }

        fun cancelAlert(context: Context) {
            context.getSystemService(NotificationManager::class.java)?.cancel(ID_ALERT)
        }
    }

    private val main = Handler(Looper.getMainLooper())
    private var model: Model? = null
    private var speech: SpeechService? = null
    private var paused = false
    private var loading = false
    private var phrases: List<String> = DEFAULT_PHRASES

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        instance = this
        createChannels()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            setEnabled(this, false)
            stopSelf()
            return START_NOT_STICKY
        }
        if (!hasMicPermission(this)) {
            stopSelf()
            return START_NOT_STICKY
        }
        try {
            if (android.os.Build.VERSION.SDK_INT >= 30) {
                startForeground(ID_LISTEN, listeningNotification(), ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
            } else {
                startForeground(ID_LISTEN, listeningNotification())
            }
        } catch (e: RuntimeException) {
            stopSelf()
            return START_NOT_STICKY
        }
        // Se o app está na tela, começa pausado; volta a ouvir quando o usuário sair do app.
        paused = NativeActivity.isVisible()
        loadModel()
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        instance = null
        main.removeCallbacksAndMessages(null)
        stopRecognizer()
        model?.close()
        model = null
        super.onDestroy()
    }

    private fun loadModel() {
        if (model != null) {
            startRecognizer()
            return
        }
        if (loading) return
        loading = true
        StorageService.unpack(
            this, "model-pt", "model",
            { loaded ->
                loading = false
                model = loaded
                phrases = readPhrases()
                startRecognizer()
            },
            { error ->
                loading = false
                showProblem(trf("Não consegui preparar o reconhecimento de voz: {0}", error.message ?: tr("erro desconhecido")))
                setEnabled(this, false)
                stopSelf()
            },
        )
    }

    /** O GitHub grava em heyphone.txt as formas de "HeyPhone" que o modelo conhece. */
    private fun readPhrases(): List<String> = try {
        assets.open("model-pt/heyphone.txt").bufferedReader().readLines()
            .map { it.trim().lowercase() }
            .filter { it.isNotEmpty() }
            .ifEmpty { DEFAULT_PHRASES }
    } catch (e: IOException) {
        DEFAULT_PHRASES
    }

    private fun setPaused(value: Boolean) {
        main.post {
            paused = value
            if (value) stopRecognizer() else startRecognizer()
        }
    }

    private fun startRecognizer() {
        val loaded = model ?: return
        if (paused || speech != null) return
        try {
            val grammar = JSONArray()
            phrases.forEach { grammar.put(it) }
            grammar.put("[unk]")
            val recognizer = Recognizer(loaded, 16000f, grammar.toString())
            val service = SpeechService(recognizer, 16000f)
            service.startListening(this)
            speech = service
        } catch (e: IOException) {
            showProblem(tr("Não consegui usar o microfone para o HeyPhone."))
            main.postDelayed({ startRecognizer() }, 10_000)
        }
    }

    private fun stopRecognizer() {
        speech?.let {
            it.stop()
            it.shutdown()
        }
        speech = null
    }

    private fun heard(hypothesis: String?) {
        if (hypothesis.isNullOrEmpty()) return
        val text = try {
            JSONObject(hypothesis).optString("text", "")
        } catch (e: Exception) {
            ""
        }.trim().lowercase()
        if (text.isEmpty() || !phrases.contains(text)) return
        // Libera o microfone para o reconhecimento do pedido e abre o app.
        stopRecognizer()
        openApp()
        // Se o app não abrir (tela bloqueada), volta a ouvir depois de um tempo.
        main.postDelayed({ if (!NativeActivity.isVisible()) startRecognizer() }, 20_000)
    }

    private fun openApp() {
        val open = Intent(this, NativeActivity::class.java)
            .putExtra(NativeActivity.EXTRA_LISTEN, true)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        // Com a permissão "aparecer sobre outros apps", o Android deixa abrir direto.
        if (Settings.canDrawOverlays(this)) {
            try {
                startActivity(open)
            } catch (e: RuntimeException) {
                // Cai no aviso abaixo.
            }
        }
        val tap = PendingIntent.getActivity(
            this, 1, open, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val alert = Notification.Builder(this, CHANNEL_ALERT)
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle("HeyPhone")
            .setContentText(tr("Toque para falar com o agente"))
            .setContentIntent(tap)
            .setAutoCancel(true)
            .setCategory(Notification.CATEGORY_CALL)
            .setTimeoutAfter(30_000)
            .build()
        getSystemService(NotificationManager::class.java)?.notify(ID_ALERT, alert)
    }

    private fun createChannels() {
        val manager = getSystemService(NotificationManager::class.java) ?: return
        manager.createNotificationChannel(
            NotificationChannel(CHANNEL_LISTEN, tr("HeyPhone ouvindo"), NotificationManager.IMPORTANCE_LOW).apply {
                description = tr("Aparece enquanto o PhoneCode escuta o “HeyPhone”.")
                setShowBadge(false)
            }
        )
        manager.createNotificationChannel(
            NotificationChannel(CHANNEL_ALERT, tr("HeyPhone chamado"), NotificationManager.IMPORTANCE_HIGH).apply {
                description = tr("Avisa quando você diz “HeyPhone” e o app não pôde abrir sozinho.")
            }
        )
    }

    private fun listeningNotification(): Notification {
        val openApp = PendingIntent.getActivity(
            this, 2, Intent(this, NativeActivity::class.java), PendingIntent.FLAG_IMMUTABLE
        )
        val stop = PendingIntent.getService(
            this, 3, Intent(this, HeyPhoneService::class.java).setAction(ACTION_STOP), PendingIntent.FLAG_IMMUTABLE
        )
        return Notification.Builder(this, CHANNEL_LISTEN)
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle(tr("PhoneCode está ouvindo"))
            .setContentText(tr("Diga “HeyPhone” para fazer um pedido"))
            .setContentIntent(openApp)
            .setOngoing(true)
            .addAction(Notification.Action.Builder(null, tr("Parar"), stop).build())
            .build()
    }

    private fun showProblem(text: String) {
        val note = Notification.Builder(this, CHANNEL_ALERT)
            .setSmallIcon(android.R.drawable.stat_notify_error)
            .setContentTitle("HeyPhone")
            .setContentText(text)
            .setStyle(Notification.BigTextStyle().bigText(text))
            .setAutoCancel(true)
            .build()
        getSystemService(NotificationManager::class.java)?.notify(ID_ALERT, note)
    }

    override fun onPartialResult(hypothesis: String?) {
        // Só a frase completa conta, para disparar menos à toa.
    }

    override fun onResult(hypothesis: String?) {
        heard(hypothesis)
    }

    override fun onFinalResult(hypothesis: String?) {
        heard(hypothesis)
    }

    override fun onError(exception: Exception?) {
        stopRecognizer()
        main.postDelayed({ startRecognizer() }, 3_000)
    }

    override fun onTimeout() {
        stopRecognizer()
        startRecognizer()
    }
}

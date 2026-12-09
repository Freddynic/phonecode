package com.phonecode.app

import android.content.Context
import android.speech.tts.TextToSpeech
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import java.util.Locale

/** Lê as respostas do agente em voz alta com a voz do próprio Android (Assist). */
object Speaker {
    private const val PREFS = "phonecode_settings"
    private const val KEY = "read_aloud"

    var enabled by mutableStateOf(false)
        private set

    private var tts: TextToSpeech? = null
    private var ready = false
    private var pending: String? = null

    fun load(context: Context) {
        enabled = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(KEY, false)
        if (enabled) prepare(context)
    }

    fun setEnabled(context: Context, value: Boolean) {
        enabled = value
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putBoolean(KEY, value).apply()
        if (value) {
            prepare(context)
            speak(tr("Pronto. As respostas serão lidas em voz alta."))
        } else {
            stop()
        }
    }

    private fun prepare(context: Context) {
        if (tts != null) return
        tts = TextToSpeech(context.applicationContext) { status ->
            ready = status == TextToSpeech.SUCCESS
            if (ready) {
                tts?.language = if (I18n.language() == "pt") Locale("pt", "BR") else Locale.getDefault()
                pending?.let { speak(it) }
                pending = null
            }
        }
    }

    /** Fala o texto (troca o que estiver sendo lido). */
    fun speak(text: String) {
        val clean = forSpeech(text)
        if (clean.isBlank()) return
        val engine = tts
        if (engine == null || !ready) {
            pending = clean
            return
        }
        // O Android limita o tamanho de cada fala; textos longos vão em partes.
        clean.chunked(3500).forEachIndexed { index, part ->
            engine.speak(part, if (index == 0) TextToSpeech.QUEUE_FLUSH else TextToSpeech.QUEUE_ADD, null, "phonecode-$index")
        }
    }

    fun stop() {
        pending = null
        tts?.stop()
    }

    /** Tira as marcas de formatação para a leitura ficar natural. */
    fun forSpeech(text: String): String = text
        .replace(Regex("```[\\s\\S]*?(```|$)"), " Há um trecho de código na tela. ")
        .replace(Regex("\\[([^\\]]+)]\\([^)]*\\)"), "$1")
        .replace(Regex("[*_`#>]+"), "")
        .replace(Regex("https?://\\S+"), "um link")
        .replace(Regex("\\s+"), " ")
        .trim()
}

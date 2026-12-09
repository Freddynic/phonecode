package com.phonecode.app

import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.TextUnit
import androidx.compose.ui.unit.dp

/** Botão desenhado com símbolo: o TalkBack fala [label] em vez do símbolo. */
fun Modifier.a11yButton(label: String): Modifier = this.semantics {
    contentDescription = label
    role = Role.Button
}

/** Só enfeite: o TalkBack pula. */
fun Modifier.decorative(): Modifier = this.clearAndSetSemantics {}

/** Tamanho fixo para símbolos dentro de botões de tamanho fixo (não cresce com a letra, para não estourar o botão). */
@Composable
fun fixedSp(value: Int): TextUnit = with(LocalDensity.current) { value.dp.toSp() }

/** Tamanho do texto escolhido no app; soma-se ao tamanho de letra do Android. */
object TextSize {
    val options = listOf(1f to "Normal", 1.15f to "Grande", 1.3f to "Maior", 1.5f to "Enorme")
    private const val PREFS = "phonecode_settings"
    private const val KEY = "text_scale"

    var scale by mutableFloatStateOf(1f)
        private set

    fun load(context: Context) {
        scale = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getFloat(KEY, 1f).coerceIn(0.8f, 2f)
    }

    fun set(context: Context, value: Float) {
        scale = value
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putFloat(KEY, value).apply()
    }
}

/** Traduz uma frase do app (veja I18n.java). */
fun tr(pt: String): String = I18n.t(pt)

/** Traduz uma frase com {0}, {1}… e troca pelos valores. */
fun trf(pt: String, vararg args: Any?): String = I18n.f(pt, *args)

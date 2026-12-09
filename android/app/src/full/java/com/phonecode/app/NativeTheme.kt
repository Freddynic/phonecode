package com.phonecode.app

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.StartOffset
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.Density
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import kotlin.math.cos
import kotlin.math.sin

object Palette {
    val Background = Color(0xFF0B0E16)
    val Surface = Color(0xFF161B28)
    val SurfaceHigh = Color(0xFF1F2638)
    val Primary = Color(0xFF5B7CFF)
    val PrimaryDeep = Color(0xFF7A4DFF)
    val Accent = Color(0xFF36D6C4)
    val Text = Color(0xFFEDF0F7)
    val Muted = Color(0xFFA6B1C8)
    val Good = Color(0xFF58E0A0)
    val Warn = Color(0xFFFFC857)
    val Bad = Color(0xFFFF8A8A)
    val UserBubble = Brush.linearGradient(listOf(Color(0xFF4F6FF5), Color(0xFF7A4DFF)))
}

@Composable
fun PhoneCodeTheme(content: @Composable () -> Unit) {
    val density = LocalDensity.current
    // Letra do Android × tamanho escolhido no app (Ajustes → Tamanho do texto).
    CompositionLocalProvider(LocalDensity provides Density(density.density, density.fontScale * TextSize.scale)) {
        PhoneCodeMaterial(content)
    }
}

@Composable
private fun PhoneCodeMaterial(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = darkColorScheme(
            primary = Palette.Primary,
            secondary = Palette.Accent,
            background = Palette.Background,
            surface = Palette.Surface,
            onPrimary = Color.White,
            onBackground = Palette.Text,
            onSurface = Palette.Text,
            error = Palette.Bad,
        ),
        content = content,
    )
}

/** Fundo com luzes coloridas que se movem devagar (é o que mais gasta bateria; vale pelo visual). */
@Composable
fun AuroraBackground(modifier: Modifier = Modifier, working: Boolean = false) {
    val transition = rememberInfiniteTransition(label = "aurora")
    val speed = if (working) 9000 else 20000
    val t by transition.animateFloat(
        initialValue = 0f,
        targetValue = (2 * Math.PI).toFloat(),
        animationSpec = infiniteRepeatable(tween(speed, easing = LinearEasing), RepeatMode.Restart),
        label = "aurora-t",
    )
    Canvas(modifier = modifier.fillMaxSize().background(Palette.Background)) {
        val w = size.width
        val h = size.height
        fun blob(color: Color, cx: Float, cy: Float, radius: Float, alpha: Float) {
            drawCircle(
                brush = Brush.radialGradient(
                    colors = listOf(color.copy(alpha = alpha), Color.Transparent),
                    center = Offset(cx, cy),
                    radius = radius,
                ),
                radius = radius,
                center = Offset(cx, cy),
            )
        }
        blob(Palette.PrimaryDeep, w * (0.2f + 0.15f * cos(t)), h * (0.15f + 0.08f * sin(t)), w * 0.9f, 0.30f)
        blob(Palette.Primary, w * (0.85f + 0.1f * sin(t * 1.3f)), h * (0.45f + 0.1f * cos(t * 0.8f)), w * 0.8f, 0.22f)
        blob(Palette.Accent, w * (0.3f + 0.2f * sin(t * 0.7f)), h * (0.95f + 0.05f * cos(t)), w * 0.9f, if (working) 0.22f else 0.14f)
    }
}

/** Três pontinhos que pulam em sequência (o Codex está pensando). */
@Composable
fun TypingDots(modifier: Modifier = Modifier, color: Color = Palette.Muted) {
    val transition = rememberInfiniteTransition(label = "dots")
    Row(modifier, horizontalArrangement = Arrangement.spacedBy(5.dp), verticalAlignment = Alignment.CenterVertically) {
        for (i in 0 until 3) {
            val lift by transition.animateFloat(
                initialValue = 0f,
                targetValue = -6f,
                animationSpec = infiniteRepeatable(
                    tween(420), RepeatMode.Reverse, initialStartOffset = StartOffset(i * 140)
                ),
                label = "dot-$i",
            )
            Box(
                Modifier
                    .offset(y = lift.dp)
                    .size(7.dp)
                    .clip(CircleShape)
                    .background(color)
            )
        }
    }
}

/** Bolinha que pulsa: verde = conectado, amarelo = trabalhando, vermelho = sem conexão. */
@Composable
fun PulseDot(color: Color, pulsing: Boolean, modifier: Modifier = Modifier) {
    val transition = rememberInfiniteTransition(label = "pulse")
    val scale by transition.animateFloat(
        initialValue = 1f,
        targetValue = if (pulsing) 2.2f else 1f,
        animationSpec = infiniteRepeatable(tween(900), RepeatMode.Restart),
        label = "pulse-scale",
    )
    val fade by transition.animateFloat(
        initialValue = 0.6f,
        targetValue = if (pulsing) 0f else 0.6f,
        animationSpec = infiniteRepeatable(tween(900), RepeatMode.Restart),
        label = "pulse-fade",
    )
    Box(modifier.size(18.dp), contentAlignment = Alignment.Center) {
        Box(
            Modifier
                .size((8 * scale).dp)
                .alpha(fade)
                .clip(CircleShape)
                .background(color)
        )
        Box(
            Modifier
                .size(8.dp)
                .clip(CircleShape)
                .background(color)
        )
    }
}

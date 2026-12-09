package com.phonecode.app

import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TextField
import androidx.compose.material3.TextFieldDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.input.pointer.positionChange
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch
import kotlin.math.abs
import kotlin.math.min

/** Celular como touchpad e teclado do computador. */
@Composable
fun TouchpadScreen(vm: ChatViewModel, state: ChatUiState, onBack: () -> Unit) {
    LaunchedEffect(Unit) { vm.loadRemote() }
    LaunchedEffect(Unit) { vm.remoteLoop() }
    val remote = state.remote

    Box(Modifier.fillMaxSize()) {
        AuroraBackground()
        Column(
            Modifier
                .fillMaxSize()
                .statusBarsPadding()
                .navigationBarsPadding()
                .imePadding()
                .padding(horizontal = 14.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = onBack, modifier = Modifier.a11yButton(tr("Voltar"))) { Text(tr("← Voltar"), fontSize = 16.sp) }
                Spacer(Modifier.weight(1f))
                Text(tr("Mouse e teclado"), color = Palette.Text, fontSize = 18.sp, fontWeight = FontWeight.SemiBold)
                Spacer(Modifier.weight(1f))
                if (remote.enabled) {
                    TextButton(onClick = { vm.setRemoteEnabled(false) }) { Text(tr("Desligar"), fontSize = 13.sp) }
                }
            }
            when {
                !remote.loaded -> Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) { TypingDots() }
                !remote.enabled -> EnableCard(remote, onEnable = { vm.setRemoteEnabled(true) }, modifier = Modifier.weight(1f))
                else -> {
                    if (remote.error != null) {
                        Text(remote.error, color = Palette.Bad, fontSize = 13.sp)
                    }
                    Pad(vm, Modifier.weight(1f))
                    Controls(vm)
                }
            }
        }
    }
}

@Composable
private fun EnableCard(remote: RemoteUi, onEnable: () -> Unit, modifier: Modifier) {
    Column(
        modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(20.dp))
            .background(Palette.Surface.copy(alpha = 0.9f))
            .padding(18.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(tr("Controlar o computador pelo celular"), color = Palette.Text, fontSize = 20.sp, fontWeight = FontWeight.Bold)
        Text(
            tr("O celular vira o mouse e o teclado do PC: arraste para mover, toque para clicar, use dois dedos para rolar ou para o clique direito. Também tem play/pausa e volume."),
            color = Palette.Muted, fontSize = 14.sp, lineHeight = 20.sp,
        )
        Text(
            tr("Só este celular pareado pode controlar. Fica desligado até você ligar, e dá para desligar a qualquer momento."),
            color = Palette.Muted, fontSize = 13.sp, lineHeight = 19.sp,
        )
        if (!remote.available && remote.message != null) {
            Text(remote.message, color = Palette.Warn, fontSize = 13.sp, lineHeight = 19.sp)
        }
        if (remote.error != null) Text(remote.error, color = Palette.Bad, fontSize = 13.sp)
        Button(
            onClick = onEnable,
            enabled = remote.available,
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(14.dp),
            contentPadding = PaddingValues(vertical = 14.dp),
        ) { Text(tr("Ligar o controle do mouse"), fontSize = 16.sp) }
    }
}

@Composable
private fun Pad(vm: ChatViewModel, modifier: Modifier) {
    val haptics = LocalHapticFeedback.current
    val scope = rememberCoroutineScope()
    val ripple = remember { Animatable(1f) }
    var ripplePos by remember { mutableStateOf(Offset.Zero) }
    var rippleColor by remember { mutableStateOf(Palette.Accent) }

    fun flash(at: Offset, color: Color) {
        ripplePos = at
        rippleColor = color
        scope.launch {
            ripple.snapTo(0f)
            ripple.animateTo(1f, tween(450))
        }
    }

    Box(
        modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(24.dp))
            .background(Palette.Surface.copy(alpha = 0.85f))
            .border(BorderStroke(1.dp, Color(0xFF2B3550)), RoundedCornerShape(24.dp))
            .semantics {
                contentDescription = tr("Área do touchpad: arraste para mover o mouse e toque para clicar. Com o TalkBack ligado, use os botões abaixo.")
            }
            .pointerInput(Unit) {
                awaitEachGesture {
                    val first = awaitFirstDown(requireUnconsumed = false)
                    val start = first.uptimeMillis
                    var end = start
                    var fingers = 1
                    var travel = 0f
                    while (true) {
                        val event = awaitPointerEvent()
                        val pressed = event.changes.filter { it.pressed }
                        if (pressed.isEmpty()) {
                            end = event.changes.maxOf { it.uptimeMillis }
                            break
                        }
                        fingers = maxOf(fingers, pressed.size)
                        if (pressed.size == 1 && fingers == 1) {
                            val delta = pressed[0].positionChange()
                            val distance = delta.getDistance()
                            travel += distance
                            // Aceleração: movimento rápido anda mais longe.
                            val gain = 1.2f + min(distance / 10f, 2.2f)
                            vm.remoteMove(delta.x * gain, delta.y * gain)
                        } else if (pressed.size >= 2) {
                            val dy = pressed.map { it.positionChange().y }.average().toFloat()
                            travel += abs(dy)
                            vm.remoteScroll(-dy)
                        }
                        event.changes.forEach { it.consume() }
                    }
                    if (travel < 24f && end - start < 350) {
                        haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                        if (fingers >= 2) {
                            vm.remoteClick("right")
                            flash(first.position, Palette.Warn)
                        } else {
                            vm.remoteClick("left")
                            flash(first.position, Palette.Accent)
                        }
                    }
                }
            },
        contentAlignment = Alignment.Center,
    ) {
        Text(
            tr("Arraste para mover\nToque para clicar · dois dedos: rolar ou clique direito"),
            color = Palette.Muted.copy(alpha = 0.6f),
            fontSize = 13.sp,
            lineHeight = 19.sp,
        )
        Canvas(Modifier.fillMaxSize()) {
            val t = ripple.value
            if (t < 1f) {
                drawCircle(
                    color = rippleColor.copy(alpha = (1f - t) * 0.5f),
                    radius = 24.dp.toPx() + 70.dp.toPx() * t,
                    center = ripplePos,
                )
            }
        }
    }
}

@Composable
private fun KeyChip(label: String, spoken: String = label, onClick: () -> Unit) {
    Text(
        label,
        color = Palette.Text,
        fontSize = 15.sp,
        modifier = Modifier
            .clip(RoundedCornerShape(12.dp))
            .background(Palette.SurfaceHigh)
            .a11yButton(spoken)
            .clickable(onClick = onClick)
            .padding(horizontal = 14.dp, vertical = 10.dp),
    )
}

@Composable
private fun Controls(vm: ChatViewModel) {
    var text by remember { mutableStateOf("") }
    var holding by remember { mutableStateOf(false) }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = { vm.remoteClick("left") }, modifier = Modifier.weight(1f), shape = RoundedCornerShape(14.dp)) {
                Text(tr("Clique"))
            }
            OutlinedButton(
                onClick = {
                    holding = !holding
                    vm.remoteEvent(org.json.JSONObject().put("t", "button").put("b", "left").put("down", holding))
                },
                modifier = Modifier.weight(1f),
                shape = RoundedCornerShape(14.dp),
            ) { Text(if (holding) tr("Soltar") else tr("Segurar")) }
            OutlinedButton(onClick = { vm.remoteClick("right") }, modifier = Modifier.weight(1f), shape = RoundedCornerShape(14.dp)) {
                Text(tr("Direito"))
            }
        }
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            KeyChip("⏯", "Tocar ou pausar") { vm.remoteKey("PlayPause") }
            KeyChip("🔉", "Diminuir o volume") { vm.remoteKey("VolumeDown") }
            KeyChip("🔊", "Aumentar o volume") { vm.remoteKey("VolumeUp") }
            KeyChip("🔇", "Sem som") { vm.remoteKey("Mute") }
            KeyChip("⏮", "Anterior") { vm.remoteKey("Previous") }
            KeyChip("⏭", "Próximo") { vm.remoteKey("Next") }
            KeyChip("Tela cheia") { vm.remoteKey("F11") }
        }
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            KeyChip("Esc") { vm.remoteKey("Esc") }
            KeyChip("⏎", "Enter") { vm.remoteKey("Enter") }
            KeyChip("⌫", "Apagar") { vm.remoteKey("Backspace") }
            KeyChip("Tab") { vm.remoteKey("Tab") }
            KeyChip("Espaço") { vm.remoteKey("Space") }
            KeyChip("←", "Seta para a esquerda") { vm.remoteKey("Left") }
            KeyChip("↑", "Seta para cima") { vm.remoteKey("Up") }
            KeyChip("↓", "Seta para baixo") { vm.remoteKey("Down") }
            KeyChip("→", "Seta para a direita") { vm.remoteKey("Right") }
        }
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            TextField(
                value = text,
                onValueChange = { text = it },
                modifier = Modifier
                    .weight(1f)
                    .clip(RoundedCornerShape(18.dp)),
                placeholder = { Text(tr("Digitar no computador…"), color = Palette.Muted) },
                singleLine = true,
                colors = TextFieldDefaults.colors(
                    focusedContainerColor = Palette.Surface,
                    unfocusedContainerColor = Palette.Surface,
                    focusedIndicatorColor = Color.Transparent,
                    unfocusedIndicatorColor = Color.Transparent,
                    focusedTextColor = Palette.Text,
                    unfocusedTextColor = Palette.Text,
                ),
            )
            Button(
                onClick = {
                    vm.remoteText(text)
                    text = ""
                },
                enabled = text.isNotEmpty(),
                shape = RoundedCornerShape(14.dp),
            ) { Text(tr("Digitar")) }
        }
        Spacer(Modifier.height(2.dp))
    }
}

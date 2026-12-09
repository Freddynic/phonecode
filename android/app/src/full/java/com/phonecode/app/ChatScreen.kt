package com.phonecode.app

import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.scaleIn
import androidx.compose.animation.scaleOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.animateScrollBy
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsPressedAsState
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
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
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
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

private val SUGGESTIONS = listOf(
    tr("Resuma o que há nesta pasta"),
    tr("Crie um arquivo notas.txt com uma lista de tarefas"),
    tr("Explique este projeto como se eu fosse iniciante"),
)

@Composable
fun ChatScreen(
    vm: ChatViewModel,
    state: ChatUiState,
    micAvailable: Boolean,
    voiceText: String?,
    onVoiceConsumed: () -> Unit,
    onMic: () -> Unit,
    onOpenSettings: () -> Unit,
    onScan: () -> Unit,
    onOpenTouchpad: () -> Unit = {},
) {
    val haptics = LocalHapticFeedback.current
    var draft by rememberSaveable { mutableStateOf("") }
    var pendingRestore by remember { mutableStateOf<String?>(null) }

    LaunchedEffect(state.failedDraft) {
        val failed = state.failedDraft
        if (failed != null) {
            if (draft.isBlank()) draft = failed else pendingRestore = failed
            vm.consumeFailedDraft()
        }
    }
    LaunchedEffect(voiceText) {
        if (voiceText != null) {
            draft = (draft.trim() + " " + voiceText.trim()).trim()
            onVoiceConsumed()
        }
    }

    Box(Modifier.fillMaxSize()) {
        AuroraBackground(working = state.sending)
        Column(
            Modifier
                .fillMaxSize()
                .statusBarsPadding()
                .navigationBarsPadding()
                .imePadding()
        ) {
            Header(state, onOpenSettings, onOpenTouchpad)
            Box(Modifier.weight(1f).fillMaxWidth()) {
                when (state.phase) {
                    Phase.Loading -> CenterMessage(
                        title = tr("Conectando ao computador…"),
                        text = tr("Isso leva só um instante."),
                        working = true,
                    )
                    Phase.Offline -> CenterMessage(
                        title = tr("Sem conexão com o computador"),
                        text = state.notice ?: tr("Confira se o PhoneCóde está aberto e se o celular está no mesmo Wi-Fi."),
                        actionLabel = tr("Tentar de novo"),
                        onAction = { vm.refresh() },
                        secondLabel = tr("Escanear QR do computador"),
                        onSecond = onScan,
                    )
                    Phase.NeedsPairing -> CenterMessage(
                        title = tr("Conectar ao computador"),
                        text = state.notice ?: tr("Abra o PhoneCóde no computador e escaneie o QR Code que aparece na tela."),
                        actionLabel = tr("Escanear QR do computador"),
                        onAction = onScan,
                    )
                    Phase.Ready -> Conversation(
                        state = state,
                        pendingRestore = pendingRestore,
                        draftIsBlank = draft.isBlank(),
                        onRestore = {
                            pendingRestore?.let { draft = it }
                            pendingRestore = null
                        },
                        onSuggestion = { draft = it },
                        onRetry = { vm.refresh() },
                        onDismissNotice = { vm.dismissNotice() },
                    )
                }
            }
            ApprovalsPanel(state.approvals) { id, allow ->
                haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                vm.decide(id, allow)
            }
            if (state.phase == Phase.Ready) {
                Composer(
                    text = draft,
                    onText = { draft = it },
                    sending = state.sending,
                    enabled = state.codexAvailable,
                    agentName = state.agentName,
                    micAvailable = micAvailable,
                    onMic = onMic,
                    onSend = {
                        if (!state.sending && state.codexAvailable && draft.isNotBlank()) {
                            haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                            vm.send(draft)
                            draft = ""
                            pendingRestore = null
                        }
                    },
                )
            }
        }
    }
}

@Composable
private fun Header(state: ChatUiState, onOpenSettings: () -> Unit, onOpenTouchpad: () -> Unit) {
    val dotColor = when {
        state.phase == Phase.Offline || state.phase == Phase.NeedsPairing -> Palette.Bad
        state.sending -> Palette.Warn
        else -> Palette.Good
    }
    val folder = state.workspace.trimEnd('/').substringAfterLast('/').ifEmpty { tr("sem pasta") }
    Row(
        Modifier
            .fillMaxWidth()
            .padding(horizontal = 18.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f)) {
            Text("PhoneCóde", color = Palette.Text, fontSize = 22.sp, fontWeight = FontWeight.Bold)
            Row(verticalAlignment = Alignment.CenterVertically) {
                PulseDot(dotColor, pulsing = state.sending)
                AnimatedContent(
                    targetState = if (state.sending) state.status.ifEmpty { "Trabalhando…" } else trf("Pasta: {0}", folder),
                    transitionSpec = { fadeIn(tween(250)) togetherWith fadeOut(tween(150)) },
                    label = "subtitle",
                ) { text ->
                    Text(
                        text,
                        color = Palette.Muted,
                        fontSize = 13.sp,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                    )
                }
            }
        }
        if (state.phase == Phase.Ready) {
            Box(
                Modifier
                    .size(44.dp)
                    .clip(CircleShape)
                    .background(Palette.Surface.copy(alpha = 0.8f))
                    .a11yButton(tr("Mouse e teclado do computador"))
                    .clickable(onClick = onOpenTouchpad),
                contentAlignment = Alignment.Center,
            ) {
                Text("🖱", color = Palette.Text, fontSize = fixedSp(20), modifier = Modifier.decorative())
            }
            Spacer(Modifier.size(8.dp))
        }
        Box(
            Modifier
                .size(44.dp)
                .clip(CircleShape)
                .background(Palette.Surface.copy(alpha = 0.8f))
                .a11yButton(tr("Ajustes"))
                .clickable(onClick = onOpenSettings),
            contentAlignment = Alignment.Center,
        ) {
            Text("⚙", color = Palette.Text, fontSize = fixedSp(20), modifier = Modifier.decorative())
        }
    }
}

@Composable
private fun Orb(size: Int = 96) {
    val transition = rememberInfiniteTransition(label = "orb")
    val breathe by transition.animateFloat(
        initialValue = 0.92f,
        targetValue = 1.08f,
        animationSpec = infiniteRepeatable(tween(1800), RepeatMode.Reverse),
        label = "orb-breathe",
    )
    Box(
        Modifier
            .size(size.dp)
            .scale(breathe)
            .clip(CircleShape)
            .background(Brush.radialGradient(listOf(Palette.Accent, Palette.Primary, Palette.PrimaryDeep)))
    )
}

@Composable
private fun CenterMessage(
    title: String,
    text: String,
    working: Boolean = false,
    actionLabel: String? = null,
    onAction: () -> Unit = {},
    secondLabel: String? = null,
    onSecond: () -> Unit = {},
) {
    Column(
        Modifier
            .fillMaxSize()
            .padding(28.dp),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Orb()
        Spacer(Modifier.height(24.dp))
        Text(title, color = Palette.Text, fontSize = 22.sp, fontWeight = FontWeight.Bold)
        Spacer(Modifier.height(8.dp))
        Text(text, color = Palette.Muted, fontSize = 15.sp, lineHeight = 22.sp)
        if (working) {
            Spacer(Modifier.height(20.dp))
            TypingDots()
        }
        if (actionLabel != null) {
            Spacer(Modifier.height(22.dp))
            Button(
                onClick = onAction,
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(16.dp),
                contentPadding = PaddingValues(vertical = 14.dp),
            ) { Text(actionLabel, fontSize = 16.sp) }
        }
        if (secondLabel != null) {
            Spacer(Modifier.height(10.dp))
            OutlinedButton(
                onClick = onSecond,
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(16.dp),
                contentPadding = PaddingValues(vertical = 14.dp),
            ) { Text(secondLabel, fontSize = 16.sp) }
        }
    }
}

@Composable
private fun Conversation(
    state: ChatUiState,
    pendingRestore: String?,
    draftIsBlank: Boolean,
    onRestore: () -> Unit,
    onSuggestion: (String) -> Unit,
    onRetry: () -> Unit,
    onDismissNotice: () -> Unit,
) {
    val listState = rememberLazyListState()
    val last = state.messages.lastOrNull()
    val scrollKey = state.messages.size * 100000 + ((last?.text?.length ?: 0) / 24) +
        (if (state.failure != null) 1 else 0) + state.metrics.size

    LaunchedEffect(scrollKey) {
        listState.animateScrollBy(100_000f)
    }

    Box(Modifier.fillMaxSize()) {
        if (state.messages.isEmpty() && !state.sending) {
            EmptyState(state, onSuggestion)
        } else {
            LazyColumn(
                state = listState,
                modifier = Modifier.fillMaxSize(),
                contentPadding = PaddingValues(horizontal = 14.dp, vertical = 10.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                items(state.messages, key = { it.id }) { message ->
                    Entrance(message.id, message.fresh) {
                        Bubble(message, if (message.streaming) state.status else "", state.agentName)
                    }
                }
                val failure = state.failure
                if (failure != null) {
                    item(key = "failure") {
                        Entrance("failure", true) {
                            FailureCard(failure, pendingRestore != null && draftIsBlank, onRestore)
                        }
                    }
                }
            }
        }
        Column(Modifier.align(Alignment.TopCenter).padding(horizontal = 14.dp, vertical = 6.dp)) {
            AnimatedVisibility(
                visible = state.notice != null,
                enter = slideInVertically { -it } + fadeIn(),
                exit = slideOutVertically { -it } + fadeOut(),
            ) {
                Row(
                    Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(14.dp))
                        .background(Color(0xFF3A2A12))
                        .border(BorderStroke(1.dp, Palette.Warn.copy(alpha = 0.5f)), RoundedCornerShape(14.dp))
                        .padding(start = 14.dp, top = 4.dp, bottom = 4.dp, end = 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(state.notice ?: "", color = Palette.Text, fontSize = 13.sp, modifier = Modifier.weight(1f))
                    TextButton(onClick = onRetry) { Text(tr("Tentar de novo"), fontSize = 13.sp) }
                    TextButton(onClick = onDismissNotice) { Text("✕", fontSize = 14.sp) }
                }
            }
            if (!state.codexAvailable) {
                Spacer(Modifier.height(8.dp))
                Text(
                    state.codexMessage ?: trf("O {0} não está disponível neste computador.", state.agentName),
                    color = Palette.Bad,
                    fontSize = 13.sp,
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(14.dp))
                        .background(Color(0xFF3A1A1A))
                        .padding(12.dp),
                )
            }
        }
    }
}

@Composable
private fun EmptyState(state: ChatUiState, onSuggestion: (String) -> Unit) {
    Column(
        Modifier
            .fillMaxSize()
            .padding(24.dp),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Orb(110)
        Spacer(Modifier.height(22.dp))
        Text(tr("O que vamos fazer?"), color = Palette.Text, fontSize = 24.sp, fontWeight = FontWeight.Bold)
        Spacer(Modifier.height(6.dp))
        Text(
            trf("O {0} trabalha no seu computador, na pasta {1}.", state.agentName, state.workspace.trimEnd('/').substringAfterLast('/').ifEmpty { tr("escolhida") }),
            color = Palette.Muted,
            fontSize = 14.sp,
            lineHeight = 20.sp,
        )
        Spacer(Modifier.height(22.dp))
        SUGGESTIONS.forEach { suggestion ->
            Text(
                suggestion,
                color = Palette.Text,
                fontSize = 14.sp,
                modifier = Modifier
                    .padding(vertical = 4.dp)
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(14.dp))
                    .background(Palette.Surface.copy(alpha = 0.85f))
                    .border(BorderStroke(1.dp, Color(0xFF2B3550)), RoundedCornerShape(14.dp))
                    .clickable(role = Role.Button) { onSuggestion(suggestion) }
                    .padding(horizontal = 16.dp, vertical = 12.dp),
            )
        }
    }
}

/** Faz a mensagem nova entrar deslizando e crescendo; as antigas aparecem direto. */
@Composable
private fun Entrance(key: String, fresh: Boolean, content: @Composable () -> Unit) {
    var shown by rememberSaveable(key) { mutableStateOf(!fresh) }
    LaunchedEffect(key) { shown = true }
    AnimatedVisibility(
        visible = shown,
        enter = fadeIn(tween(320)) +
            slideInVertically(spring(dampingRatio = Spring.DampingRatioLowBouncy, stiffness = Spring.StiffnessMediumLow)) { it / 2 } +
            scaleIn(tween(320), initialScale = 0.88f),
    ) { content() }
}

@Composable
private fun Bubble(message: ChatMessage, liveStatus: String, agentName: String) {
    val isUser = message.role == "user"
    Row(
        Modifier.fillMaxWidth(),
        horizontalArrangement = if (isUser) Arrangement.End else Arrangement.Start,
    ) {
        if (isUser) {
            Box(
                Modifier
                    .semantics(mergeDescendants = true) { contentDescription = "Você:" }
                    .widthIn(max = 320.dp)
                    .clip(RoundedCornerShape(20.dp, 20.dp, 6.dp, 20.dp))
                    .background(Palette.UserBubble)
                    .padding(horizontal = 16.dp, vertical = 12.dp)
            ) {
                SelectionContainer {
                    Text(message.text, color = Color.White, fontSize = 16.sp, lineHeight = 23.sp)
                }
            }
        } else {
            Column(
                Modifier
                    .semantics(mergeDescendants = true) {}
                    .fillMaxWidth(0.94f)
                    .clip(RoundedCornerShape(20.dp, 20.dp, 20.dp, 6.dp))
                    .background(Palette.Surface.copy(alpha = 0.92f))
                    .border(BorderStroke(1.dp, Color(0xFF2B3550)), RoundedCornerShape(20.dp, 20.dp, 20.dp, 6.dp))
                    .padding(horizontal = 16.dp, vertical = 12.dp)
            ) {
                Text(agentName, color = Palette.Accent, fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
                Spacer(Modifier.height(6.dp))
                if (message.text.isEmpty() && message.streaming) {
                    TypingDots(
                        Modifier
                            .padding(vertical = 8.dp)
                            .semantics { contentDescription = trf("{0} está pensando", agentName) }
                    )
                    if (liveStatus.isNotEmpty()) {
                        Text(liveStatus, color = Palette.Muted, fontSize = 12.sp)
                    }
                } else {
                    SelectionContainer { RichText(message.text) }
                    if (message.streaming) Box(Modifier.decorative()) { StreamingBar() }
                    if (message.partial) {
                        Spacer(Modifier.height(6.dp))
                        Text(tr("Resposta parcial: a transmissão foi interrompida."), color = Palette.Warn, fontSize = 12.sp)
                    }
                }
            }
        }
    }
}

/** Barrinha que corre enquanto o Codex ainda está escrevendo. */
@Composable
private fun StreamingBar() {
    val transition = rememberInfiniteTransition(label = "stream-bar")
    val progress by transition.animateFloat(
        initialValue = 0f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(tween(1100, easing = LinearEasing), RepeatMode.Restart),
        label = "stream-bar-progress",
    )
    Spacer(Modifier.height(10.dp))
    Canvas(
        Modifier
            .fillMaxWidth()
            .height(3.dp)
            .clip(CircleShape)
            .background(Color(0xFF232B40))
    ) {
        val segment = size.width * 0.3f
        val x = (size.width + segment) * progress - segment
        drawRect(
            brush = Brush.horizontalGradient(listOf(Palette.Accent, Palette.Primary), startX = x, endX = x + segment),
            topLeft = Offset(x, 0f),
            size = Size(segment, size.height),
        )
    }
}

@Composable
private fun FailureCard(failure: Failure, canRestore: Boolean, onRestore: () -> Unit) {
    Column(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(16.dp))
            .background(Color(0xFF3A1A1F))
            .border(BorderStroke(1.dp, Palette.Bad.copy(alpha = 0.5f)), RoundedCornerShape(16.dp))
            .padding(14.dp)
    ) {
        Text(
            failure.message,
            color = Palette.Text,
            fontSize = 14.sp,
            lineHeight = 20.sp,
            modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
        )
        Spacer(Modifier.height(8.dp))
        Text(tr("Detalhe técnico:"), color = Palette.Muted, fontSize = 12.sp)
        SelectionContainer {
            Text(failure.detail, color = Palette.Bad, fontSize = 12.sp, fontFamily = FontFamily.Monospace)
        }
        if (canRestore) {
            TextButton(onClick = onRestore) { Text(tr("Restaurar instrução no campo")) }
        }
    }
}

@Composable
private fun ApprovalsPanel(approvals: List<ApprovalItem>, onDecide: (String, Boolean) -> Unit) {
    AnimatedVisibility(
        visible = approvals.isNotEmpty(),
        enter = slideInVertically(spring(dampingRatio = Spring.DampingRatioMediumBouncy)) { it } + fadeIn(),
        exit = slideOutVertically { it } + fadeOut(),
    ) {
        val current = approvals.firstOrNull()
        if (current != null) {
            Column(
                Modifier
                    .padding(horizontal = 14.dp, vertical = 6.dp)
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(20.dp))
                    .background(Color(0xFF1C2236))
                    .border(BorderStroke(1.dp, Palette.Warn.copy(alpha = 0.6f)), RoundedCornerShape(20.dp))
                    .padding(16.dp)
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    PulseDot(Palette.Warn, pulsing = true)
                    Text(
                        if (approvals.size > 1) trf("Pedido de autorização (+{0})", approvals.size - 1) else tr("Pedido de autorização"),
                        modifier = Modifier.semantics { liveRegion = LiveRegionMode.Assertive },
                        color = Palette.Warn,
                        fontSize = 14.sp,
                        fontWeight = FontWeight.SemiBold,
                    )
                }
                if (current.title.isNotEmpty()) {
                    Spacer(Modifier.height(6.dp))
                    Text(current.title, color = Palette.Text, fontSize = 16.sp, fontWeight = FontWeight.Medium)
                }
                if (current.reason.isNotEmpty()) {
                    Text(current.reason, color = Palette.Muted, fontSize = 13.sp, lineHeight = 19.sp)
                }
                val detail = current.command.ifEmpty { current.target }
                if (detail.isNotEmpty()) {
                    Spacer(Modifier.height(8.dp))
                    Text(
                        detail,
                        color = Color(0xFFD7E0F5),
                        fontFamily = FontFamily.Monospace,
                        fontSize = 12.sp,
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(10.dp))
                            .background(Color(0xFF0A0D14))
                            .horizontalScroll(rememberScrollState())
                            .padding(10.dp),
                    )
                }
                if (current.cwd.isNotEmpty()) {
                    Text(trf("em {0}", current.cwd), color = Palette.Muted, fontSize = 11.sp, modifier = Modifier.padding(top = 4.dp))
                }
                Spacer(Modifier.height(12.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    OutlinedButton(
                        onClick = { onDecide(current.id, false) },
                        modifier = Modifier.weight(1f),
                        shape = RoundedCornerShape(14.dp),
                    ) { Text(tr("Negar")) }
                    Button(
                        onClick = { onDecide(current.id, true) },
                        enabled = current.canAllow,
                        modifier = Modifier.weight(1f),
                        shape = RoundedCornerShape(14.dp),
                        colors = ButtonDefaults.buttonColors(containerColor = Palette.Good, contentColor = Color(0xFF06210F)),
                    ) { Text(tr("Permitir")) }
                }
            }
        }
    }
}

@Composable
private fun Composer(
    text: String,
    onText: (String) -> Unit,
    sending: Boolean,
    enabled: Boolean,
    agentName: String,
    micAvailable: Boolean,
    onMic: () -> Unit,
    onSend: () -> Unit,
) {
    Row(
        Modifier
            .fillMaxWidth()
            .padding(horizontal = 12.dp, vertical = 8.dp),
        verticalAlignment = Alignment.Bottom,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        TextField(
            value = text,
            onValueChange = onText,
            modifier = Modifier
                .weight(1f)
                .clip(RoundedCornerShape(24.dp))
                .border(BorderStroke(1.dp, Color(0xFF2B3550)), RoundedCornerShape(24.dp)),
            placeholder = { Text(trf("Peça algo ao {0}…", agentName), color = Palette.Muted) },
            enabled = enabled,
            maxLines = 6,
            colors = TextFieldDefaults.colors(
                focusedContainerColor = Palette.Surface,
                unfocusedContainerColor = Palette.Surface,
                disabledContainerColor = Palette.Surface,
                focusedIndicatorColor = Color.Transparent,
                unfocusedIndicatorColor = Color.Transparent,
                disabledIndicatorColor = Color.Transparent,
                focusedTextColor = Palette.Text,
                unfocusedTextColor = Palette.Text,
            ),
        )
        val mode = when {
            sending -> "sending"
            text.isBlank() && micAvailable -> "mic"
            else -> "send"
        }
        AnimatedContent(
            targetState = mode,
            transitionSpec = { (fadeIn(tween(180)) + scaleIn(initialScale = 0.6f)) togetherWith (fadeOut(tween(120)) + scaleOut(targetScale = 0.6f)) },
            label = "composer-action",
        ) { current ->
            ActionButton(
                mode = current,
                enabled = enabled && (current != "send" || text.isNotBlank()),
                onClick = if (current == "mic") onMic else onSend,
            )
        }
    }
}

@Composable
private fun ActionButton(mode: String, enabled: Boolean, onClick: () -> Unit) {
    val interaction = remember { MutableInteractionSource() }
    val pressed by interaction.collectIsPressedAsState()
    val scale by animateFloatAsState(
        targetValue = if (pressed) 0.88f else 1f,
        animationSpec = spring(dampingRatio = Spring.DampingRatioMediumBouncy),
        label = "action-scale",
    )
    Box(
        Modifier
            .size(52.dp)
            .scale(scale)
            .clip(CircleShape)
            .background(if (mode == "mic") Brush.linearGradient(listOf(Palette.Surface, Palette.SurfaceHigh)) else Palette.UserBubble)
            .alpha(if (enabled) 1f else 0.45f)
            .a11yButton(
                when (mode) {
                    "sending" -> tr("Enviando")
                    "mic" -> tr("Falar o pedido")
                    else -> tr("Enviar")
                }
            )
            .clickable(interactionSource = interaction, indication = null, enabled = enabled && mode != "sending", onClick = onClick),
        contentAlignment = Alignment.Center,
    ) {
        when (mode) {
            "sending" -> CircularProgressIndicator(color = Color.White, strokeWidth = 3.dp, modifier = Modifier.size(24.dp))
            "mic" -> Text("🎙", fontSize = fixedSp(22), modifier = Modifier.decorative())
            else -> Text("↑", color = Color.White, fontSize = fixedSp(26), fontWeight = FontWeight.Bold, modifier = Modifier.decorative())
        }
    }
}

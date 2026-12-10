package com.phonecode.app

import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

@Composable
fun SettingsScreen(
    vm: ChatViewModel,
    state: ChatUiState,
    onBack: () -> Unit,
    onDisconnected: () -> Unit,
) {
    var browsing by remember { mutableStateOf(false) }
    Box(Modifier.fillMaxSize()) {
        AuroraBackground()
        AnimatedContent(
            targetState = browsing,
            transitionSpec = { fadeIn() togetherWith fadeOut() },
            label = "settings-pane",
        ) { showBrowser ->
            if (showBrowser) {
                FolderBrowser(vm, state, onClose = { browsing = false })
            } else {
                SettingsList(
                    vm = vm,
                    state = state,
                    onBack = onBack,
                    onBrowse = {
                        browsing = true
                        vm.browse(state.workspace.ifEmpty { null })
                    },
                    onDisconnected = onDisconnected,
                )
            }
        }
        val busy = state.busyMessage
        if (busy != null) {
            Box(
                Modifier
                    .fillMaxSize()
                    .background(Color(0xCC000000))
                    .clickable(enabled = true, onClick = {}),
                contentAlignment = Alignment.Center,
            ) {
                Column(horizontalAlignment = Alignment.CenterHorizontally) {
                    TypingDots(color = Color.White)
                    Spacer(Modifier.height(14.dp))
                    Text(busy, color = Color.White, fontSize = 16.sp, modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite })
                }
            }
        }
    }
}

@Composable
private fun Card(title: String, content: @Composable () -> Unit) {
    Column(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(20.dp))
            .background(Palette.Surface.copy(alpha = 0.9f))
            .border(BorderStroke(1.dp, Color(0xFF2B3550)), RoundedCornerShape(20.dp))
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text(title, color = Palette.Text, fontSize = 17.sp, fontWeight = FontWeight.SemiBold)
        content()
    }
}

@Composable
private fun SettingsList(
    vm: ChatViewModel,
    state: ChatUiState,
    onBack: () -> Unit,
    onBrowse: () -> Unit,
    onDisconnected: () -> Unit,
) {
    val context = LocalContext.current
    fun hasPermission() = context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
    var notifications by remember { mutableStateOf(Prefs.notificationsEnabled(context) && hasPermission()) }
    var notifyHint by remember { mutableStateOf<String?>(null) }
    var confirmErase by remember { mutableStateOf(false) }
    var confirmDisconnect by remember { mutableStateOf(false) }

    fun turnOn() {
        Prefs.setNotificationsEnabled(context, true)
        WatchService.start(context)
        notifications = true
        notifyHint = null
    }

    val permissionLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) turnOn() else {
            notifications = false
            notifyHint = tr("O Android bloqueou as notificações do PhoneCóde. Permita em Configurações → Apps → PhoneCóde → Notificações.")
        }
    }

    Column(
        Modifier
            .fillMaxSize()
            .statusBarsPadding()
            .navigationBarsPadding()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            TextButton(onClick = onBack, modifier = Modifier.a11yButton(tr("Voltar"))) { Text(tr("← Voltar"), fontSize = 16.sp) }
            Spacer(Modifier.weight(1f))
        }
        Text(tr("Ajustes"), color = Palette.Text, fontSize = 28.sp, fontWeight = FontWeight.Bold)

        Card(tr("Agente")) {
            Text(
                tr("Quem responde às suas mensagens. A conversa na tela continua; cada agente guarda o próprio contexto."),
                color = Palette.Muted,
                fontSize = 13.sp,
                lineHeight = 19.sp,
            )
            state.agents.forEach { agent ->
                Row(
                    Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(14.dp))
                        .background(if (agent.active) Palette.Primary.copy(alpha = 0.22f) else Palette.SurfaceHigh)
                        .semantics(mergeDescendants = true) { selected = agent.active }
                        .clickable(enabled = !agent.active && !state.sending, role = Role.RadioButton) { vm.selectAgent(agent.id) }
                        .padding(horizontal = 14.dp, vertical = 12.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(Modifier.weight(1f)) {
                        Text(agent.name, color = Palette.Text, fontSize = 16.sp, fontWeight = FontWeight.Medium)
                        if (!agent.available && agent.message != null) {
                            Text(agent.message, color = Palette.Warn, fontSize = 12.sp, lineHeight = 17.sp)
                        }
                    }
                    if (agent.active) Text(tr("em uso"), color = Palette.Good, fontSize = 13.sp)
                }
            }
        }

        Card(tr("Computador")) {
            Text("${vm.host}:${vm.port}", color = Palette.Muted, fontSize = 14.sp, fontFamily = FontFamily.Monospace)
            Text(
                if (state.codexAvailable) trf("{0} disponível", state.agentName) else (state.codexMessage ?: trf("{0} indisponível", state.agentName)),
                color = if (state.codexAvailable) Palette.Good else Palette.Bad,
                fontSize = 14.sp,
            )
        }

        Card(tr("Pasta de trabalho")) {
            Text(
                state.workspace.ifEmpty { "—" },
                color = Palette.Muted,
                fontSize = 13.sp,
                fontFamily = FontFamily.Monospace,
                maxLines = 3,
                overflow = TextOverflow.Ellipsis,
            )
            Text(
                tr("O agente só mexe nos arquivos desta pasta. Trocar a pasta vale na hora e a conversa continua a mesma."),
                color = Palette.Muted,
                fontSize = 13.sp,
                lineHeight = 19.sp,
            )
            AnimatedVisibility(visible = state.settingsError != null, enter = expandVertically() + fadeIn(), exit = shrinkVertically() + fadeOut()) {
                Text(state.settingsError ?: "", color = Palette.Bad, fontSize = 13.sp)
            }
            Button(onClick = onBrowse, modifier = Modifier.fillMaxWidth(), shape = RoundedCornerShape(14.dp), enabled = !state.sending) {
                Text(tr("Trocar pasta"))
            }
            OutlinedButton(
                onClick = { vm.chooseWorkspace(null) },
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(14.dp),
                enabled = !state.sending,
            ) { Text(tr("Usar a pasta padrão")) }
            if (state.sending) {
                Text(tr("Espere a tarefa terminar para trocar de pasta."), color = Palette.Warn, fontSize = 12.sp)
            }
        }

        Card(tr("Avisos no celular")) {
            Row(Modifier.semantics(mergeDescendants = true) {}, verticalAlignment = Alignment.CenterVertically) {
                Text(
                    tr("Avisar quando o agente terminar, pedir autorização ou der erro, mesmo com o app fechado."),
                    color = Palette.Muted,
                    fontSize = 13.sp,
                    lineHeight = 19.sp,
                    modifier = Modifier.weight(1f),
                )
                Spacer(Modifier.padding(4.dp))
                Switch(
                    checked = notifications,
                    onCheckedChange = { wantOn ->
                        if (!wantOn) {
                            Prefs.setNotificationsEnabled(context, false)
                            WatchService.stop(context)
                            notifications = false
                            notifyHint = null
                        } else if (hasPermission()) {
                            turnOn()
                        } else {
                            permissionLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
                        }
                    },
                )
            }
            if (notifyHint != null) Text(notifyHint ?: "", color = Palette.Bad, fontSize = 13.sp)
            if (notifications) {
                Text(
                    tr("Se os avisos atrasarem com a tela apagada, deixe o PhoneCóde sem restrição de bateria."),
                    color = Palette.Muted,
                    fontSize = 12.sp,
                )
                TextButton(onClick = {
                    try {
                        context.startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
                    } catch (e: Exception) {
                        // Alguns aparelhos não têm essa tela.
                    }
                }) { Text(tr("Evitar que o Android pause os avisos")) }
            }
        }

        Card(tr("Conversa e conexão")) {
            OutlinedButton(
                onClick = { confirmErase = true },
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(14.dp),
                enabled = !state.sending,
            ) { Text(tr("Apagar a conversa")) }
            OutlinedButton(
                onClick = { confirmDisconnect = true },
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(14.dp),
            ) { Text(tr("Desconectar este celular")) }
        }

        Card(tr("Atualizar o app")) {
            Text(
                tr("O app confere sozinho de vez em quando. Para procurar agora, toque abaixo."),
                color = Palette.Muted,
                fontSize = 13.sp,
                lineHeight = 19.sp,
            )
            OutlinedButton(
                onClick = { (context as? android.app.Activity)?.let { AppUpdater.check(it, true) } },
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(14.dp),
            ) { Text(tr("Procurar atualização do app")) }
        }

        Card(tr("Atualizar o PhoneCóde do computador")) {
            Text(
                tr("O computador baixa a versão nova do GitHub, instala e fecha o PhoneCóde. Depois é só abrir de novo no computador; a conversa e o pareamento continuam."),
                color = Palette.Muted,
                fontSize = 13.sp,
                lineHeight = 19.sp,
            )
            if (state.update.text.isNotEmpty()) {
                Text(state.update.text, color = if (state.update.canApply) Palette.Good else Palette.Text, fontSize = 13.sp)
            }
            if (state.update.busy) TypingDots(Modifier.padding(vertical = 4.dp))
            OutlinedButton(
                onClick = { vm.checkUpdate() },
                enabled = !state.update.busy,
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(14.dp),
            ) { Text(tr("Procurar atualização")) }
            if (state.update.canApply) {
                Button(
                    onClick = { vm.applyUpdate() },
                    enabled = !state.update.busy && !state.sending,
                    modifier = Modifier.fillMaxWidth(),
                    shape = RoundedCornerShape(14.dp),
                ) { Text(tr("Atualizar agora")) }
            }
        }

        Text(
            "Assist",
            color = Palette.Text,
            fontSize = 22.sp,
            fontWeight = FontWeight.Bold,
            modifier = Modifier.padding(top = 10.dp),
        )
        Card(tr("Acessibilidade")) {
            AssistTitle(tr("Ler as respostas em voz alta"))
            Row(Modifier.semantics(mergeDescendants = true) {}, verticalAlignment = Alignment.CenterVertically) {
                Text(
                    tr("O celular fala a resposta do agente quando ela chega, com a voz do Android. Ajuda quem enxerga pouco."),
                    color = Palette.Muted,
                    fontSize = 13.sp,
                    lineHeight = 19.sp,
                    modifier = Modifier.weight(1f),
                )
                Spacer(Modifier.padding(4.dp))
                Switch(checked = Speaker.enabled, onCheckedChange = { Speaker.setEnabled(context, it) })
            }
            if (Speaker.enabled) {
                TextButton(onClick = { Speaker.stop() }) { Text(tr("Parar a leitura agora")) }
            }
            AssistTitle(tr("Tamanho do texto"))
                Text(
                    tr("Aumenta as letras do app. Soma-se ao tamanho de letra escolhido nas configurações do Android."),
                    color = Palette.Muted,
                    fontSize = 13.sp,
                    lineHeight = 19.sp,
                )
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    TextSize.options.forEach { (value, name) ->
                        val chosen = kotlin.math.abs(TextSize.scale - value) < 0.01f
                        Text(
                            name,
                            color = if (chosen) Color.White else Palette.Text,
                            fontSize = 14.sp,
                            maxLines = 1,
                            modifier = Modifier
                                .weight(1f)
                                .clip(RoundedCornerShape(12.dp))
                                .background(if (chosen) Palette.Primary else Palette.SurfaceHigh)
                                .semantics { selected = chosen }
                                .clickable(role = Role.RadioButton) { TextSize.set(context, value) }
                                .padding(vertical = 10.dp),
                            textAlign = androidx.compose.ui.text.style.TextAlign.Center,
                        )
                    }
                }
            HeyPhoneBlock()
        }

        Text(
            trf("PhoneCode {0}", BuildConfigVersion.name(context)),
            color = Palette.Muted,
            fontSize = 12.sp,
            modifier = Modifier.padding(bottom = 24.dp),
        )
    }

    if (confirmErase) {
        AlertDialog(
            onDismissRequest = { confirmErase = false },
            title = { Text(tr("Apagar a conversa?")) },
            text = { Text(tr("A conversa desta pasta será apagada no computador e todos os celulares pareados serão desconectados. Você precisará escanear o QR de novo.")) },
            confirmButton = {
                TextButton(onClick = {
                    confirmErase = false
                    vm.endConversation(onDisconnected)
                }) { Text(tr("Apagar"), color = Palette.Bad) }
            },
            dismissButton = { TextButton(onClick = { confirmErase = false }) { Text(tr("Cancelar")) } },
        )
    }
    if (confirmDisconnect) {
        AlertDialog(
            onDismissRequest = { confirmDisconnect = false },
            title = { Text(tr("Desconectar este celular?")) },
            text = { Text(tr("O celular esquece o computador. Para usar de novo, escaneie o QR.")) },
            confirmButton = {
                TextButton(onClick = {
                    confirmDisconnect = false
                    WatchService.stop(context)
                    Prefs.setNotificationsEnabled(context, false)
                    vm.disconnect(onDisconnected)
                }) { Text(tr("Desconectar"), color = Palette.Bad) }
            },
            dismissButton = { TextButton(onClick = { confirmDisconnect = false }) { Text(tr("Cancelar")) } },
        )
    }
}

@Composable
private fun AssistTitle(text: String) {
    Text(text, color = Palette.Text, fontSize = 15.sp, fontWeight = FontWeight.Medium, modifier = Modifier.padding(top = 6.dp))
}

@Composable
private fun HeyPhoneBlock() {
    val context = LocalContext.current
    var enabled by remember { mutableStateOf(HeyPhoneService.isEnabled(context) && HeyPhoneService.hasMicPermission(context)) }
    var hint by remember { mutableStateOf<String?>(null) }
    var canOpenAlone by remember { mutableStateOf(Settings.canDrawOverlays(context)) }

    fun turnOn() {
        HeyPhoneService.setEnabled(context, true)
        HeyPhoneService.start(context)
        enabled = true
        hint = null
    }

    val micLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) turnOn() else {
            enabled = false
            hint = tr("Sem a permissão do microfone o HeyPhone não funciona. Dá para permitir em Configurações → Apps → PhoneCode → Permissões.")
        }
    }
    val overlayLauncher = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        canOpenAlone = Settings.canDrawOverlays(context)
    }

    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        AssistTitle("HeyPhone")
        Row(Modifier.semantics(mergeDescendants = true) {}, verticalAlignment = Alignment.CenterVertically) {
            Text(
                tr("Diga “HeyPhone” e o app abre já ouvindo o seu pedido. O reconhecimento roda no celular, sem internet."),
                color = Palette.Muted,
                fontSize = 13.sp,
                lineHeight = 19.sp,
                modifier = Modifier.weight(1f),
            )
            Spacer(Modifier.padding(4.dp))
            Switch(
                checked = enabled,
                onCheckedChange = { wantOn ->
                    if (!wantOn) {
                        HeyPhoneService.setEnabled(context, false)
                        HeyPhoneService.stop(context)
                        enabled = false
                    } else if (HeyPhoneService.hasMicPermission(context)) {
                        turnOn()
                    } else {
                        micLauncher.launch(Manifest.permission.RECORD_AUDIO)
                    }
                },
            )
        }
        if (hint != null) Text(hint ?: "", color = Palette.Bad, fontSize = 13.sp)
        if (enabled) {
            Text(
                tr("Enquanto estiver ligado, aparece a notificação “PhoneCode está ouvindo” e o celular gasta mais bateria. Depois de reiniciar o celular, abra o app uma vez para ele voltar a ouvir."),
                color = Palette.Muted,
                fontSize = 12.sp,
                lineHeight = 17.sp,
            )
            if (canOpenAlone) {
                Text(tr("O app pode abrir sozinho quando você chamar."), color = Palette.Good, fontSize = 12.sp)
            } else {
                Text(
                    tr("Sem a permissão abaixo, ao dizer “HeyPhone” chega um aviso para você tocar, em vez de o app abrir sozinho."),
                    color = Palette.Warn,
                    fontSize = 12.sp,
                    lineHeight = 17.sp,
                )
                TextButton(onClick = {
                    try {
                        overlayLauncher.launch(
                            Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, android.net.Uri.parse("package:" + context.packageName))
                        )
                    } catch (e: Exception) {
                        // Alguns aparelhos não têm essa tela.
                    }
                }) { Text(tr("Permitir que o app abra sozinho")) }
            }
        }
    }
}

@Composable
private fun FolderBrowser(vm: ChatViewModel, state: ChatUiState, onClose: () -> Unit) {
    val folder = state.folder
    Column(
        Modifier
            .fillMaxSize()
            .statusBarsPadding()
            .navigationBarsPadding()
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            TextButton(onClick = onClose, modifier = Modifier.a11yButton(tr("Cancelar"))) { Text(tr("← Cancelar"), fontSize = 16.sp) }
        }
        Text(tr("Escolha a pasta"), color = Palette.Text, fontSize = 24.sp, fontWeight = FontWeight.Bold)
        Text(
            folder.current.ifEmpty { "…" },
            color = Palette.Muted,
            fontSize = 12.sp,
            fontFamily = FontFamily.Monospace,
            maxLines = 2,
            overflow = TextOverflow.Ellipsis,
        )
        if (folder.error != null) Text(folder.error, color = Palette.Bad, fontSize = 13.sp)
        Button(
            onClick = {
                vm.chooseWorkspace(folder.current)
                onClose()
            },
            enabled = folder.canChoose && !folder.loading,
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(14.dp),
            colors = ButtonDefaults.buttonColors(containerColor = Palette.Good, contentColor = Color(0xFF06210F)),
        ) { Text(tr("Usar esta pasta")) }
        if (folder.loading) {
            TypingDots(Modifier.padding(8.dp))
        }
        LazyColumn(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            val parent = folder.parent
            if (parent != null) {
                item(key = "up") {
                    FolderRow(tr("⬆  Subir um nível"), tr("Subir um nível")) { vm.browse(parent) }
                }
            }
            items(folder.entries, key = { it.path }) { entry ->
                FolderRow("📁  ${entry.name}", trf("Pasta {0}", entry.name)) { vm.browse(entry.path) }
            }
            if (!folder.loading && folder.entries.isEmpty() && folder.error == null) {
                item(key = "empty") {
                    Text(tr("Não há outras pastas aqui."), color = Palette.Muted, fontSize = 13.sp, modifier = Modifier.padding(8.dp))
                }
            }
        }
    }
}

@Composable
private fun FolderRow(label: String, spoken: String, onClick: () -> Unit) {
    Text(
        label,
        color = Palette.Text,
        fontSize = 15.sp,
        maxLines = 1,
        overflow = TextOverflow.Ellipsis,
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(12.dp))
            .background(Palette.Surface.copy(alpha = 0.9f))
            .a11yButton(spoken)
            .clickable(onClick = onClick)
            .padding(horizontal = 14.dp, vertical = 13.dp),
    )
}

/** A versão do app, lida do próprio pacote instalado. */
object BuildConfigVersion {
    fun name(context: android.content.Context): String = try {
        context.packageManager.getPackageInfo(context.packageName, 0).versionName ?: ""
    } catch (e: Exception) {
        ""
    }
}

package com.phonecode.app

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.foundation.clickable
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

private sealed class Block {
    data class Prose(val text: String) : Block()
    data class Code(val language: String, val code: String) : Block()
}

/** Separa o texto em trechos normais e blocos de código (```). Um bloco ainda aberto conta como código. */
private fun splitBlocks(text: String): List<Block> {
    val out = mutableListOf<Block>()
    var index = 0
    while (index < text.length) {
        val open = text.indexOf("```", index)
        if (open < 0) {
            out.add(Block.Prose(text.substring(index)))
            break
        }
        if (open > index) out.add(Block.Prose(text.substring(index, open)))
        val afterFence = open + 3
        val lineEnd = text.indexOf('\n', afterFence)
        val language: String
        val codeStart: Int
        if (lineEnd < 0) {
            out.add(Block.Code(text.substring(afterFence).trim(), ""))
            break
        } else {
            language = text.substring(afterFence, lineEnd).trim()
            codeStart = lineEnd + 1
        }
        val close = text.indexOf("```", codeStart)
        if (close < 0) {
            out.add(Block.Code(language, text.substring(codeStart).trimEnd('\n')))
            break
        }
        out.add(Block.Code(language, text.substring(codeStart, close).trimEnd('\n')))
        index = close + 3
        if (index < text.length && text[index] == '\n') index += 1
    }
    return out
}

/** Negrito (**texto**) e código (`texto`) dentro de uma linha. */
private fun inline(line: String, codeColor: Color): AnnotatedString = buildAnnotatedString {
    var i = 0
    while (i < line.length) {
        if (line.startsWith("**", i)) {
            val end = line.indexOf("**", i + 2)
            if (end > i + 2) {
                withStyle(SpanStyle(fontWeight = FontWeight.Bold)) { append(line.substring(i + 2, end)) }
                i = end + 2
                continue
            }
        }
        // Link em Markdown [texto](caminho): mostra só o texto, destacado.
        if (line[i] == '[') {
            val close = line.indexOf("](", i + 1)
            val end = if (close > i) line.indexOf(')', close + 2) else -1
            if (close > i + 1 && end > close) {
                withStyle(SpanStyle(color = codeColor, fontWeight = FontWeight.Medium)) { append(line.substring(i + 1, close)) }
                i = end + 1
                continue
            }
        }
        if (line[i] == '`') {
            val end = line.indexOf('`', i + 1)
            if (end > i + 1) {
                withStyle(
                    SpanStyle(
                        fontFamily = FontFamily.Monospace,
                        background = codeColor.copy(alpha = 0.18f),
                        fontSize = 14.sp,
                    )
                ) { append(line.substring(i + 1, end)) }
                i = end + 1
                continue
            }
        }
        append(line[i])
        i += 1
    }
}

private fun proseLines(text: String, codeColor: Color): AnnotatedString = buildAnnotatedString {
    val lines = text.trim('\n').split('\n')
    lines.forEachIndexed { number, raw ->
        var line = raw
        val heading = Regex("^#{1,6}\\s+(.*)$").find(line)
        if (heading != null) {
            withStyle(SpanStyle(fontWeight = FontWeight.Bold, fontSize = 17.sp)) {
                append(inline(heading.groupValues[1], codeColor))
            }
        } else {
            if (line.startsWith("- ") || line.startsWith("* ")) line = "•  " + line.substring(2)
            append(inline(line, codeColor))
        }
        if (number < lines.lastIndex) append('\n')
    }
}

private fun copy(context: Context, text: String) {
    val manager = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
    manager.setPrimaryClip(ClipData.newPlainText("PhoneCóde", text))
}

@Composable
fun RichText(text: String, color: Color = Palette.Text, modifier: Modifier = Modifier) {
    val blocks = remember(text) { splitBlocks(text) }
    Column(modifier, verticalArrangement = Arrangement.spacedBy(8.dp)) {
        blocks.forEach { block ->
            when (block) {
                is Block.Prose -> if (block.text.isNotBlank()) {
                    Text(
                        text = proseLines(block.text, Palette.Accent),
                        color = color,
                        fontSize = 16.sp,
                        lineHeight = 23.sp,
                    )
                }
                is Block.Code -> CodeCard(block.language, block.code)
            }
        }
    }
}

@Composable
private fun CodeCard(language: String, code: String) {
    val context = LocalContext.current
    var copied by remember { mutableStateOf(false) }
    Column(
        Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(12.dp))
            .background(Color(0xFF0A0D14))
    ) {
        Row(
            Modifier
                .fillMaxWidth()
                .background(Color(0xFF131826))
                .padding(horizontal = 12.dp, vertical = 6.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(language.ifEmpty { tr("código") }, color = Palette.Muted, fontSize = 12.sp)
            Text(
                if (copied) tr("Copiado ✓") else tr("Copiar"),
                color = Palette.Accent,
                fontSize = 12.sp,
                modifier = Modifier
                    .clip(RoundedCornerShape(6.dp))
                    .clickable(role = androidx.compose.ui.semantics.Role.Button) {
                        copy(context, code)
                        copied = true
                    }
                    .padding(horizontal = 6.dp, vertical = 2.dp),
            )
        }
        Text(
            code,
            color = Color(0xFFD7E0F5),
            fontFamily = FontFamily.Monospace,
            fontSize = 13.sp,
            lineHeight = 19.sp,
            modifier = Modifier
                .horizontalScroll(rememberScrollState())
                .padding(12.dp),
        )
    }
}

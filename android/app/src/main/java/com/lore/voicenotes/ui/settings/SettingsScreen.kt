package com.lore.voicenotes.ui.settings

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.ContentPaste
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.KeyboardArrowUp
import androidx.compose.material.icons.outlined.Delete
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.RectangleShape
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.lore.voicenotes.BuildConfig
import com.lore.voicenotes.R
import com.lore.voicenotes.data.repository.UploadLog
import com.lore.voicenotes.ui.theme.AccentPreset
import com.lore.voicenotes.ui.theme.LocalAccent
import com.lore.voicenotes.ui.theme.LoreBorder
import com.lore.voicenotes.ui.theme.LoreDim
import com.lore.voicenotes.ui.theme.LoreMuted
import com.lore.voicenotes.ui.theme.LoreStrong
import com.lore.voicenotes.ui.theme.LoreSurface
import com.lore.voicenotes.ui.theme.LoreSurface3
import com.lore.voicenotes.ui.theme.LoreText
import com.lore.voicenotes.ui.theme.ScreenTitle
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** Lines of the journal shown on screen; Copy still takes the whole file. */
private const val JOURNAL_TAIL = 10

private val SidePadding = 16.dp

@Composable
private fun SectionLabel(text: String) {
    Text(
        text.uppercase(),
        fontSize = 12.sp,
        fontWeight = FontWeight.W700,
        letterSpacing = 0.8.sp,
        color = LoreMuted,
        modifier = Modifier.padding(start = SidePadding, end = SidePadding, top = 22.dp, bottom = 8.dp),
    )
}

@Composable
private fun RowDivider() {
    Box(
        Modifier
            .fillMaxWidth()
            .height(1.dp)
            .background(LoreBorder)
    )
}

private val accentNames = mapOf(
    AccentPreset.PURPLE to R.string.accent_purple,
    AccentPreset.TERRACOTTA to R.string.accent_terracotta,
    AccentPreset.TEAL to R.string.accent_teal,
    AccentPreset.RASPBERRY to R.string.accent_raspberry,
    AccentPreset.GRAPHITE to R.string.accent_graphite,
)

/** Accent picker: one round swatch per preset; a tap applies and persists at once. */
@Composable
private fun ThemeSection(selected: AccentPreset, onSelect: (AccentPreset) -> Unit) {
    SectionLabel(stringResource(R.string.settings_theme_title))
    Row(
        Modifier.padding(horizontal = SidePadding, vertical = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        AccentPreset.entries.forEach { preset ->
            val isSelected = preset == selected
            val name = stringResource(accentNames.getValue(preset))
            Box(
                Modifier
                    .size(40.dp)
                    .border(2.dp, if (isSelected) LoreStrong else Color.Transparent, CircleShape)
                    .padding(4.dp)
                    .clip(CircleShape)
                    .background(preset.fill)
                    .semantics {
                        contentDescription = name
                        this.selected = isSelected
                    }
                    .clickable { onSelect(preset) },
                contentAlignment = Alignment.Center,
            ) {
                if (isSelected) {
                    Icon(
                        Icons.Default.Check,
                        contentDescription = null,
                        tint = LoreStrong,
                        modifier = Modifier.size(18.dp),
                    )
                }
            }
        }
    }
}

/** The upload journal: its last lines, copyable and clearable — the phone has no adb. */
@Composable
private fun UploadJournal() {
    val context = LocalContext.current
    // WHY keyed: the journal is read once per key; Clear bumps it so the screen re-reads the emptied file.
    var generation by remember { mutableIntStateOf(0) }
    val journal by produceState("", generation) {
        value = withContext(Dispatchers.IO) { UploadLog.read(context) }
    }
    val lines = journal.lines().filter { it.isNotBlank() }

    SectionLabel(stringResource(R.string.settings_journal_title))
    if (lines.isEmpty()) {
        Text(
            stringResource(R.string.settings_journal_empty),
            fontSize = 13.sp,
            color = LoreMuted,
            modifier = Modifier.padding(horizontal = SidePadding),
        )
        return
    }
    if (lines.size > JOURNAL_TAIL) {
        Text(
            stringResource(R.string.settings_journal_tail, JOURNAL_TAIL, lines.size),
            fontSize = 12.sp,
            color = LoreDim,
            modifier = Modifier.padding(start = SidePadding, end = SidePadding, bottom = 6.dp),
        )
    }
    SelectionContainer {
        Text(
            lines.takeLast(JOURNAL_TAIL).joinToString("\n"),
            fontSize = 11.sp,
            lineHeight = 16.sp,
            fontFamily = FontFamily.Monospace,
            color = LoreText,
            modifier = Modifier
                .padding(horizontal = SidePadding)
                .fillMaxWidth()
                .background(LoreSurface)
                .padding(12.dp),
        )
    }
    JournalActions(journal, onCleared = { generation++ })
}

/** Copy takes the whole file; Clear deletes it, then [onCleared] makes the screen re-read. */
@Composable
private fun JournalActions(journal: String, onCleared: () -> Unit) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    Row(
        Modifier.padding(horizontal = SidePadding - 12.dp),
        horizontalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        TextButton(onClick = {
            val clipboard = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
            clipboard.setPrimaryClip(ClipData.newPlainText("Lore Voice upload journal", journal))
        }) {
            Text(stringResource(R.string.settings_journal_copy), color = LocalAccent.current.onDark)
        }
        TextButton(onClick = {
            scope.launch {
                withContext(Dispatchers.IO) { UploadLog.clear(context) }
                onCleared()
            }
        }) {
            Text(stringResource(R.string.settings_journal_clear), color = LoreMuted)
        }
    }
}

/** One field whose trailing action follows its content: paste while empty, add once filled. */
@Composable
private fun AddKeyField(viewModel: SettingsViewModel, addField: String, isError: Boolean) {
    val filled = addField.isNotBlank()
    OutlinedTextField(
        value = addField,
        onValueChange = { viewModel.updateAddField(it) },
        placeholder = { Text(stringResource(R.string.settings_key_label)) },
        trailingIcon = { AddKeyAction(viewModel, filled) },
        isError = isError,
        singleLine = true,
        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
        keyboardActions = KeyboardActions(onDone = { if (filled) viewModel.addKey() }),
        shape = RectangleShape,
        colors = OutlinedTextFieldDefaults.colors(
            unfocusedBorderColor = if (filled) LocalAccent.current.fill else LoreSurface3,
        ),
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = SidePadding),
    )
}

/** The field's trailing slot: add (accent check) once filled, paste from the clipboard while empty. */
@Composable
private fun AddKeyAction(viewModel: SettingsViewModel, filled: Boolean) {
    if (filled) {
        IconButton(
            onClick = { viewModel.addKey() },
            modifier = Modifier
                .padding(end = 4.dp)
                .size(36.dp)
                .background(LocalAccent.current.fill, CircleShape),
        ) {
            Icon(Icons.Default.Check, contentDescription = stringResource(R.string.settings_add_key), tint = LoreStrong)
        }
        return
    }
    val context = LocalContext.current
    IconButton(onClick = {
        val clipboard = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        val clip = clipboard.primaryClip
        if (clip != null && clip.itemCount > 0) {
            val text = clip.getItemAt(0).text?.toString() ?: return@IconButton
            viewModel.updateAddField(text)
        }
    }) {
        Icon(Icons.Default.ContentPaste, contentDescription = stringResource(R.string.settings_paste), tint = LoreMuted)
    }
}

/** The key list: dividers between full-bleed rows, or the empty-state hint. */
@Composable
private fun KeysSection(viewModel: SettingsViewModel, keys: List<KeyRow>) {
    SectionLabel(stringResource(R.string.settings_keys_title))
    if (keys.isEmpty()) {
        Text(
            stringResource(R.string.settings_no_keys),
            fontSize = 13.sp,
            color = LoreMuted,
            modifier = Modifier.padding(horizontal = SidePadding),
        )
        return
    }
    RowDivider()
    keys.forEachIndexed { index, row ->
        KeyListRow(
            row = row,
            isFirst = index == 0,
            isLast = index == keys.lastIndex,
            onClick = { viewModel.select(row.id) },
            onDelete = { viewModel.delete(row.id) },
            onMoveUp = { viewModel.moveUp(row.id) },
            onMoveDown = { viewModel.moveDown(row.id) },
        )
        RowDivider()
    }
}

@Composable
fun SettingsScreen(viewModel: SettingsViewModel = hiltViewModel()) {
    val keys by viewModel.keys.collectAsStateWithLifecycle()
    val addField by viewModel.addField.collectAsStateWithLifecycle()
    val message by viewModel.message.collectAsStateWithLifecycle()
    val accent by viewModel.accent.collectAsStateWithLifecycle()

    LaunchedEffect(message) {
        if (message != null) {
            delay(5000)
            viewModel.clearMessage()
        }
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(bottom = 24.dp)
    ) {
        ScreenTitle(stringResource(R.string.settings_title))

        KeysSection(viewModel, keys)

        SectionLabel(stringResource(R.string.settings_add_title))
        AddKeyField(viewModel, addField, isError = message?.isError == true)
        message?.let {
            Text(
                it.text,
                fontSize = 13.sp,
                color = if (it.isError) MaterialTheme.colorScheme.error else LoreMuted,
                modifier = Modifier.padding(start = SidePadding, end = SidePadding, top = 8.dp),
            )
        }

        ThemeSection(accent, viewModel::setAccent)

        UploadJournal()

        Text(
            stringResource(R.string.settings_version, BuildConfig.VERSION_NAME),
            fontSize = 12.sp,
            color = LoreDim,
            modifier = Modifier.padding(start = SidePadding, end = SidePadding, top = 24.dp),
        )
    }
}

@Composable
private fun RowIcon(icon: ImageVector, description: String, enabled: Boolean, onClick: () -> Unit) {
    IconButton(onClick = onClick, enabled = enabled) {
        Icon(icon, contentDescription = description, tint = if (enabled) LoreMuted else LoreDim.copy(alpha = 0.5f))
    }
}

@Composable
private fun KeyListRow(
    row: KeyRow,
    isFirst: Boolean,
    isLast: Boolean,
    onClick: () -> Unit,
    onDelete: () -> Unit,
    onMoveUp: () -> Unit,
    onMoveDown: () -> Unit,
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .height(IntrinsicSize.Min)
            .clickable(onClick = onClick),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(
            Modifier
                .width(3.dp)
                .fillMaxHeight()
                .background(if (row.selected) LocalAccent.current.fill else Color.Transparent)
        )
        Text(
            "%02d".format(row.position),
            fontSize = 15.sp,
            fontWeight = FontWeight.SemiBold,
            color = if (row.selected) LocalAccent.current.onDark else LoreDim,
            modifier = Modifier.padding(start = SidePadding - 3.dp, end = 12.dp),
        )
        Column(
            Modifier
                .weight(1f)
                .padding(vertical = 12.dp)
        ) {
            Text(
                row.title ?: stringResource(R.string.settings_no_value),
                fontSize = 15.sp,
                fontWeight = if (row.selected) FontWeight.SemiBold else FontWeight.Normal,
                color = LoreStrong,
            )
            if (row.project != null) {
                Text(
                    stringResource(R.string.settings_project, row.project),
                    fontSize = 12.sp,
                    color = LoreMuted,
                )
            }
        }
        RowIcon(Icons.Default.KeyboardArrowUp, stringResource(R.string.settings_move_up), !isFirst, onMoveUp)
        RowIcon(Icons.Default.KeyboardArrowDown, stringResource(R.string.settings_move_down), !isLast, onMoveDown)
        RowIcon(Icons.Outlined.Delete, stringResource(R.string.settings_delete_key), true, onDelete)
        Spacer(Modifier.width(6.dp))
    }
}

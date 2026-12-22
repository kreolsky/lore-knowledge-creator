package com.lore.voicenotes.ui.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider

private fun darkScheme(accent: AccentPreset) = darkColorScheme(
    primary = accent.fill,
    onPrimary = LoreStrong,
    secondary = LoreMuted,
    onSecondary = LoreBg,
    tertiary = accent.onDark,
    onTertiary = LoreBg,
    // The nav-tab pill (M3 NavigationBarItem indicator) reads these two.
    secondaryContainer = accent.tint,
    onSecondaryContainer = LoreStrong,
    background = LoreBg,
    onBackground = LoreText,
    surface = LoreSurface,
    onSurface = LoreText,
    surfaceVariant = LoreSurface2,
    onSurfaceVariant = LoreMuted,
    surfaceContainer = LoreSurface,
    surfaceContainerHigh = LoreSurface2,
    surfaceContainerHighest = LoreSurface3,
    outline = LoreBorder,
    outlineVariant = LoreBorder,
    error = LoreRed,
    onError = LoreBg,
)

@Composable
fun LoreTheme(accent: AccentPreset, content: @Composable () -> Unit) {
    CompositionLocalProvider(LocalAccent provides accent) {
        MaterialTheme(
            colorScheme = darkScheme(accent),
            shapes = LoreShapes,
            content = content,
        )
    }
}

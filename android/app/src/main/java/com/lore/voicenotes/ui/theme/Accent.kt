package com.lore.voicenotes.ui.theme

import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color

/**
 * The person's accent colour: three hand-picked shades per preset, no runtime mixing.
 * `fill` — buttons, toggles, selection (white text stays readable on it);
 * `onDark` — accent text and strokes on the #1E1E1E background;
 * `tint` — dark underlay (swipe-right background, nav-tab pill).
 * WHY no blue/green preset: they collide with the semantic LoreBlue/LoreGreen.
 */
enum class AccentPreset(val fill: Color, val onDark: Color, val tint: Color) {
    PURPLE(Color(0xFF5847D1), Color(0xFF8F84F5), Color(0xFF2A2740)),
    TERRACOTTA(Color(0xFFBC4D24), Color(0xFFE8845E), Color(0xFF3A2620)),
    TEAL(Color(0xFF1A7A72), Color(0xFF4DBFB3), Color(0xFF1F3432)),
    RASPBERRY(Color(0xFFA8336B), Color(0xFFE07AA8), Color(0xFF3A2230)),
    GRAPHITE(Color(0xFF6B6B6B), Color(0xFFD4D4D4), Color(0xFF333333));

    companion object {
        val DEFAULT = PURPLE

        /** Unknown or missing stored name ⇒ the default, never a crash on an old/edited preference. */
        fun fromName(name: String?): AccentPreset = entries.firstOrNull { it.name == name } ?: DEFAULT
    }
}

/** The accent in effect; provided by [LoreTheme]. */
val LocalAccent = staticCompositionLocalOf { AccentPreset.DEFAULT }

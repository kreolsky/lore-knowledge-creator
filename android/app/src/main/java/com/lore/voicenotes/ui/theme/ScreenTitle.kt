package com.lore.voicenotes.ui.theme

import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/** The tab title shared by Record, History and Settings, so all screens open the same way. */
@Composable
fun ScreenTitle(
    text: String,
    modifier: Modifier = Modifier,
    bottomPadding: Dp = 14.dp,
    maxLines: Int = Int.MAX_VALUE,
) {
    Text(
        text = text,
        fontSize = 26.sp,
        lineHeight = 32.sp,
        fontWeight = FontWeight.SemiBold,
        letterSpacing = (-0.2).sp,
        color = LoreStrong,
        maxLines = maxLines,
        overflow = TextOverflow.Ellipsis,
        modifier = modifier.padding(start = 16.dp, end = 16.dp, top = 20.dp, bottom = bottomPadding),
    )
}

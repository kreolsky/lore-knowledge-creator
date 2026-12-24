# Images and embeds

An embed shows the content of another object inside a document: a picture, another document or a reference. It is written as a link starting with `!`: `![caption](address)`. When the cursor is on such a line, you see the entry itself. When the cursor leaves, the content appears in its place.

## Pictures in the text

A picture in the text is always a [reference](help:references). Ways to put a picture into a document:

- **Drop a file** into the text: it is uploaded as a reference of the document and inserted where you dropped it. Several pictures dropped at once land in one row, a third of the width each.
- **Paste** a screenshot or a copied picture with ⌘/Ctrl + V: it is uploaded and inserted at the cursor. When the clipboard holds text too, the text is pasted instead.
- **Drag a reference** from the "References" tab into the text, or drag a picture the agent generated in the chat.
- **From a card**: put the cursor where the picture should go and press "Insert embed at cursor" on the picture's card in the "References" tab.

All of these work in table cells too. Pictures cannot be dropped into an open reference, only into a document. Uploading the same picture to the same document again reuses its existing reference instead of creating a copy.

The text gets an entry `![Title](ref:…)`. The size is set in the caption after a vertical bar:

- `![Diagram|300](ref:…)` — 300 pixels wide;
- `![Diagram|50%](ref:…)` — half the page width;
- `![Diagram|300x200](ref:…)` — width and height.

This picture is inserted 300 pixels wide, that is `![Cat orchestra|300](ref:…)`:

![Cat orchestra|300](help-image:cat-orchestra)

And this one at 40% of the page width, `![Cat after a wash|40%](ref:…)`:

![Cat after a wash|40%](help-image:wet-cat)

Both pictures are references of this page: you can see them in the "References" tab while it is open. Put the cursor on a picture's line to see and adjust its entry.

A picture linked from the internet is not shown in a document; only its caption remains. Upload such a picture to "References" first.

## Working with a picture

- **A click** selects the picture: a frame with resize handles on the corners and edges appears, with a small toolbar. Dragging a handle resizes the picture; the width field in the toolbar follows live and also takes a typed size (`300`, `50%` or `500x400`). The toolbar's other button downloads the picture.
- **Dragging** a picture moves it to another place in the document, into or out of a table cell, or into the other column of a split view; the caption and size stay. Escape or a release outside the editor cancels the move, and ⌘/Ctrl + Z undoes it.
- **A second click** (the first one where you cannot edit) opens the gallery: every picture of the document, embedded ones and those in table cells included, on the whole screen, with a strip of thumbnails and arrows between them. On a narrow screen you swipe between the pictures, and a counter replaces the strip. Escape closes the gallery.
- **⌘/Ctrl + C** on a selected picture copies the picture itself and its entry: pasted into another app (Google Docs, Telegram, Figma) it becomes the picture, pasted inside Lore it becomes the entry, without uploading the file again. Animated GIFs are copied as their first frame. A selection of text with pictures copies the pictures too: pasted into Google Docs or Word, the text arrives with its pictures.
- **Backspace** deletes the selected picture from the text; the reference stays in the "References" tab.
- A click anywhere else drops the selection.

## Embedding a document

`![caption](document)` shows the full text of another document inside the page. The embedded text is read-only: edit it in the document itself, and the edits appear everywhere it is embedded. A click on the embedded block's heading opens the source document.

This is handy for shared fragments needed in several places: definitions, stat tables, recurring rules.

How to insert: type `!`, select a caption after it and press ⌘/Ctrl + K, then pick the document. You get `![caption](…)`.

## Embedding a reference

`![caption](ref:…)` works the same way for a reference: a text reference or a recording's transcript is shown inside the page, a picture as a picture, a file as a download card. The "Insert embed at cursor" button on any reference's card inserts such an entry.

## Limitations

- Embedding works one level deep. If an embedded document itself embeds something, you get a plain link there instead of the content. This way a document cannot endlessly embed itself.
- Tables are also placed in the text as an embed `![Title](table:…)`, but they belong to their own document (see [Tables](help:tables)).
- A link without `!` stays a link: a click opens the document, hovering shows a preview.

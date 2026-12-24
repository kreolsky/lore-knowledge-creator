# Interface

Three areas: the left panel, the center, the right panel. The project page works in two modes: documents mode, described first, and chat mode (see "Chat mode" below).

## Left panel

- **Documents** — the project tree. Row buttons: add a child document, rename, change parent, delete. Drag and drop moves a document (see [Documents and the graph](help:documents-graph)).
- **Table of Contents** — headings of the open document; a click jumps to the heading.
- **Chats** — switches the page to chat mode (see below).
- ⌘/Ctrl + \ hides and shows the left panel.
- The pin under the tabs switches the panel between docked (the default) and auto-hide. Unpinned, the panel slides over the editor when the pointer reaches the tab strip and hides a moment after the pointer leaves; its tabs switch by click.

## Center

The open document, reference or [HTML page](help:html-pages). Re-entering a project opens the document you opened there last. Split view shows the document on the left and a reference on the right (see [References](help:references)).

The text column has three widths: normal, wide and wider. Ctrl + Alt + ] widens it and Ctrl + Alt + [ narrows it (on macOS Control + Option, not ⌘). The width is remembered per project in this browser, separately for documents mode and chat mode; on a narrow window the column never exceeds the space available.

## Right panel

The available tabs depend on the role: a viewer, for example, has no Chat and no Notes. Chat also needs an account tier with AI (see [Access and publishing](help:access)). A page locked with your PIN offers only Chat, Search and Settings until the PIN is entered (see [Screen and page lock](help:pin-lock)).

- **Chat** — the agent (see [Chat and the agent](help:chat-agent)).
- **References** — the document's materials, tables and pipelines (see [References](help:references)).
- **Notes** — discussions attached to text (see [Notes](help:notes)).
- **Links** — outgoing and incoming links (see [Documents and the graph](help:documents-graph)).
- **Snapshots** — snapshots and history (see [Snapshots and history](help:history)).
- **Search** — documents, memory, your chats (see [Search](help:search)). The temporary **Find & Replace** tab appears on ⌘/Ctrl + F.
- **Access** — public links, privacy (page lock, hiding chats), API keys, arrival notifications, moving to another project (see [Access and publishing](help:access)). On the project's index document it holds only arrival notifications and API keys.
- **Settings** — project settings: where voice recordings land, the "Interface" section (image previews, notes in the "Links" tab, the agent's sound), members and group access.

Only Chat, References and Notes are remembered per document. Settings, Access, Links, Snapshots and Search open temporarily: switching the document, closing the panel or reloading the page (F5) brings back the remembered tab.

## Chat mode

The "Chats" tab of the left panel puts the conversation in the center; "Documents" or "Table of Contents" brings documents mode back. Whoever has the Chat tab has this mode: a viewer does not, and it needs an account tier with AI.

- **Left** — all your chats of the project, newest first, with a search field above them: titles are filtered as you type, and from two characters chats are also found by content.
- **Center** — the chat itself (see [Chat and the agent](help:chat-agent)).
- **Right** — two tabs, Document and Settings. The panel starts closed; a click on the open tab closes it again.

The document on the right follows the agent: when it writes to a document during an answer, that document opens there. The pin above the document stops this. Opening another document yourself sets the pin too; press it again to follow the agent. The buttons next to it are "Open a document" (pick one from a list) and "Open in documents mode".

The browser remembers, per project, which mode you were in. Text width and the left panel's width are kept separately for each mode.

## Header

Voice recording for the open document (accounts with the voice tier or higher), theme and language switches, [profile settings](help:profile), sign-out. The "Lock screen" button appears once a PIN is set (see [Screen and page lock](help:pin-lock)).

## Renaming

Renaming works the same everywhere — documents, chats, references, tables, API keys, projects: Enter saves, Escape cancels, a click elsewhere saves.

## After an update

When a new Lore version is installed, a tab opened before it shows "Lore was updated" with a "Reload" button and stops syncing edits until it is reloaded, so an old tab never writes in an outdated format.

## Another person signs in

When someone else signs in to Lore in the same browser, tabs left open by the previous person stop syncing and editing, and ask for a reload. Text of the previous person that had not reached the server stays in the browser and is sent when they sign in there again and open the document.

## Unread arrivals

Notes and references that arrive from outside — from the recording apps (widget key) or an external agent (MCP key) — are marked unread for the owner of that key. The mark shows on the item, on the Notes / References tab, and on the document's title in the tree; a collapsed parent gets a muted mark. Opening the item clears it. Other members never see your marks. What gets marked is set per document (see [Access and publishing](help:access)).

## Narrow screens and touch

On a narrow screen (a phone) only the center is shown; the "Documents" button opens the left panel and "Open panel" the right panel as drawers over it. In chat mode the left drawer holds the chat list and closes when you pick a chat; the document opens as a full-screen right panel when you tap a link to it, while the agent's writes do not open the panel by themselves. On touch devices hover previews are off, row menus open on tap, and actions that normally appear on hover are always visible. On a narrow screen a swipe over the document tree or the references list scrolls it; reordering by drag works on a wide screen only.

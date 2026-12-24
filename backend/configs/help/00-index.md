# Lore Help

Lore is a collaborative editor for a project's documents: a world, a game, a product, a piece of research. The document is the product; chat, references, notes and the agent exist to produce it.

This guide is an ordinary document with child pages in your project. Every new Lore version overwrites all its pages, including your edits, so keep your own notes elsewhere. A deleted guide is not restored. A guide moved to another project stops updating; every new project gets its own copy.

What the guide does not describe and the "Planned" list does not mention is most likely absent from Lore.

## How to work in Lore

1. **Gather materials** as references of a document: call recordings, voice notes, files, pictures, excerpts. See [References](help:references), [Voice notes](help:voice).
2. **Process them with the agent**: collect what was discussed, flag contradictions and how opinions changed. Package recurring passes as [skills](help:skills); extract facts into [memory](help:memory); automate with [pipelines](help:pipelines).
3. **Pin down the intent.** A document states the goal and the decisions on disputed and borderline cases, and omits what can be unambiguously recovered from context. Minimal is the target.
4. **Fit it into the project**: its place in the tree and its links to the mechanics and decisions it relies on. See [Documents and the graph](help:documents-graph).
5. **Review**: ask the agent for a critical pass against the references and neighbouring documents.

## Sections

- [Interface](help:interface) — screen layout, chat mode, the auto-hiding left panel, text column width, narrow-screen mode, renaming, unread marks, reloading after an update.
- [Documents and the graph](help:documents-graph) — the tree, the project's index document, moving, deleting, links, the Links tab.
- [Editor](help:editor) — markup, the formatting toolbar, quoting into the chat, keyboard shortcuts, undo, paste, dropped files.
- [Tables](help:tables) — table objects, CSV import, the cell menu, selecting, copying and merging cells, fixed column widths and fitting, notes and links in cells.
- [Images and embeds](help:embeds) — dropping, pasting, moving and resizing pictures, the gallery, embedding documents and references.
- [Notes](help:notes) — discussions attached to text, bringing a note back to its text, notes from guests on a public link and from the apps.
- [Snapshots and history](help:history) — automatic and manual snapshots, restore, export, a subtree as a zip, snapshots through the agent.
- [References](help:references) — uploading, visibility, viewing, archive.
- [Voice notes](help:voice) — recording, where it lands, the Android, Windows and macOS apps.
- [Chat and the agent](help:chat-agent) — chats, continuing in a new chat, branches, the agent's plan and status, subagents, queue, context, models, pictures and files, quoting, confirming edits, chat privacy, the finish sound, external MCP servers.
- [Skills](help:skills) — creating skills, built-in skills.
- [Personas and rules](help:personas-rules-knowledge) — the Agent System section, creating a persona, its settings, conversation memory.
- [Memory](help:memory) — project facts, consolidation, saving facts from a chat.
- [Pipelines](help:pipelines) — the extractor and theme digests, managing them through the agent.
- [Search](help:search) — documents, memory, your chats, find and replace (table cells included).
- [Access and publishing](help:access) — members, group access, public links and comments, link previews, privacy, account tiers, API keys, arrival notifications, moving between projects.
- [HTML pages](help:html-pages) — interactive pages the agent builds: live data from an outside API with your key, viewing, source, publishing, download, export buttons, fullscreen, rewriting in place.
- [Screen and page lock](help:pin-lock) — locking the screen, hiding single pages behind your PIN.
- [Profile settings](help:profile) — profile and PIN, your agent settings, MCP server keys, personal API keys and the pages that use them, theme colors, the notification sound.
- [External agent (MCP)](help:external-agent) — connecting Claude Code or another MCP client with an API key: scope, rights, what it can and cannot do, undo, limits.
- [Tasks](help:tasks) — task documents and their schema, the agent's work loop, questions, drafts, reserving a task for an agent, closing.

## Planned

Not available in the interface yet:

- a setting for scheduled pipeline runs (for now, ask the agent to set or pause a digest's schedule);
- new pipeline kinds, and pipelines the agent assembles itself;
- comparing two snapshots with the differences highlighted in the interface (for now: open them one after another, or ask the agent to compare them).

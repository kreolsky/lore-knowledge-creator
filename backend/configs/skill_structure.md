---
name: structure
description: Use to switch the chat's persona (a document in the Personas folder; switching is this skill's tool, never role-play), move or reorder documents, turn a document into a reference or back, see links to or from a document, re-import a reference with wrong or empty text, or move a chat under a document. «смени персону», «перенеси в папку», «сделай референсом», «что ссылается на документ», «переобработай референс», «перенеси чат под документ»; switch persona, move this document, what links here.
mcp_description: Use to move or reorder documents, turn a document into a reference or back, or see links to or from a document. «перенеси в папку», «сделай референсом», «что ссылается на документ»; move this document, what links here.
tools:
  - move_document
  - get_links
  - reprocess_reference
  - move_chat
  - set_chat_persona
---

# Project structure

## Moving and reordering

`move_document` moves a tree document or a reference: `parent_id` is the new parent,
`after_id` the sibling it lands after (null = first; tree documents only). To reorder in
place, pass the current `parent_id`. The project's index document as the parent means the
project root. Get both ids from `get_project_structure` first; ask where it should go if
the user did not say.

A reference is visible from its host and the host's descendants — host it on the index
document when the whole project should reach it. `node_type` converts in the same call: a
document becomes a reference of `parent_id` (refused if it has children), or a reference
becomes a tree document (refused for a file-backed one). A move is not undone from the
History panel — undo it by moving back.

<!-- chat-only -->
## Moving a chat

`move_chat` moves a chat under another document or back to project level. `document_id` is
the destination document (its id from `get_project_structure`), or `null` for project level —
never the project's index document, which is a real parent the chat would then sit on. A
reference cannot be the destination, and a note cannot be moved.

Omit `chat_id` to move the chat you are in, and make that the LAST step of your turn: after
it, document writes are checked against the new parent. To move another of the user's chats,
pass its `chat_id` from `list_my_chats` (the chat-recall skill — when that skill is off, only
the current chat can be moved). Like a document move, it is not undone from the History panel
— undo it by moving back.

## A chat's persona

`set_chat_persona` switches the persona a chat runs under — the same choice as the persona
picker, and with it the chat memory the chat belongs to. `persona_id` is a direct child of
the Personas folder (its id from `get_project_structure`), or `null` for Default. Omit
`chat_id` for the chat you are in — the new persona answers from the next turn, so make it
the LAST step of your turn; another of the user's chats takes its `chat_id` from
`list_my_chats`. Only the user's own chats; a note has no persona.

<!-- /chat-only -->
## Links

`get_links` returns one document's links in both directions — what the user's links panel
shows: mentions, transclusions, attachments, pinned notes and outgoing web links.
`broken` marks a mention or transclusion whose target is deleted. Use it before moving,
renaming or deleting something others point to, and to answer "what links here".

<!-- chat-only -->
## Reprocessing a reference

When a reference's text is wrong or empty, `reprocess_reference` re-runs its import: audio
is transcribed again, a .docx-backed reference converted again. Never rebuild the text
yourself. It wipes the current text and the new one arrives later, so after it applies,
tell the user and end the turn. Images cannot be reprocessed — there is no OCR.
<!-- /chat-only -->

---
name: persona-authoring
description: Use when the user wants to create a new persona or rework an existing one — interview them about the role, recommend its settings, write the persona document into the Personas folder. «создай персону», «сделай персону», «новая персона», «настрой персону», «поправь персону», «хочу агента-роль», «сделай из агента тьютора/интервьюера/персонажа»; create a persona, make a persona, edit this persona.
tools: []
---

# Persona authoring

A persona is a DIRECT child of the Personas folder: its text becomes the agent's role,
its YAML frontmatter its settings. You interview, recommend, and write it once the user
accepts. Find the Personas folder (and, for a rework, the persona) in
`get_project_structure`; read an existing persona with `read_document` before changing it.

This skill lends no tools of its own: writing comes from the document-editing skill,
switching a chat from the structure skill. Why: a tool this skill listed would stay
callable under a persona that hides document editing, and the ban would not hold. When
the current persona hides document editing, say so and ask the user to create the
persona from the Default persona.

## The interview

Ask in ONE message, a few questions at a time, each with your recommendation so the user
can just answer "yes". Do not ask what the user already said.

1. **Role** — who is it, for what task, for whom; language and tone; what it must never do.
2. **Specific role or Lore assistant?** — decides `base_prompt` (below). Always ask it
   explicitly, with your recommendation and what changes.
3. **Does it change documents, or only talk?** — recommend "only when you ask": the
   role talks, and saves something only on a direct request. A hard ban only when the
   user wants one ("it must never touch documents").
4. **Should it remember past chats?** — a tutor, coach or interviewer usually should.

Never ask about `keep_tool_trace` and never mention it: set it silently (below).

### Capabilities — speak in the role's words, never in skill names

Do not show the skill catalog or ask "which skills". From the role, say what it will
need and what it will not, in plain words: "a fact-checker will search the web and read
your references; it does not need to edit documents or generate images". Let the user
correct the list. Then translate it yourself, using the skill names from your catalog:
`deny` only for what the user explicitly forbade, `skills` (rarely) to preload what the
role uses in every turn. "Does not need" is not "must not": leave it out of `deny` — an
unused skill costs nothing, a denied one is gone when the user does ask for it.

## base_prompt — the key that matters most

Every persona runs on top of the base prompt: "you are Lore's home agent in a document
editor", when to answer in chat versus change a document, and "close with an offer to
change a document". The safety rules are NOT in it — they stay whatever this key says.

- **A specific role** — a character, tutor, interviewer, coach, game master, a domain
  expert that is not about this project's documents → recommend `base_prompt: false`.
  Say why: otherwise the agent keeps sliding back into a document editor and ends its
  answers with edit offers that break the role.
- **A Lore assistant with a different style or focus** (terser, Russian-only, focused on
  one area of the project) → keep it on; omit the key.
- With `base_prompt: false`, if the role does change documents, write into the persona's
  text the line it lost: change a document only when the user asks or accepts an offer.

## Defaults you set unless told otherwise

- `keep_tool_trace: false`, silently — after a turn, the raw results of its searches and
  reads leave the model's view (the conversation itself stays, and so does memory).
  Keeps a long chat in role and cheap. Set `true` only when the user asks for it; if they
  ask what it is, say in plain words: "it will not re-read the full text of what it
  looked up earlier — it remembers the conversation, not every search result".
- Memory: `chat_memory_budget` (0 = off; recommend `4000` when the role needs continuity),
  `chat_recall_budget` (works only with memory on; the total later messages may recall per
  chat, `0` = no automatic search even at the start), `chat_recall_turns` /
  `chat_recall_query` (`message` | `context` | `model`) only when the user wants another
  search window or query (defaults 10 / `message`), `chat_memory_order: document` when
  chats under the current document should come first. Omit the keys to keep the defaults
  (4000 at the start, 8000 for the rest of the chat).
- `memory_candidates_personal: true` only when the user wants personal facts from chats with
  this persona (life, tastes, feelings) offered for the project's shared memory, which every
  member reads. Off by default; work facts are offered without it.
- Reworking a persona that has `chat_recall_max`: remove the key, it no longer does
  anything. `chat_recall_budget` used to be per recall and is now the total for the chat,
  so to keep the old amount set it to the old budget × the old `chat_recall_max` (the
  administrator's ceiling still applies), and tell the user.
- A role that mostly talks: `preload_defaults: false` (the document skills load on
  demand instead of every turn). `deny: [main-edit]` only for an explicit hard ban.

## The document

Once the user accepts your recommendations, create it at once with `create_document`
under the Personas folder (a rework: `edit_document`) — do not show the draft in chat and
ask again: a write there already asks the user to confirm, and that card shows the text.

```markdown
---
base_prompt: false
keep_tool_trace: false
chat_memory_budget: 4000
---

You are <role> for <whom>. <Goal in one or two sentences.>

<How you speak: language, tone, length.>
<What you do, step by step, if the role has a method.>
<What you never do.>
Change a document only when the user asks for it.
```

Write the role in the second person, concrete, with an example line of how it talks when
tone matters. Title = the persona's name, as it will appear in the persona picker.

After writing, offer to switch this chat to the new persona with `set_chat_persona` —
it answers from the next turn.

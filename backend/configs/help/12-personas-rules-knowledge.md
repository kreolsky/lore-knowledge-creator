# Personas and rules

How the agent behaves in a project is set by documents in the system section of the tree, "Agent System". These are ordinary documents: you can read and edit them, and the agent can add to them too.

## Personas

A persona is an additional system prompt that gives the agent a role and a manner: for example, "critic", "style editor", "game designer".

- Create a document inside the Personas folder. It becomes a persona right away.
- Or ask in the chat: "create a persona". The agent asks about the role, recommends an answer to each question, writes the persona with its settings, and offers to switch the chat to it.
- Choose the persona in the chat, in the persona list at the left of the row above the chat input. By default no persona is selected («Default»). A brain before a name marks a persona with conversation memory — «Default» included.

### Persona settings

A persona can start with a settings block between two `---` lines. The agent does not see this block, only the text below it.

```yaml
---
skills: [chat-recall, web-search]
---
You are a careful research assistant...
```

Seven settings have a value even when the persona says nothing about them: `chat_memory_budget`, `chat_recall_budget`, `chat_recall_turns`, `chat_recall_query`, `chat_memory_order`, `keep_tool_trace` and `preload_defaults`. Each is taken from three layers, the later one winning: the administrator's default (Settings → Agent), then your [profile](help:profile) (one value for all your projects), then the persona's settings block. A layer that says nothing about a setting leaves it to the layer below; a misspelled value is ignored, the layer below wins and the chat says so. These settings apply to «Default» too. The administrator also sets a ceiling for every number: a larger value in a persona is reduced to it, and the profile does not accept one. The same persona can therefore behave differently for two people with different profiles.

A skill is, for a persona, in one of three states: **loaded from the first message** (named in `skills`, and the default skills unless `preload_defaults: false`); **visible, loaded on demand** (the agent sees it and loads it when a request needs it); or **hidden** (kept out by `allow` or named in `deny`: the agent does not see it, cannot load it, and its tools are refused).

- `skills` — skills loaded for this persona from the first message, without waiting for the agent to load them itself. Use the skill names from the Skills folder or the built-in skills, or a prefix ending in `*` (`main-*`). A name that matches no enabled skill, or one this persona hides with `allow` or `deny`, is skipped.

- The default skills are the four `main-*` skills — everything the agent does with documents ([Skills](help:skills)). They are loaded from the first message in every chat by default, in «Default» as in any persona that says nothing about them.

- `preload_defaults: false` — the default skills are not loaded from the first message. The agent still sees them and loads one itself when a request needs it: a persona that answers questions starts with reading only and picks up editing when you say "fix it". List in `skills` what it does start with. Without this key, or with any other value, they are loaded. A helper agent the agent starts for a subtask gets only the tools the agent has active at that moment: until a reading skill is loaded, the helper cannot open documents either — keep `main-read` in `skills` if the persona delegates research.

- `keep_tool_trace: false` — once an answer is finished, the agent forgets what its tools returned in that turn. It still remembers which tools it called and with what, and the skills it loaded stay loaded. Long chats stay cheaper, and the agent opens a document again instead of trusting an old copy. You still see every tool call in the chat. Suits a persona that answers questions; avoid it for one that edits documents across several messages. Without this key, or with any other value, the agent keeps everything.

- `allow` — the only skills this persona may use, as a list: `[main-*, web-search]`. A skill outside the list is hidden. Without this key every skill is allowed.

- `deny` — skills hidden from this persona, as a list: `[main-edit, tables]`. Hidden means the same as outside `allow`: not in the agent's list, not loadable, its tools refused. An [external MCP server](help:chat-agent) that connects when the agent needs it is such a skill too, named `mcp-<server name>`: denied, it stays unconnected. Two tools are not skills and stay whatever the lists say: loading a skill, and the plain `web_search`.

- A ban always beats a permission: `deny` wins over `allow` and over `skills`, whatever lists they are in. With `allow: [main-*]` and `deny: [main-files]` the persona does not see `main-files`.

- `base_prompt: false` — the persona's own text is the agent's whole role. The default description of the agent (Lore's home agent) and its rules about when to answer and when to change a document are not added; the lines every agent keeps — whose rights it acts with, and what a landed change is — stay. Without this key, or with any other value, the default text is kept; for a value other than `true` or `false` the chat shows a warning.

- `compass` — one short line the agent is reminded of at every message, for example `compass: "Check what we discussed before you give advice"`. In a long chat the agent can lose sight of the persona's text at the start; this line stays in view. Up to 400 characters; since it repeats every time, keep it to the one thing that matters most. It is set only in a persona, not in the profile or by the administrator. An empty or longer value is dropped, and the chat shows a warning.

- `chat_memory_budget` — the size of conversation memory in tokens (see below), for example `chat_memory_budget: 1500`; `0` turns memory off for this persona. Memory is on by default (4000 tokens unless the administrator or your profile says otherwise). The administrator sets a ceiling (16000 tokens by default, for recall as well); a larger number is reduced to it. How much fits: the budget is counted as characters ÷ 4 × 0.85 — about 1.5 tokens per Russian word and 1.3 per English word; a chat with three topics takes about 200 tokens. A misspelled value (for example `"2000"` in quotes, or a negative number) is ignored — the value from your profile or the administrator applies — and the chat says so.

- `chat_memory_order` — the order of chats in conversation memory: `recent` (the newest first, the default) or `document` (chats under the current document first, then the newest). A misspelled value is ignored in favour of the layer below, and each turn shows a warning.

- `states_under` — the folder of your current states (see «In effect now» below): a link to a document or its bare id. A link must be in quotes — `states_under: "[Оперативка](doc:abc123)"`; a bare id works without them — `states_under: abc123`. Without quotes the link breaks the whole header. Works only while conversation memory is on; with memory off each turn shows a warning. A misspelled value shows no states, and each turn shows a warning; so does a folder that is deleted or that you cannot open.

- `memory_candidates_personal` — `true` lets the agent offer personal facts from your chats with this persona (life, tastes, feelings) when you ask it to [go through what your chats established](help:memory). Off by default, because project memory is read by every member; facts about the work are offered without it. Nothing is saved until you approve it. It is set only in a persona and acts at the next message. A misspelled value counts as off, and each turn shows a warning.

- `chat_recall_budget` — how many tokens of excerpts auto-recall may add to one chat after its start, in total (see below), for example `chat_recall_budget: 2000`; `0` turns auto-recall off, at the start of a chat too. On by default (8000 tokens unless the administrator or your profile says otherwise). The excerpts at the start of a chat are part of `chat_memory_budget`, not of this number. It works only while conversation memory is on. The administrator sets its own ceiling. A misspelled value is ignored in favour of the layer below; the chat says why.

- `chat_recall_turns` — on how many of a chat's first messages auto-recall is tried, for example `chat_recall_turns: 50`. Default 10. A large number means every message. Each try adds at most about 3 seconds before the answer starts (usually much less), up to 6 with `chat_recall_query: model`.

- `chat_recall_query` — what is searched for: `message` (default) — your message as written; `context` — your message plus your previous one, so «а что мы тогда решили?» after «настроим ротацию бэкапов» also finds the rotation talk; `model` — a fast model reads the last exchange and writes the search itself: «А что мы тогда решили по ротации?» becomes «Решение по ротации и количеству хранимых копий бэкапов базы на NAS», and «спасибо, огонь» becomes no search at all. `model` needs the administrator's `CHAT_RECALL_QUERY_MODEL` (Settings → Agent; a fast local model); without it, or if that model fails, each try shows a warning and searches your message as written. On a chat's first message all three are the same.

### Example: a persona that remembers your past chats

Open the persona document in the Personas folder and put the settings block at the very top, before its text:

```yaml
---
chat_memory_budget: 16000
skills: [web-search]
---
You are a careful research assistant...
```

- `chat_memory_budget: 16000` — each new chat with this persona receives up to 16000 tokens of your past chats with it: about 80 chats of three topics each. Older chats do not fit, and the agent finds them by search when you refer to them. Write the number without quotes.
- `skills: [web-search]` — web search is loaded from the first message, alongside memory.
- The chat skill (chat-recall) is not listed: the agent loads it itself when it needs to search, list or read your other chats, whether memory is on or off. List `chat-recall` in `skills` to have it loaded from the first message. The skill must not be switched off (see [Skills](help:skills)) or hidden by the persona's own `allow` / `deny` — in both cases conversation memory is off, and the chat says why. The brain in the chat list and the persona picker looks only at the memory budget, so it still shows for such a persona; the chat itself says memory is off and why.
- The settings take effect at the next message; nothing needs restarting. A chat that has already received memory keeps it; a chat that has not gets it at its next turn.

If the block cannot be read (for example, a typo in its syntax), the persona works as before with its whole text, and its settings are ignored — the seven settings above come from your profile and the administrator; when the block mentions `chat_memory_budget`, memory is off and the chat says so.

### Examples: personas and skills

Open the persona document in the Personas folder and put the settings block at the very top, before its text.

**A persona that answers first and edits on request.**

```yaml
---
preload_defaults: false
skills: [main-read]
---
You are a researcher of this project. Answer from its documents and cite them.
```

- `preload_defaults: false` — the default skills are not loaded from the first message, so the editing instructions stay out of the conversation until they are needed.
- `skills: [main-read]` — reading the project is loaded from the first message. Nothing is hidden: when you say "fix the typo in that document", the agent loads `main-edit` itself and makes the change.

**A closed persona.**

```yaml
---
allow: [main-*]
---
You are an editor of this project. You work with its documents only.
```

- `allow: [main-*]` — only the skills whose name starts with `main-` exist for this persona: no web research, no tables, no code console, no memory. If the agent tries one of their tools, the call is refused. Keep `main-read` in the list: without it the agent edits documents it never read — `edit_document` needs the exact text copied from a fresh read.

**A persona that never edits.**

```yaml
---
deny: [main-edit]
---
You are a proofreader. Point out what to fix and quote the corrected text; never change a document.
```

- `deny: [main-edit]` — the editing skill is hidden: not in the agent's list, not loadable, and `create_document`, `edit_document`, `append_to_document` and `rename_document` are refused. The persona's text asks for the same, and `deny` makes it hold. `main-read` stays allowed, so the agent still opens what it talks about.

### Conversation memory

Conversation memory (память разговоров) lets a persona start each new chat knowing what it talked about with you before. It is not the project memory of facts described in "Memory": nothing is extracted into documents, and it covers only your own chats with this persona.

- After a chat with the persona has gone on for a while, or has paused for about three minutes, its topics are noted in the background: a short title, the substance in a sentence or two, and up to five facts, each tied to the message it came from; the kind of talk (bug, idea, personal…) and what you said you feel about something — only together with your own words, quoted. Greetings are not remembered. Topics are noted for every chat with the persona; when memory is turned on, older chats catch up in the background.
- When you start a new chat with the persona, the agent first receives the exchanges from your earlier chats that are close in subject to your first message: your words and its answers as said then, at most two exchanges per topic. The more there is on the subject, the less unrelated talk comes along. What is left of `chat_memory_budget` goes to the topics of your recent chats: the last one always, then the others, the newest first, or — with `chat_memory_order: document` — chats under the current document first. Chats go in whole until the budget is used up; the rest the agent finds by search when you refer to them. When nothing similar is found, or the first message is short («hi»), the agent starts from the recent chats alone.
- Your last conversation can always be continued, even minutes after it ended: if its end is not noted as topics yet, the agent receives its last two exchanges as they were said.
- The chat shows that memory is on: the persona list shows a brain instead of the scroll icon when the selected persona has memory, and a "Persona memory" row before the message that brought it lists those chats. If memory could not be turned on, the icon turns red and its tooltip says why.
- A persona chosen mid-chat brings its memory at the next turn. Switching to another persona mid-chat swaps the memory: from the next turn the agent no longer has the previous persona's memory and receives the new persona's instead — or a note that this persona has none. Switching back brings the first memory back.
- On request the agent can look up the topics of any of your chats with it.
- Apart from the quoted exchanges the agent sees only topics. A quoted attitude it may rely on as said then; to answer anything else in detail it opens the chat itself, and it can tell you which chat and when.
- With `chat_recall_budget` the persona keeps remembering as the chat goes on. Your later messages, among the first ten of the chat, bring in only what is close to them in subject: the original exchanges, grouped by topic — by chat only for an exchange that has no topic. This goes on until `chat_recall_budget` tokens have been added to the chat; to let a chat recall more, raise that number (`chat_recall_turns` and `chat_recall_query` change when and by what it searches, see above). Short messages («thanks», «ok») are not compared. The agent is told that a decision quoted there may have changed since, and names the chat and the date when it relies on one. An exchange already quoted in the chat, at its start or later, is never quoted again, nor one the agent has just read itself with its chat search (unless the persona has `keep_tool_trace: false`, which makes the agent forget those reads); a recall then brings only new exchanges, or nothing. A continuation after a long chat starts over. A "Recalled" row before the message that brought them lists those chats, and each opens that chat. If the recall could not be made, the chat says so and the answer is given without it.
- Only your own chats count, never another member's. A chat belongs to the memory of the persona selected in it: switching persona moves the whole conversation (its branches and continuations) to the new persona's memory, and «Default» takes it out of conversation memory. In the chat list a brain before the persona name marks a chat that is in a persona's memory. Deleted chats and chats marked "Unindexed" are left out.
- If the administrator disables the `chat-recall` skill, conversation memory is off as well.
- In effect now: with `states_under`, the memory opens with your current states — a course of treatment, a trip, a release freeze. Each is a document in that folder with `type: state` in its header; the title names the state, the body holds the details, and the agent gets the whole text. Two optional dates in the header: `starts_at` — until then only the title is shown; `expires_at` — after it the state is gone. An `expires_at` date counts through that whole day, UTC; a date and time is exact. Without `expires_at` the state is open-ended.
- The agent keeps the states current: it updates a state when you say something that changes it, sets `expires_at` when it ends and creates a document for a new one. With auto-apply off, each edit waits for you as usual. It asks first before changing medicines, personal papers, bookings and money. To end a state yourself, set `expires_at` to a past date or delete the document.
- States have a size limit of their own, about 18,000 characters together, and do not take space from the earlier chats. A state that does not fit is never cut: the agent sees its title and can open it, and the chat names it in a warning. Up to 30 states are listed. A document with an unreadable header is shown by title, marked for fixing.
- States are taken when the chat starts: one added, changed or ended elsewhere counts from the next chat. Every member who chats with the persona and can open the folder sees them whole — keep states in a personal project.

## Rules

What the agent needs to know about this project and how work is done in it: conventions, your preferences, corrections to the agent's habits — and what is true in this project: the subject, the people, the decisions. The agent receives the rules in every conversation, so keep them short; large volumes of facts are better kept in [memory](help:memory). You can ask: "remember that we capitalize mechanic names" — and the agent adds a rule.

## Skills

The project's skills folder. See [Skills](help:skills).

Rules can be split by topic across child documents. The agent receives the whole section.

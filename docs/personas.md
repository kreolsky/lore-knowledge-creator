# Personas

A persona is a switchable role for the Lore agent: an extra system prompt plus a settings block that decides which skills the agent has and whether it remembers your past chats. This page is the overview and a set of recipes. The full reference for every key is the in-app guide, shipped in every project and kept in this repository as [`backend/configs/help/12-personas-rules-knowledge.md`](../backend/configs/help/12-personas-rules-knowledge.md). The key names below are exactly the ones the parser reads ([`backend/persona_settings.py`](../backend/persona_settings.py), `parse_persona`).

## How a persona is made

- A persona is an ordinary document in the project's **Agent System → Personas** folder. Creating a document there creates the persona; editing it changes the persona from the next message, with nothing to restart.
- It is selected per chat, in the persona list to the left above the chat input. With no persona selected the chat runs as **Default**.
- The document can open with a YAML block between two `---` lines. The agent never sees the block, only the text below it. Without a block the whole document is the prompt.
- Instead of editing the document yourself, you can ask the agent in the chat — *"make this persona remember our chats and never edit documents"*. It reads the guide, writes the block and asks you to approve the change.

```yaml
---
chat_memory_budget: 8000
skills: [web-search]
---
You are a careful research assistant for this project...
```

## Settings

| Key | Default | Effect |
|---|---|---|
| `skills` | `[]` | Skills loaded from the first message: names or prefix masks (`main-*`). |
| `preload_defaults` | `true` | `false` — the four default `main-*` skills are not preloaded; they stay visible and the agent loads one when a request needs it. |
| `allow` | everything | The only skills this persona may use. Anything outside is hidden. |
| `deny` | nothing | Skills hidden from this persona. A hidden external MCP server is `mcp-<server name>`. |
| `base_prompt` | `true` | `false` — the persona's text is the agent's whole role; Lore's default agent description is dropped. |
| `keep_tool_trace` | `true` | `false` — after each finished answer the agent keeps only a one-line receipt per tool call instead of the full results. Cheaper long chats; avoid for personas that edit across several messages. |
| `chat_memory_budget` | `4000` | Size of the memory a new chat starts with, in tokens; `0` turns memory off. Capped by the administrator (16000 by default). |
| `chat_memory_order` | `recent` | `document` — chats under the current document come first, then the newest. |
| `states_under` | none | Link or id of a folder of your current states, shown as «In effect now». Needs memory on. A link must be quoted. |
| `chat_recall_budget` | `8000` | How many tokens of earlier exchanges the messages after the start may bring into one chat, in total; `0` turns auto-recall off, at the start of a chat too. Needs memory on. Capped by the administrator (16000 by default). |
| `chat_recall_turns` | `10` | On how many of a chat's first messages auto-recall is tried. |
| `chat_recall_query` | `message` | What is searched for: `message` — your message; `context` — your message plus the previous one; `model` — a fast model writes the search (the administrator must set that model). |

The memory and recall defaults are the ones Lore ships with; the administrator and your profile can change them, and a value in the persona wins over both.

Skill visibility has one precedence for every name: **`deny` > `allow` > `skills`** — a ban always beats a permission. A skill is in one of three states: preloaded (named in `skills`, or a default skill), visible (the agent loads it on demand), or hidden (outside `allow` or in `deny`: not listed, not loadable, its tools refused). Two tools are not skills and ignore the lists: loading a skill, and the plain `web_search`.

Other keys are ignored. A wrong value falls back to the default and the chat shows a warning; a block that is not valid YAML is ignored whole and the persona runs on its full text. When the broken block mentions `chat_memory_budget` or `chat_recall_budget`, the chat says that memory or recall is off and why.

## Conversation memory

Memory lets a persona start each new chat knowing what you talked about with it before. It covers only your own chats with this persona, never another member's, and it is separate from the project memory of facts.

- **Topics.** In the background, each chat with the persona is split into topics: a title, the substance in a sentence or two, up to five facts tied to their messages, the kind of talk, and attitudes you stated in your own quoted words. Older chats catch up when memory is turned on.
- **The memory block.** A new chat first receives the earlier exchanges close in subject to your first message, word for word (long ones are cut), at most two per topic. What is left of `chat_memory_budget` goes to the topics of your recent chats, newest first (or by `chat_memory_order`). Your last conversation is always included, even minutes after it ended: until its topics are ready, its last two exchanges are quoted. Older chats are found by search when you refer to them; the agent opens a chat itself when it needs the details.
- **«In effect now»** (`states_under`). Your current states — a course of treatment, a trip, a release freeze — each a document in that folder with `type: state` in its header. They lead the memory and are loaded whole, on a size limit of their own (about 18,000 characters together); one that does not fit is named in a warning, never cut. `starts_at: <date>` keeps a state to its title until it begins, `expires_at: <date or date-time>` ends it; without `expires_at` it is open-ended. The agent keeps the states current from what you say in the chat, and asks before changing medicines, personal papers, bookings and money. Track something you want the agent to follow up on — a chore, an errand, a question to come back to — as a task instead (see the in-app guide, Tasks). Everyone who chats with the persona and can open the folder sees them, so keep states in a personal project.
- **Auto-recall** (`chat_recall_budget`). As the chat goes on, a message among its first ten that is close in subject to an earlier discussion brings in the original exchanges, at most two per topic, until the budget for the chat is used up. An exchange already quoted in the chat is not quoted again. Short messages (*thanks*, *ok*) are not compared.
- **What you see.** The persona list shows a brain for a persona with memory. Above the message that received it, the chat shows a memory group: **Persona memory** (the chats it received) and **Recalled** (exchanges brought in by auto-recall). Each entry opens its chat.
- **Membership.** A chat belongs to the memory of the persona selected in it; switching persona moves the whole chat to the new persona's memory, and Default takes it out. Deleted chats and chats marked **Unindexed** never count.
- **Prerequisite.** Memory runs on the `chat-recall` skill. If an administrator disables it, or the persona hides it with `allow` / `deny`, memory is off and the chat says why.

Sizing: the budget is counted as characters ÷ 4 × 0.85, about 1.5 tokens per Russian word and 1.3 per English word. A chat with three topics takes about 200 tokens, so `chat_memory_budget: 16000` holds about 80 such chats.

## Recipes

### Remembers your past chats

```yaml
---
chat_memory_budget: 8000
---
You are my thinking partner for this project...
```

Every new chat starts with the topics of your recent chats with this persona, so you can pick a thread up without retelling it.

### Personal assistant with circumstances and recall

```yaml
---
chat_memory_budget: 12000
chat_recall_budget: 2000
states_under: "[Now](doc:abc123)"
---
You are my personal assistant...
```

Memory, the current states from the `Now` folder, and verbatim recall of earlier exchanges on the same subject.

### Answers first, edits on request

```yaml
---
preload_defaults: false
skills: [main-read]
---
You are a researcher of this project. Answer from its documents and cite them.
```

Starts with reading only, so editing instructions stay out of the context. Nothing is hidden: when you say *"fix it"*, the agent loads the editing skill itself. Keep `main-read` in `skills` if the persona delegates research to subagents: a subagent gets only the tools active at that moment.

### Never edits

```yaml
---
deny: [main-edit]
---
You are a proofreader. Point out what to fix and quote the corrected text.
```

The editing tools are refused, not just discouraged. Reading stays available.

### Documents only

```yaml
---
allow: [main-*]
---
You are an editor of this project. You work with its documents only.
```

No web research, tables, sandbox or memory. Keep `main-read` inside `allow`: editing needs the exact text from a fresh read.

### A role that replaces the default agent

```yaml
---
base_prompt: false
keep_tool_trace: false
---
You are a game master running a text adventure set in this project's world...
```

The persona's text is the whole role. The lines every agent keeps stay: whose rights it acts with, and what counts as a landed change. Finished turns collapse to receipts, so a long session stays cheap.

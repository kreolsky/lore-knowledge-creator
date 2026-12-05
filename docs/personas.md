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
| `chat_memory_budget` | `0` (off) | Turns on conversation memory; the number is its size in tokens. Capped by the administrator (**Settings → Agent**, 32000 by default). |
| `chat_memory_order` | `recent` | `document` — chats under the current document come first, then the newest. |
| `chat_threads` | `0` (off) | How many topics you left open or put off lead the memory, as «Left open». Needs memory on. |
| `regimes_under` | none | Link or id of a folder of standing circumstances shown as «In effect now». Needs memory on. A link must be quoted. |
| `chat_recall_budget` | `0` (off) | Turns on auto-recall; the number is its size in tokens. Needs memory on. |

Skill visibility has one precedence for every name: **`deny` > `allow` > `skills`** — a ban always beats a permission. A skill is in one of three states: preloaded (named in `skills`, or a default skill), visible (the agent loads it on demand), or hidden (outside `allow` or in `deny`: not listed, not loadable, its tools refused). Two tools are not skills and ignore the lists: loading a skill, and the plain `web_search`.

Other keys are ignored. A wrong value falls back to the default and the chat shows a warning; a block that is not valid YAML is ignored whole and the persona runs on its full text. When the broken block mentions `chat_memory_budget` or `chat_recall_budget`, the chat says that memory or recall is off and why.

## Conversation memory

Memory lets a persona start each new chat knowing what you talked about with it before. It covers only your own chats with this persona, never another member's, and it is separate from the project memory of facts.

- **Topics.** In the background, each chat with the persona is split into topics: a title, the substance in a sentence or two, up to five facts tied to their messages, the kind of talk, how it ended, and attitudes you stated in your own quoted words. Older chats catch up when memory is turned on.
- **The memory block.** A new chat receives whole chats' topics, newest first (or by `chat_memory_order`), until `chat_memory_budget` is used up. Older chats are found by search when you refer to them; the agent opens a chat itself when it needs the details.
- **«Left open»** (`chat_threads: N`). The block opens with the N newest topics that ended open or put off in your recent chats, each with its date and source chat. Each is shown as it stood then, so the agent checks the newer chats before treating it as still open.
- **Closing a topic.** Tell the agent plainly that one of those topics is settled or no longer relevant, and it closes it: the topic is marked done or rejected and stops appearing in «Left open» from the next chat. The agent closes only on your explicit words, and only topics this chat received in «Left open». When it merely suspects a topic is settled, it asks you. A closed topic stays in history as a normal finished topic. If you later continue the original chat and the topic comes back to life, it is open again.
- **«In effect now»** (`regimes_under`). Standing circumstances — a course of treatment, a trip, a release freeze — each a document in that folder with `type: regime` and `expires_at: <date or date-time>` in its header. They lead the memory until they expire. The agent can add, change or end one from the chat. Everyone who chats with the persona and can open the folder sees them, so keep regimes in a personal project.
- **Auto-recall** (`chat_recall_budget`). Among the first five messages of a new chat, a message close in subject to an earlier discussion brings in the original exchanges word for word, at most two per topic. Short messages (*thanks*, *ok*) are not compared.
- **What you see.** The persona list shows a brain for a persona with memory. Above the message that received it, the chat shows a memory group: **Persona memory** (the chats it received), **Recalled** (exchanges brought in by auto-recall) and **Left open** (the topics received as open, with the ones closed in this chat struck through and their new status). Each entry opens its chat.
- **Membership.** A chat belongs to the memory of the persona selected in it; switching persona moves the whole chat to the new persona's memory, and Default takes it out. Deleted chats and chats marked **Unindexed** never count.
- **Prerequisite.** Memory runs on the `chat-recall` skill. If an administrator disables it, or the persona hides it with `allow` / `deny`, memory is off and the chat says why.

Sizing: the budget is counted as characters ÷ 4 × 0.85, about 1.5 tokens per Russian word and 1.3 per English word. A chat with three topics takes about 200 tokens, so `chat_memory_budget: 16000` holds about 80 such chats.

## Recipes

### Remembers your past chats

```yaml
---
chat_memory_budget: 8000
chat_threads: 5
---
You are my thinking partner for this project...
```

Every new chat starts with your recent chats with this persona and the five newest open questions. Say *"the pricing question is settled"* and the agent closes it, so the next chat no longer lists it.

### Personal assistant with circumstances and recall

```yaml
---
chat_memory_budget: 12000
chat_threads: 5
chat_recall_budget: 2000
regimes_under: "[Now](doc:abc123)"
---
You are my personal assistant...
```

Memory, open questions, the current circumstances from the `Now` folder, and verbatim recall of earlier exchanges on the same subject.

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

# Memory

Project memory is a set of facts extracted from the materials. Each fact is a separate document in the Memory folder of the system section. Each fact records which references it was taken from. When a fact is refined, the previous wording is kept in its history, and the agent checks against it during later consolidations.

The agent searches memory when answering questions about the project ("what did we decide about the economy?") and answers with links to the sources.

## Consolidation

The agent turns a document's references into memory facts. Run it by opening the document with the materials and asking: "consolidate memory for this document". By default the document and its whole subtree are processed.

What happens:

1. The agent takes the references one at a time. It reads long materials in parts.
2. For each portion it decides which facts are new, which repeat ones already known, and which refine or contradict them.
3. A refined or contradicted fact is rewritten in place, and the old wording stays in its history. Repeats are merged into the already known fact.
4. The agent moves on to the next portion, and so on to the end.

The process runs in the chat: you can follow it, correct the agent and answer its questions.

## Saving facts from a chat

Mid-conversation, say "save this to memory" (or "remember this"). The agent proposes the facts as one card: each fact with its title and text, and a note when it merges into or replaces a fact already known. Approve the card, or reject it with a comment on what to change. With "Auto" checked the facts are saved at once.

A saved fact cites the chat as its source and belongs to the chat's parent document: a search narrowed to that document finds it. If the chat has no parent document, the card warns that the facts will be found only by a project-wide search. The agent can also place a fact on other documents you name. A commentator cannot save facts.

## Going through your other chats

Ask "go through what is worth remembering from my chats". The agent lists the facts your chats in this project established: each with its date, the chat, your message it came up under and in how many chats it came up, the most repeated first. Facts close to one another, or to one already in memory, are shown together so you can say whether it is the same fact, a newer value or two different facts. Only what you approve is saved, with the chats it came from as its sources. A fact you decided on, either way, is not offered again; one you left undecided stays in the list.

- Only your own chats count, and only those with a persona whose [conversation memory](help:personas-rules-knowledge) is on. Deleted chats, "Unindexed" chats and messages you edited or deleted are left out. The chat you ask in is left out too.
- Facts are noted in the background, a few minutes after a chat pauses, so a chat you have just left may not be there yet. An old chat may have no facts until you continue it.
- Personal facts (life, tastes, feelings) are offered only when the persona's settings allow it with `memory_candidates_personal: true`.
- A fact may come from the agent's answer, not from your words; the agent checks the chat and says so.

## Tips

- Gather one call's or discussion's materials under one document before consolidating: facts are tied to their sources.
- Run consolidation again after new references are added.
- To search memory only, switch the "Search" tab to semantic mode and turn on "Memory only".
- To check a fact, ask the agent to open its sources: every fact links to the references it was taken from.

# Search

## Searching the project

The "Search" tab searches the project's documents, references and your chats:

- **Full-text** — search by words. Titles match by the start of a word, text by whole words. A document is found if its text has any of the words you typed; the best matches come first. Word forms are taken into account for Russian text only (for example, «миром» finds «мира»); in other languages a word must match as written. The "Substring" checkbox switches on a literal search for a fragment in titles and text, without word forms.
- **Semantic** — search by meaning, for when the wording is not remembered. "Memory only" keeps only [memory](help:memory) facts.
- **Chats** — your own chats in this project. Title matches come first (marked "title") and open the chat; content matches open the chat at the matched passage and briefly highlight it. Results are ranked by relevance alone. Chats marked "Unindexed" are found by title only. Chats of a document with "Hide this document's chats" on are not found from outside its subtree. Opening the Search tab from the Chat tab starts in this mode. In chat mode the search field is above the list of chats (see [Interface](help:interface)).

"In this document" limits any mode to the open document and its subtree. Opening a found document or reference keeps the Search tab open, so you can go through the results one by one. Coming back to the Search tab shows the previous results at the same scroll position, without searching again.

## Find and replace

Search and replace inside the open document. Press ⌘/Ctrl + F while the cursor is in the text: the "Find & Replace" tab opens in the right panel. It is a temporary tab: it disappears when you switch to another one and comes back on ⌘/Ctrl + F. If text was selected beforehand, it goes straight into the search field; pressing ⌘/Ctrl + F again replaces the field's content with the new selection.

The **Find** section:

- the search field; all matches are highlighted in the text;
- the "current / total" counter. "1000+" means there are more than a thousand matches and not all are highlighted;
- "Previous" and "Next" go to the previous and next match. Enter in the field searches forward, ⇧ + Enter backward, and further Enter presses keep stepping;
- "All" selects every match at once, and they can be edited together, like with multiple cursors;
- **Aa** — match case;
- **.\*** — search by regular expression;
- **Whole word** — don't find a word inside another word.

The **Replace** section is visible only to those who can edit the document:

- the replace field;
- "Replace" replaces the current match and moves to the next one;
- "Replace all" replaces every match at once.

In regular-expression mode the replacement can refer to the captured groups: `$1`, `$2`. In split view the search works in the column where the cursor is: in the document or in the reference. A replacement is an ordinary edit; ⌘/Ctrl + Z undoes it, and a whole "Replace all" undoes in one step.

The search also covers [table](help:tables) cells: their matches are counted and highlighted, "Next" and "Previous" step into the cell, and both replace buttons change cells too. Stepping starts from the cursor.

## Searching through the agent

The agent searches documents, references and memory itself; with the chat-recall [skill](help:skills) it also searches your other chats.

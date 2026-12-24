# HTML pages

An HTML page is a document that holds a web page instead of Markdown text: a dashboard, a calculator, an interactive chart, a small tool. It sits in the tree like any document, with its own icon.

## How to get one

- Ask the agent: "make an interactive page that…". It builds the page and saves it under the document you name.
- To turn an existing `.html` file into a page, attach the file in the chat and ask the agent to import it as a page.

A page is limited to 5 MB by default; the administrator can change the limit, and a refusal names it. If the server has no page hosting configured, the page says so instead of showing its content.

Asked to rework an existing page, the agent rewrites it in place: the page keeps its place in the tree, its links, notes and snapshots, and a snapshot is taken before the rewrite. With "Auto" unchecked, the rewrite waits for your confirmation like any other edit.

## Viewing and editing

The page runs in an isolated frame from a separate address, so its scripts cannot reach your Lore session or an outside service directly; outside data comes only through Lore (see "Live data from an outside API" below). If the page tries to open another address, Lore stops it and says so.

The page's toolbar:

- **Page / Source** — switches between the running page and its source. The source can be edited by those who can edit the document; an edit that would push the page over the limit is refused.
- **Publish** — publishes the page by a public link (copy the link, or revoke it). See [Access and publishing](help:access).
- **Download** — the page as an `.html` file, as is.
- **Fullscreen** — expands the page with its toolbar to the whole screen; the same button or Escape returns.

A page can also have export buttons of its own, for example "Download CSV": ask the agent to add one. They save the file for you and for guests on a public link.

A page has no child documents, but it can hold references. Notes are left on the whole page (see [Notes](help:notes)). Embedding a page into another document shows a link to it, not the page itself.

## Live data from an outside API

A page can load its own numbers from an outside service — site statistics, a billing balance, a monitoring API — with one of your [private keys](help:profile). A viewer picks an interval on the page, and it refreshes at once, without the agent.

How to set it up:

1. Save the service's key in [Profile settings](help:profile), "Private keys" section, and switch on "Available to the agent".
2. Ask the agent: "make a dashboard of site visits with my `metrika` key, with a choice of dates". It tries the request, writes the page and asks to connect the key.
3. Approve the card. It names the page, each address and the key. The card appears every time a new address is connected, even with "Auto" checked, and "allow for this chat" does not cover it. The charts then fill in by themselves; if the page was left waiting for more than about 10 minutes, reload it.

**Who sees the data.** Everyone who can open the page, guests on a public link included. They need no key of their own. Before you approve, make sure the data may be shown to all of them.

**What stays hidden.** The key and its base path never reach the page or the browser: Lore makes the request on the server and removes the key from the answer.

**What a page can request.** Only reading (GET), and only inside the connected address: the same server, the same path or one below it, and the same fixed parameters. A viewer can change only the values the page leaves open, such as dates. Anyone who can edit the page can change its requests within that address without a new card, so connect the narrowest address that is enough: with the site's or account's number in it, not the whole API.

**Whose key is used.** The key of the person who approved the card. Any member who can edit the page can connect their own key; an address already connected stays on its owner's key. The page keeps working on that key even after its owner leaves the project.

**How to disconnect.** In [Profile settings](help:profile), "Private keys" section, each key lists the pages that load data with it: press "Disconnect" twice. Requests with the key stop at once. Deleting the key disconnects all its pages; switching off "Available to the agent" pauses them until it is on again, but answers already received may still be shown for up to 5 minutes. Only the key's owner can disconnect it.

An answer is kept for 5 minutes, so the numbers can be that old. One answer is at most 5 MB, and one page makes at most 60 requests to outside services a minute. If data is missing, Lore shows the reason above the page: no permission yet, the key is unavailable, the service answered with an error. A downloaded copy of the page gets no live data.

## Published pages

A published page opens without side panels, as a bare page. If it loads live data, guests see that data too (see above). If the page declares a light or dark color scheme, it is shown in that scheme; your own theme returns when you leave it.

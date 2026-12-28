# Profile settings

Opened from the header. Sections: Profile, Agent, MCP, Private keys, Colors, Sound; the section you used last opens again.

## Profile

Name, email, password and the Quick Lock PIN for the [screen and page lock](help:pin-lock). The Lore version is shown here too.

## Agent

Your own values for eight agent settings, for all your projects: memory of past chats, the four recall settings (size, on how many first messages, how many times per chat, what is searched for), memory order, "Keep tool trace" and "Preload default skills". What each one does is described in [Personas and rules](help:personas-rules-knowledge).

- An empty field, or "default (…)" in a list, means the administrator's value; it is shown greyed.
- A persona that sets the same setting overrides yours.
- "max" next to a number is the administrator's ceiling; a larger number is not accepted.
- `0` in "Memory of past chats, tokens" turns memory off.
- The arrow button returns a setting to its default.

## MCP

MCP servers that the administrator or your group's moderator connected for the chat agent (see [Chat and the agent](help:chat-agent)). Each server says what it needs:

- **your own key** — paste the key in the field. It is stored encrypted, never shown again, and sent only to the server's address. Lore checks the connection at once: "Connected, tools: N", or why it failed (key rejected, server unreachable, not an MCP server) together with what the server itself answered, so you can tell a wrong key from a server that refuses Lore before reading it. "get the key" leads to where the service issues keys;
- **a shared key** — set by the administrator; until it is set, the server is not connected;
- **no key** — connected as is.

"Check connection" inside a server repeats that check at any time with the stored key, so you can see whether a server answers without entering the key again. It also works for a shared key and for a server without a key.

The switch on a server turns it off for you only. If the server's address changes, you are asked to enter the key again.

## Private keys

Your API keys for other services, which the agent can use on your behalf — "check the billing with my key" — and which an [HTML page](help:html-pages) can use to show live data. The value is stored encrypted and never shown again; the agent sees only the key's name, description and hosts.

Paste what the service gave you into the key field — the key itself, a `Basic …` or `Bearer …` line, or a JSON fragment of a config — and the form fills in what it recognises: the way of signing in and, from a config, the server. Check them before saving.

A key has:

- **name** and **description** — the description tells the agent what the key is for;
- **value** — leave the field empty when editing to keep the stored key;
- **hosts** — where the key may be sent: the server name from the API address (for `https://api.openai.com/v1/…` it is `api.openai.com`), with a port only if it is not 443. `*.example.com` covers all subdomains; list `example.com` itself separately;
- **how it is passed** — Bearer, X-API-Key, Basic (enter `login:password`), in the URL as a query parameter, or custom: your own header, with `{{value}}` replaced by the key and `{{value_b64}}` by its base64;
- **base path** (in Advanced) — for a service whose secret is the address itself: the hidden start of the address, at least 16 characters, for example `/x7f3d9a2b1c4e6f80/`. The agent never sees it; it writes the rest of the address and the server adds this part to every call. Stored encrypted like the value and never shown again. A key may consist of the base path alone, with no value: a webhook address, called without a key. Leave the field empty when editing to keep the stored one; to change the hosts, enter the key again, and the base path too if it is still needed: left empty, the stored one is dropped;
- **Writes without asking** — the agent sends data with this key without an approval card, even with "Auto" unchecked;
- **Available to the agent** — the switch that lets the agent, and the pages connected to the key, use it.

What the agent can do with a key: send requests to the key's hosts only, over HTTPS (plain HTTP works only for local network addresses the administrator allowed). Reading requests (GET, HEAD) run at once — also to an address that acts on a GET, so a webhook with a base path runs without asking; a request that sends data asks your approval, unless "Auto" is checked, you chose "allow for this chat" for this key, or the key has "Writes without asking" on. A request can carry a file of up to 50 MB from the sandbox. Redirects are not followed, and the key's value and base path are removed from everything the agent reads back. External agents connected through an API key (see [External agent (MCP)](help:external-agent)) never get your keys.

### Pages that use a key

An [HTML page](help:html-pages) can load live data with your key after you approve it on a card in the chat. Everyone who can open the page then sees that data, guests on a public link included, but never the key. Under each key, "Pages that load data with this key" lists these pages with the connected address; "Disconnect" (press twice) stops the page's requests with your key at once. The list also keeps pages of projects you have left, so you can always disconnect them. Deleting a key disconnects all its pages.

If a key no longer decrypts (for example, after a restore from backup), it is marked "Re-enter key".

## Colors

Recolors the theme that is on now: background, text, accent, status and highlight colors. Each theme keeps its own colors; every color resets on its own, "Reset all" returns the whole theme to its defaults. A color with low contrast against its background shows a warning. "Export" saves both themes' colors as a JSON file, "Import" restores them from such a file. Your colors are kept in your account and are not applied on public pages.

## Sound

The sound played when the agent finishes a turn or asks you to confirm a change: one of four built-in sounds (Chime, Pop, Bell, Soft), each with a "Play" button, or "My sound" — your own audio file up to 500 KB; short sounds work best. Your choice follows you to every device. The sound itself is turned on per project in the "Settings" tab, "Interface" section (see [Chat and the agent](help:chat-agent)).

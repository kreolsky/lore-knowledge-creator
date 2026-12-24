---
name: secrets
description: Use when the task needs one of the user's personal API keys saved in the cabinet, or an html page or dashboard has to show live data from an outside API. «вызови API с моим ключом», «запроси через мой токен», «личный ключ»; «живой дашборд по API»; use my key, call the API with my key.
tools:
  - list_secrets
  - http_request
  - connect_page_data
---

# Personal keys

The user keeps personal API keys in Lore's cabinet (settings). You see each key's
name, description and bound hosts — never its value; `http_request` injects it
server-side. Asking the user to paste a key into the chat is always wrong.

A row with `hidden_base_path: true` also carries a hidden start of the address that
you never see: write the URL as host plus the service's own path,
`https://host/export/daily`; the server inserts the hidden part. Where a result shows
`[secret]` in an address, call it with that part left out. Such a row may hold no
value at all (a webhook): then the call carries the address alone.

## Flow

1. `list_secrets` — the enabled keys.
2. `http_request` with `secret` (the name) and a `url` on one of that row's hosts.

GET and HEAD run without an ask. Every other method asks the user on an approval card
unless they waived it (auto mode, «allow in this chat» for this key, or the key's own
«don't ask» setting) — just make the call; plan writes as discrete, named calls. Data goes
in a body, so a call that sends data is a POST.

A 3xx is returned, not followed: read its `Location` and decide; never assume it was
applied. A large or binary response → `save: true`.

## A page with live data

An html page can load its own numbers from an API: the viewer picks an interval, the
page refreshes at once, with no agent and no pasted data. The page names its queries,
Lore calls the API with the user's key, and the key never reaches the page. GET only.

1. Try the call with `http_request` until the answer holds what the page needs.
2. Write the page with `create_document` (`node_type="html"`). Its head loads `lore.js`
   by the full url listed first among the pinned libraries in the `create_document`
   description. Each query is declared once; a `{variable}` stands only as a whole
   query-parameter value and is a string of at most 200 characters. Make variables only
   of what a viewer picks and write everything else, metrics included, literally.
3. `connect_page_data` with the page's id and, per API, the key and the fixed start of
   the address, including the parameter that says whose data it is. The user approves
   one card for all of them. A new chart over the same address needs no new call.

```html
<script src="…/lib/lore@1/lore.js"></script>
<script type="application/lore-queries">
{"visits": {"url": "https://api-metrika.yandex.net/stat/v1/data?ids=123&metrics=ym:s:visits&dimensions=ym:s:date&date1={from}&date2={to}"}}
</script>
<input type="date" id="from"> <input type="date" id="to">
<p id="total"></p><small id="at"></small>
<script>
  const el = (id) => document.getElementById(id)
  const day = (ago) => new Date(Date.now() - ago * 864e5).toISOString().slice(0, 10)
  el('from').value = day(7); el('to').value = day(0)
  let latest = 0
  async function load() {
    const mine = ++latest
    el('total').textContent = el('at').textContent = ''
    const { data, fetchedAt } = await lore.query('visits', { from: el('from').value, to: el('to').value })
    if (mine !== latest) return
    el('total').textContent = data.totals[0]
    el('at').textContent = 'as of ' + new Date(fetchedAt).toLocaleString()
  }
  el('from').onchange = el('to').onchange = load
  load()
</script>
```

Here the source is `{"secret": "metrika", "address": "https://api-metrika.yandex.net/stat/v1/data?ids=123"}`.
`data` is the parsed JSON (or text), up to 5 MB, and is cached for 5 minutes, so show
`fetchedAt`. Lore itself shows the viewer why data is missing; the page needs no error
text of its own. Clear the old numbers before each query, as `load` does, so a failed one
leaves the place empty, and draw an answer only if no newer query has started. When a
query fails, check that its url starts with the connected address.

## When the call fails

- 404 naming the secret: no enabled key by that name — re-run `list_secrets`; the
  user may have renamed or disabled it.
- 409 asking to re-enter the key: the stored value can no longer be decrypted — tell
  the user to re-enter it in the cabinet.
- 403 naming the host binding: not retryable with other arguments — tell the user to
  rebind the key to that host in the cabinet.

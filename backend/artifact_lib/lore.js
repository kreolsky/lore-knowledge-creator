// `lore.query(name, vars)` for an html page served by Lore (SYSTEM: page-live-data).
// The page has no network of its own: a query goes through a MessagePort to the
// Lore window that frames the page, and the server calls the API.
//
// The frame sends the port once, in a window message {type: 'lore:port'}.
// Over the port:  page → Lore  {id, name, vars}
//                 Lore → page  {id, ok: true, data, fetchedAt} | {id, ok: false, code, message}
(() => {
  'use strict'
  const PORT_WAIT_MS = 10000
  const pending = new Map()
  let port = null
  let refused = null
  let nextId = 1

  const failure = (code, message) => Object.assign(new Error(message), { code })

  const settle = ({ data: answer }) => {
    const waiting = pending.get(answer.id)
    if (!waiting) return
    pending.delete(answer.id)
    if (answer.ok) waiting.resolve({ data: answer.data, fetchedAt: answer.fetchedAt })
    else waiting.reject(failure(answer.code, answer.message || answer.code))
  }

  window.addEventListener('message', (event) => {
    if (port || event.source !== window.parent) return
    if (!event.data || event.data.type !== 'lore:port' || !event.ports[0]) return
    port = event.ports[0]
    refused = null
    port.onmessage = settle
    for (const { request } of pending.values()) port.postMessage(request)
  })

  const giveUp = () => {
    if (port) return
    refused = failure('outside_lore', 'live data works only inside Lore')
    for (const { reject } of pending.values()) reject(refused)
    pending.clear()
  }
  const startWaiting = () => setTimeout(giveUp, PORT_WAIT_MS)
  if (document.readyState === 'complete') startWaiting()
  else window.addEventListener('load', startWaiting)

  const query = (name, vars = {}) => new Promise((resolve, reject) => {
    if (refused) {
      reject(refused)
      return
    }
    const request = {
      id: nextId++,
      name: String(name),
      vars: Object.fromEntries(Object.entries(vars).map(([key, value]) => [key, String(value)])),
    }
    pending.set(request.id, { request, resolve, reject })
    if (port) port.postMessage(request)
  })

  window.lore = Object.freeze({ query })
})()

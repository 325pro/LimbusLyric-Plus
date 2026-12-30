'use strict'

const api = globalThis.browser || chrome
// Older Chromium MV3 bindings only support callbacks.
function callApi(owner, method, ...args) {
  if (globalThis.browser) return owner[method](...args)
  return new Promise((resolve, reject) => {
    owner[method](...args, result => {
      const error = api.runtime.lastError
      if (error) reject(new Error(error.message))
      else resolve(result)
    })
  })
}

const headers = { 'Content-Type': 'application/json', 'X-Wuxian-Web-Bridge': 'wuxian-web-v1' }
async function getPort() {
  const { wuxian_port: port } = await callApi(api.storage.local, 'get', { wuxian_port: 14569 })
  return Number.isInteger(port) && port >= 1024 && port <= 65535 ? port : 14569
}

async function request(action, port, state) {
  const controller = new AbortController()
  const timeout = setTimeout(() => controller.abort(), 2400)
  try {
    const response = await fetch('http://127.0.0.1:' + port + '/api/web/' + action, {
      method: state ? 'POST' : 'GET', headers, body: state ? JSON.stringify(state) : undefined,
      credentials: 'omit', redirect: 'error', cache: 'no-store', keepalive: action === 'close',
      signal: controller.signal
    })
    if (!response.ok) throw new Error('Bridge unavailable')
    return await response.json()
  } finally { clearTimeout(timeout) }
}

// Session storage survives service worker suspension. Never store titles or browsing history.
const sessions = new Map()
async function readSession(key) {
  if (sessions.has(key)) return sessions.get(key)
  try {
    if (api.storage.session) return (await callApi(api.storage.session, 'get', key))[key]
  } catch { /* Session storage can be unavailable in private browsing. */ }
}
async function saveSession(key, value) {
  if (value) sessions.set(key, value)
  else sessions.delete(key)
  try {
    if (!api.storage.session) return
    if (value) await callApi(api.storage.session, 'set', { [key]: value })
    else await callApi(api.storage.session, 'remove', key)
  } catch { /* Keep using the in-memory tab map. */ }
}

const pending = new Map()
function serial(tab, operation) {
  const job = (pending.get(tab) || Promise.resolve()).then(operation).catch(() => ({ ok: false }))
  pending.set(tab, job)
  job.then(() => { if (pending.get(tab) === job) pending.delete(tab) })
  return job
}

async function updateTab(tab, action, payload) {
  const key = 'bridge:' + tab
  const previous = await readSession(key)
  const id = payload?.tab_id
  if (action === 'close' && (!previous || (id && previous.id !== id))) return { ok: true }
  const port = await getPort()
  if (previous && (action === 'close' || previous.port !== port || previous.id !== id)) {
    await saveSession(key, null)
    await request('close', previous.port, { tab_id: previous.id }).catch(() => {})
  }
  if (action === 'close') return { ok: true }
  if (!previous || previous.id !== id || previous.port !== port) {
    await saveSession(key, { id, port })
  }
  return request('state', port, payload)
}

api.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.id !== api.runtime.id) return
  const { action, payload } = message
  if (action === 'status' && (!sender.tab || sender.frameId === 0)) {
    getPort().then(port => request('status', port)).then(
      status => reply(sender.tab ? { ok: true, blocked_by_lock: status.blocked_by_lock } : { ok: true, status }), () => reply({ ok: false })
    )
    return true
  }
  if (!sender.tab || sender.frameId !== 0 || !['state', 'close'].includes(action) ||
      !/^[0-9a-f]{32}$/.test(payload?.tab_id)) return
  const tab = sender.tab.id
  serial(tab, () => updateTab(tab, action, payload)).then(reply)
  return true
})

api.tabs.onRemoved.addListener(tab => {
  void serial(tab, () => updateTab(tab, 'close'))
})

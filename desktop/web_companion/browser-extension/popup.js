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

const el = id => document.getElementById(id)
const toggle = el('toggle')
let tabId
let refreshing = false
let canInject = false
let takeover = false
let changing = false
let shownOverride

function showTab(tab) {
  const available = Boolean(tab?.available)
  takeover = !tab && canInject
  el('apply').disabled = !available
  el('reset').disabled = !available
  const identity = JSON.stringify([tab?.route, tab?.override])
  if (identity !== shownOverride) {
    shownOverride = identity
    el('title').value = tab?.override?.title || ''
    el('singer').value = tab?.override?.artist || ''
  }
  el('site').textContent = tab?.site || (canInject ? '当前页未接入伴侣' : '浏览器限制访问')
  toggle.disabled = !available && !takeover
  toggle.setAttribute('aria-pressed', String(available && tab.enabled))
  toggle.textContent = takeover ? '接管当前网页' : !available ? '待机' : tab.enabled ? '已开启 · 关闭' : '开启联动'
}
async function refresh() {
  if (refreshing) return
  refreshing = true
  try {
    const reply = await callApi(api.runtime, 'sendMessage', { action: 'status' })
    const status = reply?.status
    const online = Boolean(status?.listening)
    el('lock').hidden = !status?.blocked_by_lock
    el('status').classList.toggle('online', online)
    el('status').textContent = online ? '桌面已连接' : '桌面离线'
    el('source').textContent = status?.player_name || '桌面端当前曲目'
    el('song').textContent = status?.title || (online ? '等待网页播放' : '请打开无限歌词')
    el('artist').textContent = status?.connected ?
      [status.artist, status.is_playing ? '播放中' : '已暂停'].filter(Boolean).join(' · ') : ''
  } catch {
    el('lock').hidden = true
    el('status').textContent = '连接失败'
    el('status').classList.remove('online')
  } finally { refreshing = false }
}
async function queryTab() {
  if (changing) return
  let tab
  try { tab = await callApi(api.tabs, 'sendMessage', tabId, { action: 'queryTab' }) } catch { /* No collector yet. */ }
  if (!changing) showTab(tab)
}
toggle.addEventListener('click', async () => {
  changing = true
  toggle.disabled = true
  try {
    if (takeover) {
      const options = { target: { tabId }, files: ['content.js'] }
      if (globalThis.browser) await api.scripting.executeScript(options)
      else await callApi(api.scripting, 'executeScript', options)
    }
    const enabled = takeover || toggle.getAttribute('aria-pressed') !== 'true'
    showTab(await callApi(api.tabs, 'sendMessage', tabId, { action: 'toggleTab', enabled }))
    el('hint').textContent = enabled ? '已开启，检测到媒体播放后将同步。' : '当前标签页已停止联动。'
  } catch {
    showTab(null)
    el('hint').textContent = '无法接管此页面，请确认浏览器允许扩展访问该站点。'
  } finally { changing = false }
  setTimeout(refresh, 300)
})
async function setOverride(reset) {
  if (changing) return
  const title = reset ? '' : el('title').value.trim()
  if (!reset && !title) { el('title').focus(); return }
  changing = true
  try {
    const tab = await callApi(api.tabs, 'sendMessage', tabId, {
      action: 'setOverride', title, artist: reset ? '' : el('singer').value.trim()
    })
    if (!tab?.available) throw new Error('Unavailable')
    shownOverride = undefined
    showTab(tab)
    el('hint').textContent = reset ? '已恢复自动识别。' : '已应用到当前页，切换视频后恢复自动识别。'
    setTimeout(refresh, 350)
  } catch {
    el('hint').textContent = '当前页无法应用搜词设置，请先接管网页或刷新视频页。'
  } finally { changing = false }
}
el('override').addEventListener('submit', event => {
  event.preventDefault()
  void setOverride(false)
})
el('reset').addEventListener('click', () => { void setOverride(true) })
el('settings').addEventListener('submit', async event => {
  event.preventDefault()
  const port = el('port').valueAsNumber
  if (!Number.isInteger(port) || port < 1024 || port > 65535) return
  await callApi(api.storage.local, 'set', { wuxian_port: port })
  el('hint').textContent = '已保存，正在连接 127.0.0.1:' + port
  void refresh()
})
async function init() {
  const [tab] = await callApi(api.tabs, 'query', { active: true, currentWindow: true })
  tabId = tab?.id
  canInject = Boolean(api.scripting?.executeScript && /^https?:\/\//i.test(tab?.url || ''))
  el('port').value = (await callApi(api.storage.local, 'get', { wuxian_port: 14569 })).wuxian_port
  void queryTab()
  void refresh()
  setInterval(() => { void refresh(); void queryTab() }, 2000)
}
void init()

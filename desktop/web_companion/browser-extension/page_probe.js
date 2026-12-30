// Page-world media adapter. No extension API, storage or network access.
(() => {
  'use strict'
  const nonce = document.currentScript?.dataset.wuxianNonce
  if (!/^[0-9a-f]{32}$/.test(nonce)) return
  const audio = new Set()
  try {
    const play = HTMLMediaElement.prototype.play
    HTMLMediaElement.prototype.play = function (...args) {
      const result = Reflect.apply(play, this, args)
      if (this.tagName === 'AUDIO') {
        audio.delete(this)
        audio.add(this)
        if (audio.size > 8) audio.delete(audio.values().next().value)
      }
      return result
    }
  } catch { /* Frozen prototypes still allow sampling. */ }

  function bgmName(state) {
    const data = state?.videoData
    if (data?.bvid && location.pathname.startsWith('/video/BV') &&
        !location.pathname.includes(data.bvid)) return ''
    const info = data?.bgm_info || state?.bgm_info || state?.videoInfo?.bgm_info || data?.rights?.bgm_info
    return String((Array.isArray(info) ? info[0] : info)?.music_title || '').trim().slice(0, 512)
  }
  function active(kind) {
    const selector = kind === 'video' ? 'video, bwp-video' : kind === 'audio' ? 'audio' : 'audio, video, bwp-video'
    const container = kind === 'video' && document.querySelector('.bpx-player-container, .bpx-player')
    const nodes = [...(container || document).querySelectorAll(selector)]
    if (kind !== 'video') nodes.push(...[...audio].reverse())
    const usable = nodes.filter(el => !el.error && Number.isFinite(el.currentTime) &&
      typeof el.paused === 'boolean' && (el.localName === 'bwp-video' || el.currentSrc || el.src || el.readyState || !el.paused))
    return usable.find(el => !el.paused && !el.ended) ||
      usable.find(el => !el.ended && el.currentTime > 0) || usable[0]
  }
  window.addEventListener('message', event => {
    const msg = event.data
    if (event.source !== window || msg?.channel !== 'wuxian:probe' || msg.nonce !== nonce) return
    try {
      const node = active(msg.kind)
      if (msg.action === 'play' || msg.action === 'pause') {
        if (node && typeof node[msg.action] === 'function') node[msg.action]()?.catch?.(() => {})
        return
      }
      if (msg.action !== 'sample') return
      const session = navigator.mediaSession
      const meta = session?.metadata
      const media = node && {
        currentTime: node.currentTime, duration: node.duration, paused: node.paused,
        ended: !!node.ended, playbackRate: node.playbackRate, tag: node.localName,
        controllable: typeof node.play === 'function' && typeof node.pause === 'function'
      }
      const mediaSession = {
        title: meta?.title || '', artist: meta?.artist || '', album: meta?.album || '',
        artwork: Array.from(meta?.artwork || [], art => ({ src: art.src })).slice(-4),
        playbackState: session?.playbackState || 'none'
      }
      const bgm = /(^|\.)bilibili\.com$/.test(location.hostname) ? bgmName(window.__INITIAL_STATE__) : ''
      window.postMessage({ channel: 'wuxian:sample', nonce, seq: msg.seq, media, mediaSession, bgm }, location.origin)
    } catch { /* The isolated collector can still read the DOM. */ }
  })
})()

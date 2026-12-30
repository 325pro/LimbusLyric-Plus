// ==UserScript==
// @name         无限歌词网页听歌伴侣 (WuxianLyric Web Bridge)
// @namespace    https://github.com/325pro/WuxianLyric
// @version      1.0.0
// @description  将当前网页歌曲和播放进度发送到本机无限歌词，视频页面可按需开启。
// @author       325pro (无限歌词 WuxianLyric)
// @license      GPL-3.0-or-later
// @homepageURL  https://aiwuxian.cc/app/
// @supportURL   https://github.com/325pro/WuxianLyric/issues
// @icon         https://aiwuxian.cc/app/app_logo_256.png
// @run-at       document-start
// @noframes
// @match        *://music.163.com/*
// @match        *://y.qq.com/*
// @match        *://kugou.com/*
// @match        *://www.kugou.com/*
// @match        *://kuwo.cn/*
// @match        *://www.kuwo.cn/*
// @match        *://open.spotify.com/*
// @match        *://music.youtube.com/*
// @match        *://music.apple.com/*
// @match        *://soundcloud.com/*
// @match        *://www.soundcloud.com/*
// @match        *://bilibili.com/*
// @match        *://www.bilibili.com/*
// @match        *://youtube.com/*
// @match        *://www.youtube.com/*
// @match        *://music.douyin.com/*
// @match        *://qishui.douyin.com/*
// @match        *://music.migu.cn/*
// @match        *://music.91q.com/*
// @match        *://*.bandcamp.com/*
// @match        *://deezer.com/*
// @match        *://www.deezer.com/*
// @match        *://listen.tidal.com/*
// @match        *://douyin.com/*
// @match        *://www.douyin.com/*
// @grant        GM_xmlhttpRequest
// @grant        GM_getValue
// @grant        GM_setValue
// @grant        GM_registerMenuCommand
// @grant        GM.xmlHttpRequest
// @grant        GM.getValue
// @grant        GM.setValue
// @grant        GM.registerMenuCommand
// @grant        unsafeWindow
// @connect      127.0.0.1
// @connect      localhost
// ==/UserScript==

(() => {
  'use strict'
  if (window.top !== window) return
  const manualInjection = false
  const trackedAudio = new Set()
  // Capture detached new Audio() players before the site's startup scripts run.
  try {
    const page = typeof unsafeWindow !== 'undefined' && unsafeWindow || window
    const proto = page.HTMLMediaElement.prototype
    const play = proto.play
    function rememberPlay(...args) {
      const result = Reflect.apply(play, this, args)
      try {
        if (this.tagName === 'AUDIO') {
          trackedAudio.delete(this)
          trackedAudio.add(this)
          if (trackedAudio.size > 8) trackedAudio.delete(trackedAudio.values().next().value)
        }
      } catch { /* Playback must not depend on access to the page's objects. */ }
      return result
    }
    proto.play = typeof exportFunction === 'function' ? exportFunction(rememberPlay, page) : rememberPlay
  } catch { /* Restricted script worlds still have the DOM and MediaSession. */ }

  function bgmName(state) {
    const data = state?.videoData
    if (data?.bvid && location.pathname.startsWith('/video/BV') &&
        !location.pathname.includes(data.bvid)) return ''
    const info = data?.bgm_info || state?.bgm_info || state?.videoInfo?.bgm_info || data?.rights?.bgm_info
    return String((Array.isArray(info) ? info[0] : info)?.music_title || '').trim().slice(0, 512)
  }
  function samplePage() {
    try {
      const page = typeof unsafeWindow !== 'undefined' && unsafeWindow || window
      const session = page.navigator.mediaSession
      const bgm = profile.id === 'bilibili' ? bgmName(page.__INITIAL_STATE__) : ''
      const media = profile.video && (page.document.querySelector('.bpx-player-container bwp-video, .bpx-player video') ||
        page.document.querySelector('bwp-video, video'))
      return { media, bgm, mediaSession: { title: session?.metadata?.title, artist: session?.metadata?.artist,
        album: session?.metadata?.album, artwork: session?.metadata?.artwork, playbackState: session?.playbackState } }
    } catch { return null }
  }
  function promptOverride() {
    if (!syncRoute()) return
    const title = prompt('为当前页指定搜词歌名（留空恢复自动识别）', override?.title || '')
    if (title === null) return
    const artist = title.trim() ? prompt('歌手（可选）', override?.artist || '') : ''
    if (artist !== null) setOverride(title, artist)
  }
  function bindOverrideMenu(button) {
    button.addEventListener('contextmenu', event => {
      if (!event.isTrusted) return
      event.preventDefault()
      promptOverride()
    })
  }
  let port = 14569
  const validPort = value => Number.isInteger(value) && value >= 1024 && value <= 65535
  async function readPort() {
    const methods = [
      () => GM_getValue('wuxian_port', 14569),
      () => GM.getValue('wuxian_port', 14569),
      () => localStorage.getItem('wuxian_port')
    ]
    for (const read of methods) {
      try {
        const value = Number(await read())
        if (validPort(value)) return value
      } catch { /* Try the next storage API. */ }
    }
    return 14569
  }
  async function choosePort() {
    const input = prompt('请输入桌面端网页桥接端口（1024–65535）', String(port))
    if (input === null) return
    const value = Number(input)
    if (!validPort(value)) return alert('端口应为 1024 到 65535 之间的整数')
    if (value === port) return
    closeTab()
    port = value
    schedule(0)
    for (const save of [
      () => GM_setValue('wuxian_port', value),
      () => GM.setValue('wuxian_port', value),
      () => localStorage.setItem('wuxian_port', String(value))
    ]) {
      try { await save(); return } catch { /* Try the next storage API. */ }
    }
    alert('无法保存端口，本次页面仍使用新端口。')
  }
  async function initControls() {
    port = await readPort()
    for (const [label, handler] of [
      ['设置无限歌词本地端口', choosePort],
      ['为当前页指定歌名/歌手（手书/二创）', promptOverride]
    ]) {
      try {
        if (typeof GM_registerMenuCommand === 'function') await GM_registerMenuCommand(label, handler)
        else if (typeof GM !== 'undefined' && GM.registerMenuCommand) await GM.registerMenuCommand(label, handler)
      } catch { /* Some managers have no script menus. */ }
    }
  }
  async function post(action, payload) {
    const url = 'http://127.0.0.1:' + port + '/api/web/' + action
    const headers = { 'Content-Type': 'application/json', 'X-Wuxian-Web-Bridge': 'wuxian-web-v1' }
    const method = action === 'status' ? 'GET' : 'POST'
    const data = JSON.stringify(payload)
    const request = typeof GM_xmlhttpRequest === 'function' ? GM_xmlhttpRequest :
      typeof GM !== 'undefined' && GM.xmlHttpRequest ? options => GM.xmlHttpRequest(options) : null
    if (request) {
      return new Promise((resolve, reject) => {
        const onload = response => {
          try {
            if (response.status !== 200) throw new Error('Bridge unavailable')
            resolve(JSON.parse(response.responseText))
          } catch (error) { reject(error) }
        }
        const pending = request({
          url, method, headers, data, anonymous: true, timeout: 2500,
          onerror: reject, ontimeout: reject, onabort: reject, onload
        })
        // GM4 managers may provide a Promise instead of firing the legacy callbacks.
        if (pending?.then) pending.then(response => { if (response) onload(response) }, reject)
      })
    }
    const controller = new AbortController()
    const timeout = setTimeout(() => controller.abort(), 2500)
    try {
      const response = await fetch(url, { method, headers, body: data, keepalive: action === 'close',
        credentials: 'omit', redirect: 'error', signal: controller.signal })
      return await response.json()
    } finally { clearTimeout(timeout) }
  }

  // Shared collector for the userscript and MV3 content script.
  const profiles = {
    'music.163.com': {
      id: 'netease', name: '网易云音乐', root: '.m-playbar',
      title: '.words .name, .words a[data-res-action="log"]', artist: '.words .by',
      cover: '.head img', time: '.time', toggle: '.btns .ply', playing: '.pas',
      next: '.btns .nxt', previous: '.btns .prv'
    },
    'y.qq.com': {
      id: 'qq', name: 'QQ音乐', title: '.song_info__name a, .player_music__info a:first-child, .js_song_name',
      artist: '.song_info__singer, .player_music__info a:nth-child(2), .js_singer_name',
      cover: '.song_info__cover img, .song_info__pic', time: '.player_music__time',
      toggle: '.btn_big_play, .btn_big_play--pause, .js_play', playing: '.btn_big_play--pause, .btn_big_play_pause',
      next: '.btn_big_next, .js_next', previous: '.btn_big_prev, .js_prev'
    },
    'kugou.com': {
      id: 'kugou', name: '酷狗音乐', title: '#songName, .audioName .songName, .audioName',
      artist: '#singerName, .audioName .singerName', cover: '#audioImg, .audioImg img',
      position: '#currentTime, .currentTime', duration: '#totalTime, .totalTime',
      toggle: '#toggle, .playSong, .pauseSong', playing: '.pauseSong, .pause, .playing',
      next: '#next, .nextSong', previous: '#prev, .prevSong'
    },
    'kuwo.cn': {
      id: 'kuwo', name: '酷我音乐', title: '.player .song_name, .playInfo .name, .play-bar .songName',
      artist: '.player .artist, .playInfo .artist, .player .singer', cover: '.player .cover img, .playInfo img',
      time: '.player .time, .playTime', toggle: '.player .icon-play, .player .icon-pause, .playControl .play',
      playing: '.icon-pause, .playing', next: '.player .icon-next, .playControl .next',
      previous: '.player .icon-prev, .playControl .prev'
    },
    'open.spotify.com': {
      id: 'spotify', name: 'Spotify', title: '[data-testid="context-item-link"]',
      artist: '[data-testid="context-item-info-artist"]', cover: '[data-testid="cover-art-image"]',
      position: '[data-testid="playback-position"]', duration: '[data-testid="playback-duration"]',
      toggle: '[data-testid="control-button-playpause"]', next: '[data-testid="control-button-skip-forward"]',
      previous: '[data-testid="control-button-skip-back"]'
    },
    'music.youtube.com': {
      id: 'youtube_music', name: 'YouTube Music', root: 'ytmusic-player-bar', video: true,
      title: '.title', artist: '.byline a:first-child, .subtitle a:first-child', cover: 'img.image, .thumbnail img',
      time: '.time-info', toggle: '#play-pause-button', next: '.next-button', previous: '.previous-button'
    },
    'music.apple.com': {
      id: 'apple', name: 'Apple Music', title: '.web-chrome-playback-lcd__song-name, .lcd-meta__primary',
      artist: '.web-chrome-playback-lcd__artist-name, .lcd-meta__secondary a',
      cover: '.web-chrome-playback-lcd img, .lcd-artwork img', position: '.playback-clock__current-time',
      duration: '.playback-clock__duration', toggle: '.playback-play__play, .playback-play__pause',
      playing: '.playback-play__pause', next: '.playback-controls__next', previous: '.playback-controls__previous'
    },
    'soundcloud.com': {
      id: 'soundcloud', name: 'SoundCloud', root: '.playControls',
      title: '.playbackSoundBadge__titleLink', artist: '.playbackSoundBadge__lightLink',
      cover: '.playbackSoundBadge__avatar .sc-artwork', position: '.playbackTimeline__timePassed',
      duration: '.playbackTimeline__duration', toggle: '.playControl', playing: '.playing',
      next: '.skipControl__next', previous: '.skipControl__previous'
    },
    'music.douyin.com': {
      id: 'qishui', name: '汽水音乐', title: '.song-name, .player-title', artist: '.artist-name, .singer-name'
    },
    'music.migu.cn': {
      id: 'migu', name: '咪咕音乐', title: '.player-song, .song-name', artist: '.player-singer, .singer-name',
      next: '.player-next, .btn-next', previous: '.player-prev, .btn-prev'
    },
    'music.91q.com': {
      id: 'qianqian', name: '千千音乐', title: '.song-name, .play-title', artist: '.artist-name, .play-artist',
      next: '.player-next', previous: '.player-prev'
    },
    'bandcamp.com': {
      id: 'bandcamp', name: 'Bandcamp', title: '.inline_player .title, .trackTitle', artist: '#name-section a',
      cover: '#tralbumArt img', toggle: '.inline_player .playbutton', playing: '.playing',
      next: '.inline_player .nextbutton', previous: '.inline_player .prevbutton'
    },
    'deezer.com': {
      id: 'deezer', name: 'Deezer', title: '[data-testid="current_track_title"], .player-track-title',
      artist: '[data-testid="current_track_artist"], .player-track-artist',
      next: '[data-testid="next_track_button"]', previous: '[data-testid="prev_track_button"]'
    },
    'listen.tidal.com': {
      id: 'tidal', name: 'TIDAL', title: '[data-test="now-playing-track-title"]',
      artist: '[data-test="now-playing-artists"]', next: '[data-test="next"]', previous: '[data-test="previous"]'
    },
    'douyin.com': {
      id: 'douyin', name: '抖音', video: true, optIn: true,
      title: '[data-e2e="feed-active-video"] [data-e2e="video-desc"], [data-e2e="video-desc"]',
      next: '[data-e2e="arrow-right"]', previous: '[data-e2e="arrow-left"]'
    },
    'bilibili.com': {
      id: 'bilibili', name: '哔哩哔哩', video: true, optIn: true, title: 'h1.video-title, .video-title, h1',
      position: '.bpx-player-ctrl-time-current', duration: '.bpx-player-ctrl-time-duration',
      toggle: '.bpx-player-ctrl-play',
      next: '.bpx-player-ctrl-next, .video-pod__item.active + .video-pod__item a',
      previous: '.bpx-player-ctrl-prev'
    },
    'youtube.com': {
      id: 'youtube', name: 'YouTube', video: true, optIn: true,
      title: 'ytd-watch-metadata h1, h1.ytd-watch-metadata, #title h1',
      next: '.ytp-next-button', previous: '.ytp-prev-button'
    }
  }
  const host = location.hostname.replace(/^www\./, '')
  const key = host.endsWith('.bandcamp.com') ? 'bandcamp.com' :
    host === 'qishui.douyin.com' ? 'music.douyin.com' : host
  const base = Object.prototype.hasOwnProperty.call(profiles, key) ? profiles[key] :
    { id: 'generic_web', name: host, generic: true }
  const biliAudio = {
    id: 'bilibili', name: '哔哩哔哩音频', title: '.audio-title, .song-title, h1',
    artist: '.audio-author, .song-author', cover: '.audio-cover img'
  }
  const routed = ['youtube', 'bilibili', 'douyin'].includes(base.id)
  let profile = base

  const tabId = Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, '0')).join('')
  const find = (selector, root = document) => selector && root ? root.querySelector(selector) : null
  const text = node => (node?.innerText || node?.textContent || node?.title || '').trim()
  function clock(value) {
    const match = value?.match(/\d{1,3}:\d{2}(?::\d{2})?/)
    return match ? match[0].split(':').reduce((total, part) => total * 60 + Number(part), 0) * 1000 : null
  }
  // Cache the root list, not the media nodes. Components can swap tracks without
  // forcing a full walk of a large document on every 250 ms sample.
  const shadowRoots = []
  let scanAfter = 0
  function discoverRoots(root) {
    for (const element of root.querySelectorAll('*')) {
      const shadow = element.shadowRoot
      if (!shadow) continue
      shadowRoots.push(shadow)
      discoverRoots(shadow)
    }
  }
  let sample = null
  function activeMedia() {
    const selector = profile.generic && manualInjection ? 'audio, video, bwp-video' : profile.video ? 'video, bwp-video' : 'audio'
    // An isolated bwp-video can be just an HTMLElement with no readable clock.
    const usable = node => node && !node.error && Number.isFinite(node.currentTime) &&
      typeof node.paused === 'boolean' && (node === sample?.media || node.localName === 'bwp-video' ||
        node.currentSrc || node.src || node.readyState || node.duration || !node.paused)
    const active = node => usable(node) && !node.paused && !node.ended
    const container = profile.video && find('.bpx-player-container, .bpx-player')
    const nodes = [...(container || document).querySelectorAll(selector)]
    if (usable(sample?.media)) nodes.unshift(sample.media)
    const playing = nodes.find(active)
    if (playing) return playing
    if (!profile.video) {
      for (const node of [...trackedAudio].reverse()) {
        try {
          if (active(node)) return node
          if (usable(node) && !node.ended) nodes.push(node)
        } catch { trackedAudio.delete(node) }
      }
    }
    const now = performance.now()
    if (now >= scanAfter) {
      shadowRoots.length = 0
      discoverRoots(document)
      scanAfter = now + 3000
    }
    for (const shadow of shadowRoots) {
      if (shadow.host.isConnected) nodes.push(...shadow.querySelectorAll(selector))
    }
    return nodes.find(active) || nodes.find(node => usable(node) && !node.ended && node.currentTime > 0) ||
      nodes.find(usable)
  }
  function artwork(node, meta) {
    const img = node?.matches('img') ? node : find('img', node)
    const bg = node?.style.backgroundImage?.match(/url\(["']?([^"')]+)/)?.[1]
    const art = meta?.artwork
    const raw = img?.currentSrc || img?.src || bg || art?.[art.length - 1]?.src || ''
    if (!raw) return ''
    try {
      const url = new URL(raw, location.href)
      return /^https?:$/.test(url.protocol) && url.href.length <= 8192 ? url.href : ''
    } catch { return '' }
  }

  // Observe controls whose DOM-only state changes do not emit media events.
  let observedTitle, observedToggle
  const observer = new MutationObserver(() => schedule(0))
  function watchControls(root) {
    const title = find(profile.title, root)
    const toggle = find(profile.toggle, root)
    if (title === observedTitle && toggle === observedToggle) return
    observer.disconnect()
    observedTitle = title
    observedToggle = toggle
    if (title) observer.observe(title, { subtree: true, childList: true, characterData: true })
    if (toggle) observer.observe(toggle, { attributes: true, attributeFilter: ['class', 'aria-label', 'title'] })
  }

  let anchor
  function interpolate(key, ms, playing, rate, now) {
    if (!anchor || anchor.key !== key || anchor.ms !== ms || anchor.playing !== playing || anchor.rate !== rate) {
      anchor = { key, ms, playing, rate, at: now }
    }
    // Never extrapolate beyond the next whole second if playback stalls.
    return ms + (playing ? Math.min(999, Math.round((now - anchor.at) * rate)) : 0)
  }

  function officialBgm() {
    for (const tag of document.querySelectorAll('a[href*="music.bilibili.com"], .bgm-tag, .tag-link .bgm-tag')) {
      for (const value of [text(find('.music-title, .song-name', tag)), text(tag), tag.title]) {
        const name = (value || '').trim()
          .replace(/^(?:发现音乐|发现\s*BGM|发现(?=[\s:：·《]|$)|背景音乐|BGM)\s*[:：·]?\s*/i, '')
          .replace(/^《([^《》]+)》$/, '$1').trim()
        if (name && name !== '音乐') return name
      }
    }
    return typeof sample?.bgm === 'string' ? sample.bgm : ''
  }

  function currentTrackId(title) {
    if (override) return ''
    // The play bar follows playback even while the user browses another album or song.
    if (profile.id === 'netease') {
      const link = find('.m-playbar .words a.name[href]')
      for (const href of [link?.href, location.href]) {
        const query = href?.match(/\/song\/?\?([^#]*)/i)?.[1]
        const id = query && new URLSearchParams(query).get('id')
        if (id && /^[0-9]{1,128}$/.test(id)) return id
      }
    } else if (profile.id === 'qq') {
      const link = find('.song_info__name a[href*="/songDetail/"], .player_music__info a[href*="/songDetail/"], .songlist__item--playing a[href*="/songDetail/"]')
      const mid = href => href?.match(/\/songDetail\/([A-Za-z0-9]{10,20})(?=[/?#]|$)/i)?.[1]
      const playing = mid(link?.href)
      if (playing) return playing
      const page = mid(location.href)
      if (page) return page
      // On list pages, only accept a matching title with an unambiguous mid.
      let match = ''
      for (const song of document.querySelectorAll('a[href*="/songDetail/"]')) {
        if (song.textContent.trim() !== title) continue
        const id = mid(song.href)
        if (!id) continue
        if (match && match !== id) return ''
        match = id
      }
      return match
    }
    return ''
  }

  function collect(now) {
    const p = profile
    const root = p.root ? find(p.root) : document
    watchControls(root)
    const read = selector => text(find(selector, root))
    const session = navigator.mediaSession
    const pageMeta = sample?.mediaSession
    const meta = pageMeta?.title ? pageMeta : session?.metadata
    const playback = pageMeta?.playbackState && pageMeta.playbackState !== 'none' ?
      pageMeta.playbackState : session?.playbackState
    const media = activeMedia()
    const bili = p.id === 'bilibili' && p.video
    const times = read(p.time).split('/')
    const domPosition = clock(read(p.position)) ?? clock(times[0])
    if (p.optIn && !media && !(bili && domPosition != null)) return null
    if (p.generic && !media && !(manualInjection && meta?.title && playback === 'playing')) return null
    const preferDom = p.id === 'netease' || p.id === 'spotify' || p.video
    const pageTitle = read(p.title)
    if (override && p.optIn && pageTitle) {
      // Some feeds replace the video in place without changing the page URL.
      if (overridePageTitle && overridePageTitle !== pageTitle) override = null
      overridePageTitle = pageTitle
    }
    const title = override?.title || (bili && officialBgm()) || (preferDom && pageTitle) || meta?.title || pageTitle ||
      (p.optIn || (media && (!media.paused || media.currentTime > 0)) ? document.title : '')
    if (!title.trim()) return null
    const artist = override ? override.artist : p.optIn ? '' : (preferDom && read(p.artist)) || meta?.artist || read(p.artist)
    const toggle = find(p.toggle, root)
    const label = toggle?.getAttribute('aria-label') || toggle?.title || ''
    const domDuration = clock(read(p.duration)) ?? clock(times[1])
    if (!media && !toggle && domPosition == null && playback !== 'playing') return null
    const container = bili && (find('.bpx-player-container') || find('.bpx-player'))
    const domPlaying = container ? !container.classList.contains('bpx-state-paused') &&
      !container.querySelector('.bpx-state-paused') : p.playing && toggle ? toggle.matches(p.playing) :
      /pause|暂停/i.test(label) ? true : /play|播放/i.test(label) ? false : playback === 'playing'
    // Hidden preload elements often report a paused zero while the DOM player is active.
    const staleVideo = bili && domPosition != null && media?.currentTime === 0 && domPosition > 1000
    const useMedia = media && !staleVideo && (p.video || domPosition == null ||
      (p.id !== 'spotify' && (!media.paused || (!domPlaying && media.currentTime > 0))))
    const playing = useMedia ? !media.paused && !media.ended : Boolean(domPlaying)
    const rate = useMedia && media.playbackRate > 0 ? media.playbackRate : 1
    const duration = useMedia && Number.isFinite(media.duration) && media.duration > 0
      ? Math.round(media.duration * 1000) : domDuration || 0
    const position = useMedia ? Math.round(media.currentTime * 1000) :
      interpolate(title + '\n' + artist, domPosition ?? 0, playing && domPosition != null, rate, now)
    const trackId = currentTrackId(title.trim())
    return {
      tab_id: tabId, site: p.id, site_name: p.name, page_url: location.origin + location.pathname.slice(0, 4096),
      ...(trackId ? { track_id: trackId } : {}),
      title: title.trim().slice(0, 1024), artist: artist.trim().slice(0, 400),
      title_override: Boolean(override), album: p.optIn || override ? '' : (meta?.album || '').slice(0, 400),
      duration_ms: duration, position_ms: Math.max(0, duration ? Math.min(position, duration) : position),
      is_playing: playing, playback_rate: rate, cover_url: artwork(find(p.cover, root), meta)
    }
  }

  function control(command) {
    const root = profile.root ? find(profile.root) : document
    if (command === 'prev') command = 'previous'
    if (command === 'previous' || command === 'next') {
      let target = find(profile[command], root)
      if (!target && profile.id === 'bilibili') {
        const item = find('.video-pod__item.active, .list-box li.on, .episode-item.on')
        const sibling = command === 'next' ? item?.nextElementSibling : item?.previousElementSibling
        target = sibling?.querySelector('a') || sibling
      }
      target?.click()
      return
    }
    if (!['play_pause', 'toggle', 'play', 'pause'].includes(command)) return
    const media = activeMedia()
    const button = find(profile.toggle, root)
    const playing = collect(performance.now())?.is_playing
    if ((command === 'play' && playing) || (command === 'pause' && !playing)) return
    if (button && (!profile.optIn || !media)) button.click()
    else if (media) {
      const action = media.paused ? 'play' : 'pause'
      if (typeof media[action] === 'function') media[action]()?.catch?.(() => {})
      else button?.click()
    }
  }

  let override = null
  let overridePageTitle = ''
  function setOverride(title, artist) {
    overridePageTitle = profile.optIn ? text(find(profile.title)) : ''
    title = String(title || '').trim().slice(0, 512)
    override = title ? { title, artist: String(artist || '').trim().slice(0, 256) } : null
    anchor = undefined
    nextSend = 0
    if (override && !enabled) changeEnabled(true)
    else schedule(0)
  }

  let enabled = !profile.optIn
  let ready = false
  let suspended = false
  let registered = false
  let generation = 0
  let busy = false
  let nextSend = 0
  let retryAt = 0
  let last
  let timer
  let pill
  let route = ''
  let feedback = 'waiting'
  let statusDue = 0
  let sampling = false
  function closeTab() {
    generation++
    sample = null
    statusDue = 0
    feedback = 'waiting'
    paintSwitch()
    observer.disconnect()
    observedTitle = observedToggle = null
    anchor = last = undefined
    nextSend = retryAt = 0
    if (!registered) return
    registered = false
    post('close', { tab_id: tabId }).catch(() => {})
  }
  function paintSwitch() {
    if (!pill) return
    pill.setAttribute('aria-pressed', String(enabled))
    pill.style.background = enabled ? '#493447ec' : '#211c29ac'
    pill.style.color = enabled ? '#ffda98' : '#f6eaf2'
    const labels = {
      locked: '⚠ 桌面已锁定其他播放器', offline: '⚠ 无限歌词未启动',
      waiting: '⏳ 等待播放...', synced: '✓ 无限歌词 · 已同步'
    }
    pill.title = !enabled ? '仅为当前视频开启无限歌词' : feedback === 'locked' ?
      '请在无限歌词首页切到「通用媒体会话」或「网页听歌伴侣」' :
      feedback === 'offline' ? '请启动桌面端并确认网页桥接已开启、端口一致' : '点击关闭无限歌词'
    pill.textContent = enabled ? labels[feedback] : '🎵 无限歌词'
  }
  function changeEnabled(value) {
    enabled = Boolean(value)
    if (!enabled) closeTab()
    paintSwitch()
    schedule(0)
  }
  function syncRoute() {
    if (!routed) return true
    const path = location.pathname
    const audio = base.id === 'bilibili' && path.startsWith('/audio/')
    const valid = base.id === 'youtube' ? path === '/watch' :
      base.id === 'douyin' || audio || /^\/(video|list)\//.test(path)
    const params = new URLSearchParams(location.search)
    const current = [path, ...['v', 'bvid', 'p', 'oid', 'aid', 'cid', 'modal_id'].map(key => params.get(key))].join(':')
    if (route !== current) {
      if (route) closeTab()
      override = null
      route = current
      profile = audio ? biliAudio : base
      enabled = audio
      scanAfter = 0
      pill?.remove()
      pill = null
    }
    if (!valid) return false
    if (audio) return true
    if (!pill?.isConnected && document.body) {
      pill = document.createElement('button')
      pill.type = 'button'
      pill.style.cssText = 'all:initial;position:fixed;right:16px;bottom:86px;z-index:2147483646;' +
        'font:500 12px/1.6 system-ui,sans-serif;cursor:pointer;padding:5px 11px;border-radius:25px;' +
        'border:1px solid #ffd5a54a;box-shadow:0 3px 14px #110b1833;backdrop-filter:blur(10px)'
      pill.addEventListener('click', event => {
        if (event.isTrusted) changeEnabled(!enabled)
      })
      bindOverrideMenu(pill)
      paintSwitch()
      document.body.append(pill)
    }
    return true
  }

  function schedule(delay) {
    clearTimeout(timer)
    if (ready && !suspended) timer = setTimeout(tick, delay)
  }
  async function send(state, epoch) {
    busy = true
    if (state) registered = true
    try {
      const reply = state ? await post('state', state) : await post('status')
      if (generation !== epoch) return
      if (state && !reply?.accepted) throw new Error('offline')
      retryAt = 0
      feedback = reply.blocked_by_lock ? 'locked' :
        state && (state.is_playing || state.position_ms > 0) ? 'synced' : 'waiting'
      paintSwitch()
      if (Array.isArray(reply.commands)) {
        for (const command of reply.commands) {
          try { control(command) } catch { /* A missing player control is not a connection error. */ }
        }
      }
    } catch {
      if (generation === epoch) {
        feedback = 'offline'
        paintSwitch()
        retryAt = performance.now() + 3000
      }
    } finally {
      busy = false
      schedule(0)
    }
  }
  async function tick() {
    if (suspended || sampling) return
    if (!syncRoute() || !enabled) return
    const now = performance.now()
    let delay = 250
    try {
      if (busy) return
      if (now < retryAt) { delay = retryAt - now; return }
      const epoch = generation
      sampling = true
      sample = await samplePage()
      if (suspended || !syncRoute() || epoch !== generation || !enabled) return
      const state = collect(performance.now())
      if (!state) {
        if (registered) closeTab()
        if (pill && now >= statusDue) {
          statusDue = now + 3000
          void send(null, generation)
        }
        return
      }
      const expected = last ? last.position_ms + (last.is_playing ? (now - last.at) * last.playback_rate : 0) : 0
      const changed = !last || state.track_id !== last.track_id ||
        state.title !== last.title || state.artist !== last.artist ||
        state.is_playing !== last.is_playing || state.playback_rate !== last.playback_rate ||
        Math.abs(state.position_ms - expected) > 1100
      if (changed || now >= nextSend) {
        last = { ...state, at: now }
        nextSend = now + (state.is_playing ? 500 : 2000)
        void send(state, generation)
      }
      delay = Math.min(250, Math.max(10, nextSend - now))
    } catch {
      // Player controls may disappear briefly during SPA navigation.
      if (registered) closeTab()
      delay = 500
    } finally {
      sampling = false
      schedule(delay)
    }
  }

  function mediaEvent(event) {
    if (!enabled || !event.target?.matches?.('audio, video, bwp-video')) return
    if (!profile.generic && !event.target.matches(profile.video ? 'video, bwp-video' : 'audio')) return
    anchor = undefined
    nextSend = 0
    schedule(0)
  }
  for (const type of ['play', 'pause', 'seeked', 'seeking', 'ratechange', 'loadedmetadata', 'ended']) {
    document.addEventListener(type, mediaEvent, true)
  }
  function unload() {
    suspended = true
    clearTimeout(timer)
    closeTab()
  }
  document.addEventListener('pointerup', event => {
    if (!enabled || !event.target.closest?.('.m-pbar, [data-testid="playback-progressbar"], .player_progress, .playbackTimeline, [role="slider"], input[type="range"]')) return
    anchor = undefined
    nextSend = 0
    schedule(0)
  }, true)
  window.addEventListener('pagehide', unload)
  window.addEventListener('beforeunload', unload)
  window.addEventListener('pageshow', () => { suspended = false; schedule(0) })
  async function start() {
    await initControls()
    ready = true
    if (routed) {
      let href = location.href
      const navigate = () => {
        href = location.href
        if (!suspended && syncRoute()) schedule(0)
      }
      window.addEventListener('popstate', navigate)
      window.addEventListener('yt-navigate-finish', navigate, true)
      if (window.navigation?.addEventListener) {
        window.navigation.addEventListener('currententrychange', navigate)
      } else {
        // Isolated extension worlds cannot reliably wrap the page's pushState.
        setInterval(() => { if (location.href !== href) navigate() }, 500)
      }
    }
    document.addEventListener('visibilitychange', () => schedule(0))
    tick()
  }
  if (document.readyState === 'loading' || !document.body) {
    document.addEventListener('DOMContentLoaded', start, { once: true })
  } else void start()
})()

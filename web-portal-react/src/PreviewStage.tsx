import { useEffect, useMemo, useRef, useState, type CSSProperties, type PointerEvent, type ReactNode } from 'react'
import {
  ArrowLeft, ArrowRight, AudioLines, BatteryFull, BookOpen, Bookmark, Camera, Check, ChevronRight,
  CloudMoon, FileText, Folder, Grid2x2, Lock, LockOpen, Minus, Monitor, Music2, Pause,
  Play, RotateCcw, Search, Settings, Signal, SkipBack, SkipForward, Smartphone, Sparkles,
  Square, Volume2, Wifi, X,
} from 'lucide-react'
import './preview.css'

const scenes = [
  { name: 'PC 3D 艺术提词', icon: Monitor, heading: '边工作，边看歌词',
    hint: '双语歌词逐字浮在窗口上方。试试截屏，看看歌词如何自动让开。' },
  { name: 'Android 经典桌面歌词', icon: Smartphone, heading: '把歌词拖到顺手的位置',
    hint: '按住歌词条上下拖动。锁定后，试试点歌词下面的文章，直接翻到下一页。' },
  { name: 'Android 3D 悬浮提词', icon: Sparkles, heading: '让歌词跟着节拍入场',
    hint: '原文逐字亮起，译文跟在下方。轻点手机里的文章，歌词浮在上面也能翻页。' },
]

// Original sample lines. The preview never loads or plays audio.
const lines = [
  ['Follow the starlight', '循着星光，向前走'],
  ['We drift into blue', '我们游向深蓝'],
  ['The moon is calling', '月光在轻声呼唤'],
  ['Beyond the skyline', '越过城市的天际线'],
  ['Daylight finds us', '晨光落在我们肩上'],
]

function useStageMotion() {
  const root = useRef<HTMLDivElement>(null)
  const [visible, setVisible] = useState(false)
  const [reduced, setReduced] = useState(() => matchMedia('(prefers-reduced-motion: reduce)').matches)
  useEffect(() => {
    const preference = matchMedia('(prefers-reduced-motion: reduce)')
    let inView = !('IntersectionObserver' in window)
    const sync = () => {
      setReduced(preference.matches)
      setVisible(inView && !document.hidden)
    }
    const observer = inView ? null : new IntersectionObserver(([entry]) => {
      inView = entry.isIntersecting
      sync()
    })
    if (root.current) observer?.observe(root.current)
    preference.addEventListener('change', sync)
    document.addEventListener('visibilitychange', sync)
    sync()
    return () => {
      observer?.disconnect()
      preference.removeEventListener('change', sync)
      document.removeEventListener('visibilitychange', sync)
    }
  }, [])
  return { root, visible, reduced }
}

function ArtLine({ index }: { index: number }) {
  const [main, translation] = lines[index]
  const angle = useMemo(() => (index % 2 ? 1 : -1) * (4 + Math.random() * 4), [index])
  return (
    <div className="pv-art" style={{ '--tilt': angle + 'deg' } as CSSProperties}>
      <div className="pv-verse">
        <strong aria-label={main} lang="en">
          {Array.from(main, (char, i) => <span key={i} aria-hidden="true"
            style={{ animationDelay: (i * 88 - 220) + 'ms' }}>{char === ' ' ? '\u00a0' : char}</span>)}
        </strong>
        <span>{translation}</span>
      </div>
    </div>
  )
}

function Desktop({ capture, children }: { capture: boolean; children: ReactNode }) {
  return (
    <div className="pv-desktop">
      <div className="pv-landscape" aria-hidden="true"><i /><i /></div>
      <div className="pv-document" aria-hidden="true">
        <div className="pv-window-head"><FileText />星野手记.md <Minus /><Square /><X /></div>
        <div className="pv-workspace">
          <div><Search /><Folder /><FileText /><Bookmark /></div>
          <div><small>随笔　/　十二月</small><b>冬夜的观星计划</b>
            <i /><i /><i />
            <div className="pv-check"><Check /> 记录月亮升起的时间</div>
            <div className="pv-check"><Square /> 整理今晚的照片</div>
          </div>
        </div>
      </div>
      <div className="pv-taskbar" aria-hidden="true"><CloudMoon /> 12°C
        <div><Grid2x2 /><Search /><Folder /><FileText /><Music2 /></div>
        <Wifi /><Volume2 />21:36
      </div>
      <div style={{ visibility: capture ? 'hidden' : 'visible' }}>{children}</div>
      {capture && <div className="pv-crop"><i /><i /><i /><i />
        <span role="status"><Camera />截屏中已自动隐藏歌词</span>
      </div>}
    </div>
  )
}

const articles = [
  ['在山间等一场星雨', '夜色慢慢铺开，山脊上最后一道光也隐去了。远处的风吹过松林，带来潮湿的草木香。'],
  ['海风吹过灯塔', '入夜以后，远处的灯塔亮了起来。一束光绕过海面，照亮了归航的帆。'],
  ['清晨的第一班车', '晨雾里传来一声汽笛。沿着河岸向前，玻璃窗上倒映着初升的太阳。'],
]

function Phone({ children }: { children: ReactNode }) {
  const [page, setPage] = useState(0)
  const [title, paragraph] = articles[page]
  return (
    <div className="pv-phone">
      <div className="pv-status" aria-hidden="true">09:41 <i /><Signal /><Wifi /><BatteryFull /></div>
      <button type="button" className="pv-reader" onClick={() => setPage((page + 1) % articles.length)}
        aria-label={title + '，点击阅读下一篇'}>
        <span><ArrowLeft />夜读 <Bookmark /></span>
        <span className={'pv-photo scene-' + page}><i /></span>
        <small>旅行手记　 /　 0{page + 1}</small>
        <b>{title}</b><span>{paragraph}</span>
        <span><BookOpen />轻点翻页 <ChevronRight /></span>
      </button>
      {children}
    </div>
  )
}

type Transport = {
  index: number
  paused: boolean
  reduced: boolean
  toggle: () => void
  step: (by: number) => void
}

function Playback({ paused, reduced, step, toggle }: Transport) {
  return (
    <div className="pv-playback">
      <button aria-label="上一句" onClick={() => step(-1)}><SkipBack /></button>
      {!reduced && <button className="pv-play" aria-label={paused ? '播放' : '暂停'} onClick={toggle}>
        {paused ? <Play /> : <Pause />}
      </button>}
      <button aria-label="下一句" onClick={() => step(1)}><SkipForward /></button>
    </div>
  )
}

const swatches = ['#ef6b6b', '#e3a7b3', '#7cc8ff', '#ffc486', '#ffffff']
function ClassicBar({ transport, locked, lock, close }: {
  transport: Transport; locked: boolean; lock: () => void; close: () => void
}) {
  const [settings, setSettings] = useState(false)
  const [color, setColor] = useState(0)
  const [position, setPosition] = useState(0.15)
  const drag = useRef<{ y: number; start: number; distance: number } | null>(null)
  const [main, translation] = lines[transport.index]
  function startDrag(event: PointerEvent<HTMLDivElement>) {
    if (locked || !event.isPrimary || event.button !== 0 || (event.target as Element).closest('button')) return
    const bar = event.currentTarget
    const distance = (bar.parentElement!.clientHeight - bar.offsetHeight)
    drag.current = { y: event.clientY, start: position, distance: Math.max(1, distance) }
    bar.setPointerCapture(event.pointerId)
  }
  function move(event: PointerEvent<HTMLDivElement>) {
    const from = drag.current
    if (locked || !from || !event.currentTarget.hasPointerCapture(event.pointerId)) return
    setPosition(Math.min(.94, Math.max(.08, from.start + (event.clientY - from.y) / from.distance)))
  }
  return (
    <div className="pv-bar" data-locked={locked} style={{
      top: position * 100 + '%', transform: 'translateY(-' + position * 100 + '%)', '--highlight': swatches[color],
    } as CSSProperties} onPointerDown={startDrag} onPointerMove={move}
      onLostPointerCapture={() => { drag.current = null }}>
      <div className="pv-bar-tools" inert={locked}>
        <Music2 /><span>破缺对称<small>塞壬唱片-MSR</small></span>
        <Playback {...transport} />
        <button aria-label="高亮颜色" aria-expanded={settings} onClick={() => setSettings(!settings)}><Settings /></button>
        <button aria-label="锁定歌词条" onClick={lock}><Lock /></button>
        <button aria-label="关闭歌词条" onClick={close}><X /></button>
      </div>
      {settings && !locked && <div className="pv-swatches">
        {swatches.map((shade, i) => <button key={shade} aria-label={['珊瑚红','玫瑰粉','晴空蓝','琥珀金','纯白'][i]}
          aria-pressed={color === i} style={{ background: shade }} onClick={() => setColor(i)} />)}
      </div>}
      <div className="pv-bar-lines" key={transport.index}><b lang="en">{main}</b>{translation}</div>
    </div>
  )
}

function Scene({ scene }: { scene: number }) {
  const { root, visible, reduced } = useStageMotion()
  const [paused, setPaused] = useState(false)
  const [index, setIndex] = useState(0)
  const [capture, setCapture] = useState(false)
  const [locked, setLocked] = useState(false)
  const [closed, setClosed] = useState(false)
  const classic = scene === 1
  const pc = scene === 0
  const [fullLine, setFullLine] = useState(false)
  function step(by: number) {
    // Manual stepping while paused shows the whole new line without restarting playback.
    setFullLine(paused || reduced)
    setIndex(i => (i + by + lines.length) % lines.length)
  }
  const transport = { index, paused, reduced, step, toggle: () => setPaused(value => !value) }
  const running = visible && !paused && !reduced && !closed
  useEffect(() => {
    if (!capture) return
    const timer = window.setTimeout(() => setCapture(false), 2000)
    return () => window.clearTimeout(timer)
  }, [capture])

  const art = <ArtLine key={index} index={index} />
  return (
    <div ref={root} className="pv-stage" data-full-line={fullLine}
      style={{ '--pv-state': running ? 'running' : 'paused' } as CSSProperties}>
      <div className={'pv-surface ' + (pc ? 'pv-wide' : 'pv-handset')}>
        {pc ? <Desktop capture={capture}>{art}</Desktop> : <Phone>
          {classic ? !closed && <ClassicBar transport={transport} locked={locked}
            lock={() => setLocked(true)} close={() => setClosed(true)} /> : art}
        </Phone>}
        {locked && <span className="pv-through" role="status"><Lock />点击穿透中 · 不挡游戏与聊天</span>}
      </div>
      <div className="pv-console">
        <div className="pv-tag"><AudioLines />{classic ? 'Android v1.5.0 新增' : pc ? 'Windows PC' : 'Android'} · 无声演示</div>
        <h3>{scenes[scene].heading}</h3>
        <p>{scenes[scene].hint}</p>
        <div className="pv-controls">
          {pc && <button className="pv-action" aria-pressed={capture} onClick={() => setCapture(!capture)}>
            <Camera />{capture ? '结束截屏' : '模拟截屏'}
          </button>}
          {classic && (closed ? <button className="pv-action" onClick={() => setClosed(false)}><RotateCcw />恢复歌词条</button>
            : <button className="pv-action" aria-pressed={locked} onClick={() => setLocked(!locked)}>
              {locked ? <><LockOpen />解锁拖动</> : <><Lock />锁定穿透</>}
            </button>)}
          {!classic && !pc && <a href="#/#android" className="pv-action">体验 Android 版<ArrowRight /></a>}
          {!closed && <Playback {...transport} />}
        </div>
        <div className="pv-sequence">
          <span>{closed ? '已关闭' : reduced ? '静态预览' : paused ? '已暂停' : '演示中'}</span>
          <div key={index} className="pv-clock"><i onAnimationEnd={() => step(1)} /></div>
          <span>0{index + 1} / 0{lines.length}</span>
        </div>
      </div>
    </div>
  )
}

export default function PreviewStage() {
  const [scene, setScene] = useState(0)
  return (
    <section className="preview" id="preview" aria-labelledby="preview-title">
      <div className="pv-head">
        <h2 id="preview-title">实时效果预览</h2>
        <div className="pv-options" role="group" aria-label="切换预览场景">
          {scenes.map(({ name, icon: Icon }, i) => <button key={name} aria-pressed={scene === i}
            onClick={() => setScene(i)}><Icon /><span>{name}</span></button>)}
        </div>
      </div>
      <Scene key={scene} scene={scene} />
    </section>
  )
}

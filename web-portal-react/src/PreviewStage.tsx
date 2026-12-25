import { useEffect, useMemo, useRef, useState, type CSSProperties, type PointerEvent, type ReactNode } from 'react'
import {
  ArrowLeft, ArrowRight, AudioLines, BatteryFull, BookOpen, Bookmark, Camera, Check, ChevronRight,
  CloudMoon, EyeOff, FileText, Folder, Grid2x2, Layers3, Lock, LockOpen, Maximize2, Minimize2, Minus,
  Monitor, Music2, Pause, Play, RotateCcw, Search, Settings, Signal, SkipBack, SkipForward,
  Smartphone, Sparkles, Square, Volume2, Wifi, X,
} from 'lucide-react'
import './preview.css'

const scenes = [
  { name: 'PC 三态灵动岛', icon: Monitor, heading: '三态同开，顶部灵动岛自动避让',
    hint: '可同时开启灵动岛、3D 艺术字与传统桌面歌词，各自独立双语。把鼠标移到顶部灵动岛试试自动隐身，或模拟截屏隐藏。' },
  { name: '手机灵动岛', icon: Smartphone, heading: '贴合挖孔的灵动岛歌词',
    hint: '胶囊自动对齐顶部摄像头挖孔，逐字柔光扫色。轻点胶囊展开封面与播控，开启「0 秒暂停即隐」后按暂停即可秒隐。' },
  { name: '手机桌面歌词', icon: Layers3, heading: '智能换行，锁定也能双击解锁',
    hint: '按住歌词条上下拖动；锁定后点击文章可直接翻页不挡操作，双击锁定中的歌词即可随时快捷解锁。' },
  { name: '手机 3D 提词', icon: Sparkles, heading: '让歌词跟着节拍逐字入场',
    hint: '3D 空间透视逐字亮起，译文跟在下方，支持弹幕式显示区域调节。轻点屏幕里的文章，歌词浮在上面也能翻页。' },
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

function ArtLine({ index, bilingual = true }: { index: number; bilingual?: boolean }) {
  const [main, translation] = lines[index]
  const angle = useMemo(() => (index % 2 ? 1 : -1) * (4 + Math.random() * 4), [index])
  return (
    <div className="pv-art" style={{ '--tilt': angle + 'deg' } as CSSProperties}>
      <div className="pv-verse">
        <strong aria-label={main} lang="en">
          {Array.from(main, (char, i) => <span key={i} aria-hidden="true"
            style={{ animationDelay: (i * 88 - 220) + 'ms' }}>{char === ' ' ? '\u00a0' : char}</span>)}
        </strong>
        {bilingual && <span>{translation}</span>}
      </div>
    </div>
  )
}

function PcIsland({ index, dodge }: { index: number; dodge: boolean }) {
  const [main, translation] = lines[index]
  return (
    <div className="pv-pc-island" data-dodge={dodge} title="鼠标移入时自动隐藏避让，不遮挡标题栏与标签页">
      <span className="pv-island-ear left" aria-hidden="true" />
      <span className="pv-island-ear right" aria-hidden="true" />
      <div className="pv-eq" aria-hidden="true"><i /><i /><i /><i /></div>
      <div className="pv-island-copy" key={index}>
        <strong lang="en">{main}</strong>
        <span>{translation}</span>
      </div>
      <div className="pv-island-cover" aria-hidden="true"><Music2 /></div>
    </div>
  )
}

function PcDesktopBar({ index }: { index: number }) {
  const [main, translation] = lines[index]
  return (
    <div className="pv-pc-bar" key={index}>
      <strong lang="en">{main}</strong>
      <span>{translation}</span>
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
        <span role="status"><Camera />截屏中已自动隐藏全部歌词形态</span>
      </div>}
    </div>
  )
}

const articles = [
  ['在山间等一场星雨', '夜色慢慢铺开，山脊上最后一道光也隐去了。远处的风吹过松林，带来潮湿的草木香。'],
  ['海风吹过灯塔', '入夜以后，远处的灯塔亮了起来。一束光绕过海面，照亮了归航的帆。'],
  ['清晨的第一班车', '晨雾里传来一声汽笛。沿着河岸向前，玻璃窗上倒映着初升的太阳。'],
]

function Phone({ hideDot = false, children }: { hideDot?: boolean; children: ReactNode }) {
  const [page, setPage] = useState(0)
  const [title, paragraph] = articles[page]
  return (
    <div className="pv-phone">
      <div className="pv-status" aria-hidden="true">09:41 {!hideDot && <i />}<Signal /><Wifi /><BatteryFull /></div>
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

function PhoneIsland({ transport, expanded, toggleExpand, hidden }: {
  transport: Transport; expanded: boolean; toggleExpand: () => void; hidden: boolean
}) {
  const [main, translation] = lines[transport.index]
  return (
    <div className="pv-ph-island" data-expanded={expanded} data-hidden={hidden}>
      {!expanded ? (
        <button type="button" className="pv-ph-pill" onClick={toggleExpand} aria-label="展开灵动岛播放卡片">
          <span className="pv-ph-cover" aria-hidden="true"><Music2 /></span>
          <span className="pv-ph-text" key={transport.index}>
            <strong lang="en">{main}</strong>
            <small>{translation}</small>
          </span>
          <span className="pv-eq mini" aria-hidden="true"><i /><i /><i /></span>
        </button>
      ) : (
        <div className="pv-ph-card">
          <div className="pv-ph-card-head">
            <span className="pv-ph-cover large" aria-hidden="true"><Music2 /></span>
            <div className="pv-ph-meta">
              <strong>Starlight Drift</strong>
              <small>无限歌词 · 双语同步</small>
            </div>
            <button type="button" className="pv-ph-collapse" onClick={toggleExpand} aria-label="收起灵动岛">
              <Minimize2 />
            </button>
          </div>
          <div className="pv-ph-card-lyric" key={transport.index}>
            <b lang="en">{main}</b>
            <span>{translation}</span>
          </div>
          <div className="pv-ph-card-foot">
            <Playback {...transport} />
          </div>
        </div>
      )}
    </div>
  )
}

const swatches = ['#ef6b6b', '#e3a7b3', '#7cc8ff', '#ffc486', '#ffffff']
function ClassicBar({ transport, locked, lock, unlock, close }: {
  transport: Transport; locked: boolean; lock: () => void; unlock: () => void; close: () => void
}) {
  const [settings, setSettings] = useState(false)
  const [color, setColor] = useState(0)
  const [position, setPosition] = useState(0.16)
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
        {swatches.map((shade, i) => <button key={shade} aria-label={['珊瑚红', '玫瑰粉', '晴空蓝', '琥珀金', '纯白'][i]}
          aria-pressed={color === i} style={{ background: shade }} onClick={() => setColor(i)} />)}
      </div>}
      <div className="pv-bar-lines" key={transport.index}
        onDoubleClick={locked ? unlock : undefined}
        title={locked ? '双击即可快捷解锁' : undefined}>
        <b lang="en">{main}</b>{translation}
      </div>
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
  const [pcIsland, setPcIsland] = useState(true)
  const [pcArt, setPcArt] = useState(true)
  const [pcBar, setPcBar] = useState(false)
  const [pcDodge, setPcDodge] = useState(false)
  const [islandExpanded, setIslandExpanded] = useState(false)
  const [instantPauseHide, setInstantPauseHide] = useState(true)
  const pc = scene === 0
  const phIsland = scene === 1
  const classic = scene === 2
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

  const art = <ArtLine key={index} index={index} bilingual={!pc || !pcIsland} />
  const islandHidden = phIsland && paused && instantPauseHide

  return (
    <div ref={root} className="pv-stage" data-full-line={fullLine}
      style={{ '--pv-state': running ? 'running' : 'paused' } as CSSProperties}>
      <div className={'pv-surface ' + (pc ? 'pv-wide' : 'pv-handset')}>
        {pc ? (
          <Desktop capture={capture}>
            {pcIsland && <PcIsland index={index} dodge={pcDodge} />}
            {pcArt && art}
            {pcBar && <PcDesktopBar index={index} />}
          </Desktop>
        ) : (
          <Phone hideDot={phIsland}>
            {phIsland && (
              <PhoneIsland
                transport={transport}
                expanded={islandExpanded}
                toggleExpand={() => setIslandExpanded(v => !v)}
                hidden={islandHidden}
              />
            )}
            {classic && !closed && (
              <ClassicBar
                transport={transport}
                locked={locked}
                lock={() => setLocked(true)}
                unlock={() => setLocked(false)}
                close={() => setClosed(true)}
              />
            )}
            {scene === 3 && art}
          </Phone>
        )}
        {classic && locked && <span className="pv-through" role="status"><Lock />点击穿透中 · 双击歌词即可解锁</span>}
        {islandHidden && <span className="pv-through" role="status"><EyeOff />已暂停 · 0 秒暂停即隐生效中</span>}
      </div>
      <div className="pv-console">
        <div className="pv-tag">
          <AudioLines />
          {pc ? 'Windows v2.1.0 · 三态同开 & 独立双语'
            : phIsland ? 'Android v1.7.0 · 挖孔灵动岛'
            : classic ? 'Android v1.7.0 · 智能换行 & 双击解锁'
            : 'Android v1.7.0 · 3D 艺术提词'} · 无声演示
        </div>
        <h3>{scenes[scene].heading}</h3>
        <p>{scenes[scene].hint}</p>
        {pc && (
          <div className="pv-chips" role="group" aria-label="切换电脑端同时开启的歌词形态">
            <button className="pv-chip" aria-pressed={pcIsland} onClick={() => setPcIsland(v => !v)}>● 灵动岛</button>
            <button className="pv-chip" aria-pressed={pcArt} onClick={() => setPcArt(v => !v)}>✦ 艺术词（仅正文）</button>
            <button className="pv-chip" aria-pressed={pcBar} onClick={() => setPcBar(v => !v)}>▤ 桌面歌词</button>
          </div>
        )}
        <div className="pv-controls">
          {pc && <>
            <button className="pv-action" aria-pressed={pcDodge} onClick={() => setPcDodge(v => !v)}>
              <EyeOff />{pcDodge ? '恢复显示' : '模拟鼠标避让'}
            </button>
            <button className="pv-action" aria-pressed={capture} onClick={() => setCapture(!capture)}>
              <Camera />{capture ? '结束截屏' : '模拟截屏'}
            </button>
          </>}
          {phIsland && <>
            <button className="pv-action" aria-pressed={islandExpanded} onClick={() => setIslandExpanded(v => !v)}>
              {islandExpanded ? <><Minimize2 />收起胶囊</> : <><Maximize2 />展开播控</>}
            </button>
            <button className="pv-action" aria-pressed={instantPauseHide} onClick={() => setInstantPauseHide(v => !v)}>
              <EyeOff />0 秒暂停即隐
            </button>
          </>}
          {classic && (closed ? <button className="pv-action" onClick={() => setClosed(false)}><RotateCcw />恢复歌词条</button>
            : <button className="pv-action" aria-pressed={locked} onClick={() => setLocked(!locked)}>
              {locked ? <><LockOpen />解锁拖动</> : <><Lock />锁定穿透</>}
            </button>)}
          {scene === 3 && <a href="#/#android" className="pv-action">体验 Android 版<ArrowRight /></a>}
          {!closed && <Playback {...transport} />}
        </div>
        <div className="pv-sequence">
          <span>{closed ? '已关闭' : islandHidden ? '暂停已隐藏' : reduced ? '静态预览' : paused ? '已暂停' : '演示中'}</span>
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

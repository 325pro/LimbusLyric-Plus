import { useEffect, useRef, useState } from 'react'
import {
  ArrowDown, ArrowRight, ArrowUpRight, AudioLines, BookOpen, Check, ChevronDown, CircleHelp, Code2, CupSoda,
  Download, ExternalLink, Flame, Github, Heart, Layers3, Monitor, Pickaxe,
  CirclePlay, ShieldCheck, Smartphone, Sparkles, Star, Terminal, type LucideIcon,
} from 'lucide-react'
import { CopyButton, External, Feedback, Logo, PackageButton } from './components'
import PreviewStage from './PreviewStage'
import {
  edgeAddonUrl, groupNumber, linuxInstallBundleCmd, linuxInstallCmd, linuxPackages, linuxUninstallCmd, linuxVersion,
  official, pcPackages, pcVersion,
  repo, type AndroidInfo, type Platform, type Stats,
} from './data'

const highlights: [LucideIcon, string, string][] = [
  [Layers3, '三态自由同开', '艺术字 · 桌面歌词 · 灵动岛'],
  [AudioLines, '独立双语控制', '各形态可单独选双语或纯正文'],
  [Smartphone, '自定义暂停超时', '0 秒即隐，支持 0–300 秒调节'],
  [Code2, '三端免费开源', 'Win · Linux · Android 零广告'],
]

function Showcase() {
  const cardRef = useRef<HTMLElement>(null)
  const canvasRef = useRef<HTMLCanvasElement>(null)

  useEffect(() => {
    const card = cardRef.current
    const canvas = canvasRef.current
    const ctx = canvas?.getContext('2d')
    if (!card || !canvas || !ctx) return

    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)')
    const fine = window.matchMedia('(pointer: fine)')
    const tau = Math.PI * 2
    const stars = Array.from({ length: 55 }, (_, i) => ({
      x: (i * 0.618034 + 0.08) % 1,
      y: (i * 0.414214 + 0.13) % 1,
      phase: i * 2.39996,
      speed: 0.62 + (i % 11) * 0.055,
      radius: 0.48 + (i % 7) * 0.12,
    }))
    let width = 0
    let height = 0
    let frame = 0
    let last = 0
    let time = 0
    let amplitude = 1
    let hovering = false
    let visible = true

    const draw = () => {
      ctx.clearRect(0, 0, width, height)
      const mid = height * 0.5
      const lift = height * amplitude
      // Two cubic segments share a tangent at the emblem. Only the control points move.
      for (let i = 0; i < 24; i++) {
        const band = i / 23 - 0.5
        const phase = time * 0.56 + band * 2.1
        const crest = Math.sin(phase)
        const drift = Math.cos(time * 0.37 - band * 2.6)
        const center = mid + lift * (0.027 * crest + band * 0.044)
        const slope = lift * (0.33 * drift - 0.22 * band)
        ctx.globalAlpha = 0.15 + 0.16 * (1 - Math.abs(band * 2))
        ctx.beginPath()
        ctx.moveTo(-2, mid + lift * (0.12 * crest + 0.2 * band))
        ctx.bezierCurveTo(
          width * 0.17, mid + lift * (-0.35 * drift + 0.48 * band),
          width * 0.30, center + slope, width * 0.5, center,
        )
        ctx.bezierCurveTo(
          width * 0.70, center - slope,
          width * 0.83, mid + lift * (0.4 * Math.sin(phase + 1.1) - 0.46 * band),
          width + 2, mid + lift * (0.12 * drift + 0.18 * band),
        )
        ctx.stroke()
      }

      for (const star of stars) {
        const pulse = time * star.speed + star.phase
        const x = star.x * width + Math.sin(pulse * 0.32) * 3
        const y = star.y * height + Math.cos(pulse * 0.42) * 2.4
        const light = 0.46 + 0.25 * Math.sin(pulse)
        if (star.radius > 1) {
          ctx.globalAlpha = light * 0.13
          ctx.beginPath()
          ctx.arc(x, y, star.radius * 2.7, 0, tau)
          ctx.fill()
        }
        ctx.globalAlpha = light
        ctx.beginPath()
        ctx.arc(x, y, star.radius, 0, tau)
        ctx.fill()
      }
      ctx.globalAlpha = 1
    }

    const tick = (now: number) => {
      const dt = last ? Math.min(0.05, (now - last) / 1000) : 0
      last = now
      time += dt
      amplitude += ((hovering ? 1.25 : 1) - amplitude) * (1 - Math.exp(-dt * 5))
      draw()
      frame = requestAnimationFrame(tick)
    }

    const resetPointer = () => {
      hovering = false
      card.style.removeProperty('--mx')
      card.style.removeProperty('--my')
      card.removeAttribute('data-lit')
    }
    const movePointer = (event: PointerEvent) => {
      if (reduced.matches || !fine.matches || event.pointerType === 'touch') return
      const rect = card.getBoundingClientRect()
      const x = 2 * (event.clientX - rect.left) / rect.width - 1
      const y = 2 * (event.clientY - rect.top) / rect.height - 1
      card.style.setProperty('--mx', x.toFixed(3))
      card.style.setProperty('--my', y.toFixed(3))
      if (!hovering) card.setAttribute('data-lit', '')
      hovering = true
    }

    const sync = () => {
      cancelAnimationFrame(frame)
      last = 0
      const paused = document.hidden || !visible || !width || !height
      card.toggleAttribute('data-paused', paused)
      if (paused || reduced.matches || !fine.matches) resetPointer()
      if (paused) return
      if (reduced.matches) {
        time = 0
        amplitude = 1
        draw()
      } else {
        frame = requestAnimationFrame(tick)
      }
    }

    const resize = () => {
      // Cap the backing store on high-density phones; keep the drawing in CSS pixels.
      const dpr = Math.min(2, window.devicePixelRatio || 1)
      const w = canvas.clientWidth
      const h = canvas.clientHeight
      const pixelsX = Math.round(w * dpr)
      const pixelsY = Math.round(h * dpr)
      if (width === w && height === h && canvas.width === pixelsX && canvas.height === pixelsY) return
      width = w
      height = h
      canvas.width = pixelsX
      canvas.height = pixelsY
      if (width && height) {
        ctx.setTransform(pixelsX / width, 0, 0, pixelsY / height, 0, 0)
        const gradient = ctx.createLinearGradient(0, 0, width, 0)
        gradient.addColorStop(0, '#d9abff')
        gradient.addColorStop(0.45, '#ffb0cf')
        gradient.addColorStop(1, '#96f3e4')
        ctx.strokeStyle = gradient
        ctx.lineWidth = 0.8
        ctx.fillStyle = '#fff5ee'
      }
      sync()
    }

    const sizes = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(resize) : null
    const visibility = typeof IntersectionObserver !== 'undefined' ? new IntersectionObserver(([entry]) => {
      if (visible === entry.isIntersecting) return
      visible = entry.isIntersecting
      sync()
    }) : null
    resize()
    sizes?.observe(canvas)
    visibility?.observe(card)
    window.addEventListener('resize', resize)
    document.addEventListener('visibilitychange', sync)
    reduced.addEventListener('change', sync)
    fine.addEventListener('change', sync)
    card.addEventListener('pointermove', movePointer)
    card.addEventListener('pointerleave', resetPointer)
    card.addEventListener('pointercancel', resetPointer)

    return () => {
      cancelAnimationFrame(frame)
      sizes?.disconnect()
      visibility?.disconnect()
      window.removeEventListener('resize', resize)
      document.removeEventListener('visibilitychange', sync)
      reduced.removeEventListener('change', sync)
      fine.removeEventListener('change', sync)
      card.removeEventListener('pointermove', movePointer)
      card.removeEventListener('pointerleave', resetPointer)
      card.removeEventListener('pointercancel', resetPointer)
    }
  }, [])

  return (
    <aside ref={cardRef} className="glass showcase" aria-label="功能亮点">
      <div className="constellation" aria-hidden="true">
        <div className="aurora" />
        <canvas ref={canvasRef} className="ribbon" />
        <div className="orbit">
          {[0, 1].map(index => (
            <div key={index} className="track">
              <div className="plane"><div className="rotor"><i /></div></div>
            </div>
          ))}
        </div>
        <div className="sigil"><Logo /></div>
      </div>
      <div className="highlights">
        {highlights.map(([Icon, heading, caption]) => (
          <div key={heading}><Icon /><div><strong>{heading}</strong><small>{caption}</small></div></div>
        ))}
      </div>
    </aside>
  )
}

type Props = { android: AndroidInfo; platform: Platform; stats: Stats | null }

function Hero({ android, platform, stats }: Props) {
  const ctaLabel = platform === 'linux' ? 'Linux' : platform === 'android' ? 'Android' : 'Windows'
  return (
    <section className="hero">
      <div className="hero-copy">
        <div className="versions"><span className="status-dot" />Windows v{pcVersion}
          <b>·</b> Linux v{linuxVersion} <b>·</b> Android v{android.version} <b>·</b> 纯净免费开源
        </div>
        <h1>无限歌词<span className="hero-star">✦</span></h1>
        <p className="tagline">让歌词，浮在你的屏幕上。</p>
        <figure className="founder-note">
          <figcaption>作者初衷</figcaption>
          <blockquote>为了让更多人有免费的，更好的体验</blockquote>
        </figure>
        <p className="intro">在 Windows、Linux 和 Android 上，用最舒服的方式看歌词。电脑端支持 3D 艺术字、桌面歌词与灵动岛三态同开与独立双语，Linux 正式版已适配 X11 与原生 Wayland；手机端支持挖孔屏灵动岛与双击解锁。</p>
        {stats && <div className="stats">
          <span><Flame />累计已有 <strong>{stats.total.toLocaleString('zh-CN')}</strong> 人次下载体验</span>
          <span>Android {stats.android.toLocaleString('zh-CN')} 次</span>
          <span>Windows {stats.pc.toLocaleString('zh-CN')} 次</span>
          {stats.linux !== null && <span>Linux {stats.linux.toLocaleString('zh-CN')} 次</span>}
        </div>}
        <div className="hero-actions">
          <div className="hero-cta-row">
            <a href={'#/#' + platform} className="btn solid"><Download />下载 {ctaLabel} 版<ArrowDown /></a>
            <a href="#/notice#latest-release" className="btn secondary"><BookOpen />v{pcVersion} 正式版升级公告</a>
          </div>
          <div className="hero-sublinks">
            <a href="#/#preview" className="text-link preview-link"><CirclePlay />看效果演示</a>
            <span className="hero-sublinks-sep" aria-hidden="true">·</span>
            <a href="#/community" className="text-link community-link"><Sparkles />逛逛乐友广场</a>
            <span className="hero-sublinks-sep" aria-hidden="true">·</span>
            <a href="#/#mc-group" className="text-link mc-link"><Pickaxe />MC 公益服群</a>
          </div>
          <External href={repo} className="hero-star-nudge">
            <Star />
            <span>完全免费开源无广告，觉得好用欢迎去 GitHub 点颗 <strong>Star</strong> 支持持续维护</span>
            <ArrowUpRight />
          </External>
        </div>
      </div>
      <Showcase />
    </section>
  )
}

const differences = [
  ['播放器', '网易云、QQ 音乐、酷狗与系统媒体会话', 'SPlayer-Next'],
  ['播放同步', '系统媒体会话与窗口识别', '本机直连毫秒时钟，跟随拖动与暂停'],
  ['歌词来源', '可选单一或混合词源', '优先原曲歌词，缺词时自动多源查找'],
  ['逐字与双语', '取决于所选词源', '直通逐字、译文、罗马音与和声'],
  ['AI 联动', '可回看本地乐评', '生成乐评与翻译，回传双语 TTML'],
  ['开启方式', '安装独立版即可使用', '开启播放器外部 API（14558），选中 SPlayer-Next'],
]

function Modes() {
  return (
    <details className="modes">
      <summary><CircleHelp />普通模式 vs ✦ 超级模式<ChevronDown /></summary>
      <table>
        <thead><tr><th>对比项</th><th>普通模式</th><th>超级模式</th></tr></thead>
        <tbody>{differences.map(([name, base, extra]) =>
          <tr key={name}><th scope="row">{name}</th><td>{base}</td><td>{extra}</td></tr>)}</tbody>
      </table>
    </details>
  )
}

function PlatformHead({ kind, version, suggested }: { kind: Platform; version: string; suggested: boolean }) {
  const meta = kind === 'pc'
    ? { Icon: Monitor, title: 'Windows 电脑版' }
    : kind === 'linux'
      ? { Icon: Terminal, title: 'Linux 电脑版' }
      : { Icon: Smartphone, title: 'Android 手机版' }
  return (
    <div className="platform-head">
      <div className="icon-box"><meta.Icon /></div>
      <div><h3>{meta.title}</h3><small>正式版 · v{version}</small></div>
      {suggested && <span className="pill"><Check />当前设备</span>}
    </div>
  )
}

function EdgeCompanionInstall() {
  return (
    <div className="edition">
      <External href={edgeAddonUrl} className="btn secondary">
        <span>🌐 Edge 扩展商店一键安装「网页听歌伴侣」</span><ArrowUpRight />
      </External>
      <p>Edge 用户在商店确认添加即可，无需手动解压或开启开发者模式。安装后刷新音乐网页即可同步。</p>
    </div>
  )
}

function LinuxCard({ suggested }: { suggested: boolean }) {
  const [installKind, setInstallKind] = useState<'bundle' | 'standalone'>('bundle')
  const activeCmd = installKind === 'bundle' ? linuxInstallBundleCmd : linuxInstallCmd
  return (
    <article className="glass card platform linux" id="linux">
      <PlatformHead kind="linux" version={linuxVersion} suggested={suggested} />
      <div className="edition linux-lazy-edition">
        <h4>一行懒人安装命令 <span className="pill">最省心</span></h4>
        <div className="lazy-tabs" role="tablist" aria-label="选择 Linux 一行安装模式">
          <button type="button" role="tab" aria-selected={installKind === 'bundle'}
            onClick={() => setInstallKind('bundle')}>含 SPlayer AI 全家桶 · 推荐</button>
          <button type="button" role="tab" aria-selected={installKind === 'standalone'}
            onClick={() => setInstallKind('standalone')}>仅安装无限歌词</button>
        </div>
        <div className="lazy-cmd">
          <div className="lazy-cmd-row">
            <code>{activeCmd}</code>
            <CopyButton value={activeCmd}>复制</CopyButton>
          </div>
          <p className="lazy-hint">
            自动选 X11/Wayland 版、无 <code>libfuse2</code> 自动兜底并创建菜单图标 · 需要卸载或 <code>wget</code>？
            <a className="text-link inline-link" href="#/notice#linux-guide">看下方说明</a>
          </p>
        </div>
      </div>
      <div className="edition">
        <h4>原生双击安装包 <span className="pill">免终端</span></h4>
        <p>像 Windows 一样双击即可安装，无需 FUSE2 且自动建图标；RPM 版额外内置原生 Wayland 穿透支持。</p>
        <PackageButton primary file={linuxPackages.deb}>Ubuntu / Debian / Mint · DEB</PackageButton>
        <PackageButton file={linuxPackages.rpm}>Fedora / openSUSE · RPM</PackageButton>
      </div>
      <details className="modes linux-more">
        <summary>
          <Download />
          <span>SPlayer AI 离线整合包 (.tar.gz) · 通用 / Wayland AppImage（全发行版）</span>
          <ChevronDown />
        </summary>
        <div className="linux-more-body">
          <PackageButton primary file={linuxPackages.bundle}>SPlayer-Next AI 离线整合包 · TAR.GZ</PackageButton>
          <PackageButton file={linuxPackages.universal}>通用单提词器（X11 / GNOME）· AppImage</PackageButton>
          <PackageButton file={linuxPackages.wayland}>原生 Wayland 增强版（KDE 6 / Hyprland）· AppImage</PackageButton>
          <div className="linux-more-uninstall">
            <span>一键卸载（默认保留用户配置）：</span>
            <div className="lazy-cmd-row">
              <code>{linuxUninstallCmd}</code>
              <CopyButton value={linuxUninstallCmd}>复制</CopyButton>
            </div>
          </div>
        </div>
      </details>
      <EdgeCompanionInstall />
      <div className="quick-start linux-quick-start">
        <ol>{['复制命令或双击 DEB/RPM', '按需选全家桶或单提词器', '点应用菜单图标开听'].map(step => <li key={step}>{step}</li>)}</ol>
        <a className="text-link" href="#/notice#linux-guide"><BookOpen />查看 Linux 零基础安装与排障说明<ArrowUpRight /></a>
      </div>
    </article>
  )
}

function DownloadChoices({ android, platform }: Omit<Props, 'stats'>) {
  return (
    <section aria-labelledby="downloads">
      <div className="section-head">
        <h2 id="downloads">下载中心</h2>
        <div className="platform-jumps">
          <a href="#/#pc"><Monitor /> Windows</a>
          <a href="#/#linux"><Terminal /> Linux</a>
          <a href="#/#android"><Smartphone /> Android</a>
        </div>
      </div>
      <div className={'columns downloads prefer-' + platform}>
        <article className="glass card platform pc" id="pc">
          <PlatformHead kind="pc" version={pcVersion} suggested={platform === 'pc'} />
          <div className="edition">
            <h4>Windows AI 全家桶整合包 <span className="pill">推荐</span></h4>
            <p>含无限歌词、SPlayer-Next 和 AI 音乐助手。全新 Qt6 架构支持网页听歌伴侣、通用 OpenGL 2.0 GPU 加速与自动降负。老电脑可选复古极速模式。</p>
            <PackageButton primary file={pcPackages.bundle}>下载整合包 · ZIP</PackageButton>
          </div>
          <div className="edition">
            <h4>无限歌词独立安装包</h4>
            <p>沿用现有播放器。网易云、QQ 音乐和酷狗三大词源已修复，网页伴侣可按网易云与 QQ 曲目 ID 直接取词。v2.1.1 老用户可原位无损迁移配置和本地歌词库。</p>
            <PackageButton file={pcPackages.setup}>下载独立版 · EXE</PackageButton>
          </div>
          <EdgeCompanionInstall />
          <Modes />
          <div className="beta-callout">
            <BookOpen aria-hidden="true" />
            <div>
              <a className="text-link" href="#/notice#latest-release">v2 → v3 详尽升级公告<ArrowRight /></a>
              <a className="text-link" href="#/beta">32 位 Win7/XP 强兼复古版 / v2.1.1 历史归档<ArrowRight /></a>
            </div>
          </div>
        </article>
        <LinuxCard suggested={platform === 'linux'} />
        <article className="glass card platform android" id="android">
          <PlatformHead kind="android" version={android.version} suggested={platform === 'android'} />
          <div className="edition">
            <h4>新用户正式安装包 <span className="pill">首次安装</span></h4>
            <p>第一次使用请选择正式版。内置 3D 艺术提词、经典桌面歌词（智能换行 + 锁定双击解锁）与挖孔屏灵动岛，三形态独立双语设置，支持自定义字体与 6 套主题。</p>
            <PackageButton primary file={android.release}>下载正式版 · APK</PackageButton>
          </div>
          <div className="edition">
            <h4>老用户无缝覆盖更新包</h4>
            <p>适用于旧签名版本，覆盖安装免重开权限。应用内更新安装后自动清理安装包。不确定时请用 App 内「支持」页更新。</p>
            <PackageButton file={android.legacy}>下载旧签名更新包 · APK</PackageButton>
          </div>
          <div className="quick-start">
            <ol>{['允许悬浮窗', '开启通知使用权', '启动悬浮提词'].map(step => <li key={step}>{step}</li>)}</ol>
            <a className="text-link" href="#/notice#permissions"><ShieldCheck />查看权限用途透明说明<ArrowUpRight /></a>
          </div>
        </article>
      </div>
    </section>
  )
}

function MinecraftBanner() {
  return (
    <section className="glass card minecraft home-minecraft" id="mc-group" aria-label="Minecraft 公益服务器与交流群">
      <div>
        <h2><Pickaxe />作者自建 Minecraft 公益服务器 · 同好交流群 <span className="pill">欢迎加入</span></h2>
        <p>听歌之余想一起玩 MC 生存与建造，或交流提词器玩法、第一时间看更新动态？欢迎加入 QQ 群查看入服方式，纯净公益、免费畅玩！</p>
      </div>
      <div className="group-code"><small>QQ 交流与入服群</small><strong>{groupNumber}</strong></div>
      <CopyButton value={groupNumber}>复制群号</CopyButton>
    </section>
  )
}

function Community() {
  return (
    <section className="columns community" aria-label="支持与开源">
      <article className="glass card sponsor">
        <h2><CupSoda />请作者喝一瓶冰可乐</h2>
        <div className="donate">
          <a href="/app/sponsor_wechat.jpg" target="_blank" rel="noopener noreferrer" title="打开原图">
            <img src="/app/sponsor_wechat.jpg" loading="lazy" alt="鱼氏的微信赞赏码，点击查看原图" />
          </a>
          <div>
            <p className="price">¥3.00 <span>微信赞赏</span></p>
            <p>「来杯可乐就行」 · 鱼氏</p>
            <p>感谢你支持开发。软件免费，分享给朋友也是一份鼓励。</p>
          </div>
        </div>
        <div className="actions">
          <CopyButton value={official}>复制官网链接</CopyButton>
          <Feedback>反馈 Bug / 建议</Feedback>
        </div>
      </article>
      <article className="glass card credits">
        <h2><Heart />致谢与开源声明</h2>
        <p>项目按 GPL-3.0 开源，由 Google Gemini（Antigravity）与 OpenAI GPT / Codex 协同辅助开发。</p>
        <p>感谢 <strong>newnew114514/LimbusLyric</strong>（GPL-3.0）提供桌面版基础，以及 <strong>SPlayer-Dev/SPlayer-Next</strong>（AGPL-3.0）提供播放器与直连能力。</p>
        <p>如果无限歌词帮到了你，去 GitHub 点一颗 Star 就是对免费开源项目最好的鼓励。</p>
        <div className="actions">
          <External href={repo} className="star-cta"><Star />去 GitHub 点 Star</External>
          <External href="https://github.com/newnew114514/LimbusLyric">LimbusLyric<ExternalLink /></External>
          <External href="https://github.com/SPlayer-Dev/SPlayer-Next">SPlayer-Next<ExternalLink /></External>
        </div>
      </article>
    </section>
  )
}

export default function Downloads(props: Props) {
  return (
    <>
      <Hero {...props} />
      <PreviewStage />
      <DownloadChoices android={props.android} platform={props.platform} />
      <MinecraftBanner />
      <Community />
    </>
  )
}

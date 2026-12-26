import { useEffect, useRef, useState, type FormEvent } from 'react'
import {
  ArrowRight, ArrowUpRight, BatteryCharging, Bell, Box, Check, CircleAlert, FileType2,
  Github, LoaderCircle, Megaphone, MessageSquare, Send,
  FlaskConical, Globe2, Layers3, LockKeyhole, Monitor, PackageCheck,
  Pickaxe, ShieldCheck, Smartphone, Sparkles, Terminal, type LucideIcon,
} from 'lucide-react'
import { CopyButton, External, Feedback, Logo, PackageButton, PageTitle } from './components'
import {
  allIssues, androidFallback, groupNumber, issues, linuxLog, linuxVersion,
  pcBetaPackages, pcBetaRelease, pcBetaVersion, pcLog, pcVersion, repo, submitFeedback,
  type AndroidInfo, type Platform, type Release,
} from './data'

export function Beta() {
  return (
    <>
      <section className="glass beta-cover">
        <Logo beta />
        <div>
          <span className="eyebrow"><FlaskConical />WuxianLyric v{pcBetaVersion} Experimental</span>
          <h1>可选实验版本</h1>
          <p>全新 Qt6 跨平台架构现已推出 Windows v{pcBetaVersion} 可选实验重构版，保留 Windows v{pcVersion} 稳定正式版通道，欢迎自由尝鲜体验！</p>
        </div>
      </section>
      <div className="advisory">
        <CircleAlert />
        <p><strong>这是一次实验性质的全新跨平台架构尝试</strong>　Windows v{pcBetaVersion} 不会覆盖旧版 v{pcVersion} 正式版通道，随时可与稳定版区分使用。非常欢迎大家尝鲜体验、多点软件内或网站「提交反馈」帮助一起打磨，也欢迎顺便去 <a className="text-link" href="#/community">「巴士乐友广场」</a> 看看大家在听什么歌、聊聊新版本感受！</p>
      </div>

      <section className="glass card pc beta-hero-card">
        <div className="beta-hero-head">
          <h2><Monitor />Windows 电脑版 v{pcBetaVersion}（可选实验重构版）</h2>
          <span className="pill"><FlaskConical />实验重构 · 不覆盖 v{pcVersion}</span>
        </div>
        <span className="release-tag">发布日期 {pcBetaRelease.date} · 全新 PySide6 / Qt6 架构 · 提供 SPlayer AI 整合包与独立安装包</span>
        <ul className="feature-list">
          {pcBetaRelease.notes.map((note, i) => (
            <li key={i}><Check /><span>{note}</span></li>
          ))}
        </ul>
        <div className="beta-downloads">
          <PackageButton primary file={pcBetaPackages.bundle}>
            Windows v{pcBetaVersion} 实验版 · SPlayer-Next AI 整合包 · ZIP
          </PackageButton>
          <PackageButton file={pcBetaPackages.setup}>
            Windows v{pcBetaVersion} 实验版 · 单提词器独立安装包 · EXE
          </PackageButton>
        </div>
        <div className="actions beta-actions">
          <Feedback className="btn solid">提交尝鲜反馈</Feedback>
          <a className="btn secondary" href="#/community"><Sparkles />逛逛巴士乐友广场</a>
          <a className="text-link" href="#/#pc">需要稳妥日常使用？返回 Windows v{pcVersion} 正式版<ArrowRight /></a>
        </div>
      </section>

      <div className="columns beta-cards">
        <section className="glass card linux">
          <h2><Terminal />Linux 电脑版 v{linuxVersion} 正式版</h2>
          <span className="release-tag">v{linuxVersion} · Linux 首个正式版（X11 + 原生 Wayland）</span>
          <p>与 Windows v{pcBetaVersion} 实验版共享同一套 Qt6 跨平台架构：支持 X11 / i3wm 与 KDE 6 / Hyprland / Sway / Niri 原生 Wayland，提供 SPlayer-Next AI 整合包、双版 AppImage 与一行懒人安装命令。</p>
          <a className="btn secondary" href="#/#linux">前往 Linux 正式版下载区<ArrowRight /></a>
        </section>
        <section className="glass card android">
          <h2><Smartphone />稳定正式版通道</h2>
          <span className="release-tag">Windows v{pcVersion} · Android v{androidFallback.version} · 正式版持续保留</span>
          <p>日常追求稳妥的用户可继续使用 Windows v{pcVersion} 正式版与 Android v{androidFallback.version} 正式版（支持挖孔屏灵动岛、三形态独立双语与应用内自动匹配签名更新）。</p>
          <div className="actions">
            <a className="btn secondary" href="#/#pc">Windows v{pcVersion} 正式版<ArrowRight /></a>
            <a className="btn secondary" href="#/#android">Android v{androidFallback.version} 正式版<ArrowRight /></a>
          </div>
        </section>
      </div>
    </>
  )
}

function Timeline({ platform, items }: { platform: Platform; items: Release[] }) {
  const meta = platform === 'pc'
    ? { Icon: Monitor, title: 'Windows PC（稳定正式通道）' }
    : platform === 'linux'
      ? { Icon: Terminal, title: 'Linux 电脑版（v3.0.0 正式版）' }
      : { Icon: Smartphone, title: 'Android 手机版' }
  return (
    <article className={'glass card timeline ' + platform}>
      <h2><meta.Icon />{meta.title}</h2>
      {platform === 'pc' && (
        <div className="exp-banner">
          <FlaskConical aria-hidden="true" />
          <div>
            <strong>Windows v{pcBetaVersion} 可选实验重构版已同步上线</strong>
            <span>全新 Qt6 跨平台架构独立于 v{pcVersion} 稳定通道，支持 120Hz 退场与严格播放器锁定。</span>
          </div>
          <a className="text-link" href="#/beta">前往实验版本<ArrowRight /></a>
        </div>
      )}
      <ol>
        {items.map(({ version, date, title, notes }, index) => (
          <li key={version + '-' + index}>
            <div className="time-head">
              <strong>v{version.replace(/^v/i, '')}</strong>
              {index === 0 && <span className="pill">最新</span>}
              <time>{date}</time>
            </div>
            <h3>{title}</h3>
            <ul>{notes.map((note, i) => <li key={i}>{note}</li>)}</ul>
          </li>
        ))}
      </ol>
    </article>
  )
}

export function Changelog({ android, platform }: { android: AndroidInfo; platform: Platform }) {
  const [active, setActive] = useState<Platform>(platform)
  const items = active === 'pc' ? pcLog : active === 'linux' ? linuxLog : android.changelog
  return (
    <>
      <PageTitle title="版本更新日志" tag="Release notes">按平台查看 Windows、Linux 与 Android 每个版本的新功能、体验改进与问题修复。</PageTitle>
      <div className="switcher changelog-switcher" role="group" aria-label="切换平台">
        <button aria-pressed={active === 'pc'} onClick={() => setActive('pc')}><Monitor />Windows</button>
        <button aria-pressed={active === 'linux'} onClick={() => setActive('linux')}><Terminal />Linux</button>
        <button aria-pressed={active === 'android'} onClick={() => setActive('android')}><Smartphone />Android</button>
      </div>
      <div className="timelines single-timeline">
        <Timeline platform={active} items={items} />
      </div>
    </>
  )
}

const permissions: [LucideIcon, string, string][] = [
  [Layers3, '悬浮窗', '在其他应用上方显示歌词。歌词层支持点击穿透，不接管下方应用的操作。'],
  [Bell, '通知使用权', '只用于获取系统媒体会话，跟随歌名、歌手、进度和播放状态。绝不读取聊天内容、短信或其他通知正文。'],
  [BatteryCharging, '忽略电池优化与常驻通知', '按需允许后台运行，减少熄屏断词。常驻通知展示服务状态，可随时一键停止悬浮提词。'],
  [Globe2, 'HTTPS 联网', '向选用的歌词服务提交歌名和歌手来搜索歌词，并向官网检查更新、下载新版。歌词缓存保存在本机。'],
  [PackageCheck, '安装未知应用', '仅在你选择应用内更新时申请。校验安装包后交给系统安装器，最后一步由你确认。'],
  [FileType2, '导入字体与图片', '通过 Android 系统文件选择器（SAF）只打开你选中的文件，无需申请读取整个存储空间的权限。'],
]

export function Notice() {
  return (
    <>
      <PageTitle title="公告与权限" tag="Notice">查看最新版本更新公告、Android 权限用途、平台支持情况和社区消息。</PageTitle>
      <section className="glass card linux release-notice" id="latest-release">
        <h2><Megaphone />v{linuxVersion} 跨平台实验性尝试 · Linux 正式发布 · Windows 可选实验版上线</h2>
        <span className="release-tag">发布日期 2026-12-26 · Linux v{linuxVersion} 正式版 &amp; Windows v{pcBetaVersion} 可选实验版上线（Windows v{pcVersion} 与 Android v{androidFallback.version} 正式版继续保留）</span>
        <div className="advisory">
          <CircleAlert />
          <p><strong>实验性质架构说明</strong>　这是一次实验性质的全新 Qt6 跨平台架构尝试：Windows 原 v{pcVersion} 正式版继续保留且绝不被覆盖，v{pcBetaVersion} 作为可选实验版供大家尝鲜，Linux 版则作为首个正式版正式发布。</p>
        </div>
        <ul className="feature-list">
          <li><Terminal /><span>Linux v{linuxVersion} 正式版全面适配 X11（含 i3wm / 平铺 WM 提示）、原生 Wayland（zwlr_layer_shell_v1 覆盖 KDE Plasma 6 / Hyprland / Sway / Niri）及 GNOME 友好兼容模式，并附带一行懒人安装命令自动选包建图标。</span></li>
          <li><Monitor /><span>无论 Linux 正式版还是 Windows v{pcBetaVersion} 实验版，均提供「SPlayer-Next AI 整合包」与「单提词器」双形态，开箱支持三态同开、独立双语、120Hz 丝滑退场与严格播放器锁定（看视频不蹦歌词）。</span></li>
          <li><MessageSquare /><span>欢迎大家多写反馈！新版软件主界面顶部内置「💬 提交反馈」，可一键自动附带今日脱敏排障日志（支持发送前全文预览），帮助我们快速定位实机问题。</span></li>
          <li><Sparkles /><span>也非常欢迎去「巴士乐友广场」（软件内插件或官网 #/community 三端互通）逛逛，分享正在听的好歌、聊聊 v{linuxVersion} 跨平台版本的使用体验！</span></li>
        </ul>
        <div className="actions">
          <a href="#/#linux" className="btn solid">前往 Linux 正式版<ArrowRight /></a>
          <a href="#/beta" className="btn secondary"><FlaskConical />尝鲜 Windows v{pcBetaVersion} 实验版</a>
          <a href="#/community" className="btn secondary"><Sparkles />去乐友广场看看</a>
          <Feedback className="btn secondary">提交反馈</Feedback>
        </div>
      </section>
      <section className="glass card permissions android" id="permissions">
        <h2><LockKeyhole />Android 手机端权限用途透明说明</h2>
        <div className="permission-grid">
          {permissions.map(([Icon, title, description]) => (
            <div key={title}>
              <Icon /><div><h3>{title}</h3><p>{description}</p></div>
            </div>
          ))}
        </div>
        <div className="promise">
          <span><ShieldCheck />隐私承诺 · 不读取聊天和短信内容，不扫描手机文件。</span>
          <External className="text-link" href={repo + '/tree/main/android'}>查看 Android 源码<ArrowUpRight /></External>
        </div>
      </section>
      <div className="columns notices">
        <section className="glass card">
          <h2><Smartphone />为什么不支持 iOS？</h2>
          <p>无限歌词需要在其他应用上方持续绘制能点击穿透的歌词，并跟随第三方播放器进度。iOS 对跨应用悬浮显示和后台运行有限制，目前没有 iPhone 版本。</p>
        </section>
        <section className="glass card">
          <h2><Box />为什么暂不支持纯血鸿蒙？</h2>
          <p>纯血鸿蒙无法直接运行现有 Android APK。悬浮窗、媒体会话与后台服务都需要重新适配。</p>
          <p className="compat"><Check />鸿蒙 2 / 3 / 4 仍可安装使用 Android 版。</p>
        </section>
      </div>
      <section className="glass card minecraft">
        <div>
          <h2><Pickaxe />作者自建 Minecraft 公益服务器</h2>
          <p>想一起玩生存和建造？加入 QQ 群，查看入服方式。</p>
        </div>
        <div className="group-code"><small>QQ 群号</small><strong>{groupNumber}</strong></div>
        <CopyButton value={groupNumber}>复制群号</CopyButton>
      </section>
    </>
  )
}

const feedbackPlatforms = [
  'Android 手机版',
  'Windows 电脑版（独立安装包）',
  'Windows 电脑版（SPlayer 整合包）',
  'Windows 电脑版（v3.0.0 实验版）',
  'Linux 电脑版（单提词器 AppImage）',
  'Linux 电脑版（SPlayer 整合包）',
  '官网 / 其他',
]
const feedbackTypes = ['Bug 反馈', '功能建议', '体验优化', '其他']

type FeedbackResult = { kind: 'success' | 'error'; text: string }

export function FeedbackPage({ platform }: { platform: Platform }) {
  const [content, setContent] = useState('')
  const [pending, setPending] = useState(false)
  const [result, setResult] = useState<FeedbackResult | null>(null)
  const request = useRef<AbortController | null>(null)
  const description = useRef<HTMLTextAreaElement>(null)
  const count = Array.from(content).length

  useEffect(() => () => {
    request.current?.abort()
    request.current = null
  }, [])

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (request.current) return
    const trimmed = content.trim()
    if (Array.from(trimmed).length < 4 || count > 2000) {
      setResult({ kind: 'error', text: '请填写 4 至 2000 字的详细描述，首尾空白不计入最少字数。' })
      description.current?.focus()
      return
    }
    const form = new FormData(event.currentTarget)
    const field = (name: string) => String(form.get(name) ?? '').trim()
    const controller = new AbortController()
    request.current = controller
    setPending(true)
    setResult(null)
    const timer = window.setTimeout(() => controller.abort(), 20000)
    try {
      const id = await submitFeedback({
        platform: field('platform'), category: field('category'), version: field('version'),
        env: field('env'), content: trimmed, contact: field('contact'),
      }, controller.signal)
      if (request.current === controller) {
        setContent('')
        setResult({ kind: 'success', text: '已收到你的反馈，编号 #' + id + '。感谢你的帮助！' })
      }
    } catch (error) {
      if (request.current !== controller) return
      const message = controller.signal.aborted ? '请求超时，暂时无法确认是否送达。请稍后再试。'
        : error instanceof Error && !(error instanceof TypeError) ? error.message
        : '连接失败，请检查网络后重试。你的描述已保留。'
      setResult({ kind: 'error', text: message })
    } finally {
      window.clearTimeout(timer)
      if (request.current === controller) {
        request.current = null
        setPending(false)
      }
    }
  }

  return (
    <>
      <PageTitle title="反馈建议" tag="Feedback">连不上 GitHub？直接在这里提交。想公开讨论或跟进修复进度，也可以使用 GitHub Issues。</PageTitle>
      <div className="columns feedback-layout">
        <section className="glass card feedback-direct">
          <div className="feedback-heading">
            <h2><MessageSquare />站内直连反馈</h2>
            <span className="pill">免翻墙 · 无需登录</span>
          </div>
          <form onSubmit={send} aria-busy={pending}>
            <fieldset disabled={pending}>
              <label>使用平台
                <select name="platform" defaultValue={
                  platform === 'linux'
                    ? 'Linux 电脑版（单提词器 AppImage）'
                    : platform === 'pc'
                      ? 'Windows 电脑版（独立安装包）'
                      : 'Android 手机版'
                }>
                  {feedbackPlatforms.map(item => <option key={item}>{item}</option>)}
                </select>
              </label>
              <label>反馈类型
                <select name="category">
                  {feedbackTypes.map(item => <option key={item}>{item}</option>)}
                </select>
              </label>
              <label>软件版本
                <input name="version" maxLength={32} placeholder={`Linux v${linuxVersion} / Windows v${pcVersion} 或 v${pcBetaVersion} / Android v${androidFallback.version}`} />
              </label>
              <label><span>系统与播放器环境 <small>选填</small></span>
                <input name="env" maxLength={80} placeholder={
                  platform === 'linux'
                    ? 'Arch KDE 6 Wayland + SPlayer-Next'
                    : platform === 'pc'
                      ? 'Win11 + SPlayer-Next'
                      : '小米 14 + 网易云'
                } />
              </label>
              <label className="full-field">
                <span className="description-head">
                  <span>详细描述 <small>必填 · 至少 4 字</small></span>
                  <small id="description-count">{count} / 2000</small>
                </span>
                <textarea name="content" ref={description} required rows={6} value={content}
                  aria-describedby="description-count" placeholder="当时做了什么？实际发生了什么？你希望看到怎样的结果？"
                  onChange={event => {
                    setContent(Array.from(event.currentTarget.value).slice(0, 2000).join(''))
                    setResult(null)
                  }} />
              </label>
              <label className="full-field"><span>联系方式 <small>选填</small></span>
                <input name="contact" maxLength={80} placeholder="QQ 或邮箱，便于作者回访" />
              </label>
            </fieldset>
            <p className="feedback-privacy"><ShieldCheck />站内反馈不会发布到 GitHub。系统会记录 IP 用于防刷，请勿填写密码或 API Key。</p>
            {result && <p className={'feedback-result ' + result.kind}
              role={result.kind === 'error' ? 'alert' : 'status'}>
              {result.kind === 'error' ? <CircleAlert /> : <Check />}{result.text}
            </p>}
            <button type="submit" className="btn solid" disabled={pending}>
              {pending ? <><LoaderCircle className="sending" />正在提交…</> : <><Send />提交反馈</>}
            </button>
          </form>
        </section>
        <aside className="glass card feedback-public">
          <h2><Github />GitHub Issues 公开追踪</h2>
          <p>适合能访问 GitHub 的用户。你可以附上截图、查找已知问题，与开发者讨论并跟进修复进度。</p>
          <p>内容会公开展示，上传前请遮住个人信息。</p>
          <External href={issues} className="btn solid">在 GitHub 提交 Issue<ArrowUpRight /></External>
          <External href={allIssues}>查看全部公开 Issues<ArrowUpRight /></External>
          <div className="feedback-note">
            <p>安装、权限或系统兼容性有疑问？</p>
            <a href="#/notice" className="text-link"><Megaphone />公告与权限说明<ArrowRight /></a>
          </div>
        </aside>
      </div>
    </>
  )
}

import { useEffect, useRef, useState, type FormEvent } from 'react'
import {
  ArrowRight, ArrowUpRight, BatteryCharging, Bell, Box, Check, CircleAlert, FileType2,
  Github, LoaderCircle, Megaphone, MessageSquare, Send,
  FlaskConical, Globe2, ImagePlus, Layers3, LockKeyhole, Monitor, PackageCheck,
  Palette, Pickaxe, ShieldCheck, SlidersHorizontal, Smartphone, type LucideIcon,
} from 'lucide-react'
import { CopyButton, External, Feedback, Logo, PackageButton, PageTitle } from './components'
import { allIssues, betaPackages, betaVersion, groupNumber, issues, pcBetaPackages, pcBetaVersion, pcLog, pcVersion, repo, submitFeedback,
  type AndroidInfo, type Platform, type Release } from './data'

export function Beta() {
  return (
    <>
      <section className="glass beta-cover">
        <Logo beta />
        <div>
          <span className="eyebrow"><FlaskConical />LimbusLyric Beta</span>
          <h1>抢先体验</h1>
          <p>双端外观与配色大升级，第一时间尝鲜尚未并入正式版的新功能。</p>
        </div>
      </section>
      <div className="advisory">
        <CircleAlert />
        <p><strong>尝鲜须知</strong>　测试版可能存在兼容性问题，请先备份重要设置；Android 请选择与当前版本签名一致的安装包，Windows 可直接覆盖安装体验。</p>
      </div>
      <div className="columns beta-cards">
        <section className="glass card android">
          <h2><Smartphone />Android 手机版</h2>
          <span className="release-tag">v{betaVersion} · Build 8</span>
          <ul className="feature-list">
            <li><Palette />6 套主题，从暗夜玫瑰到纯黑极简。</li>
            <li><SlidersHorizontal />RGB 滑块自由调色，实时预览 HEX 色值。</li>
            <li><ImagePlus />通过系统文件选择器（SAF）导入手机图片，调节背景可见度，无需存储权限。</li>
          </ul>
          <PackageButton file={betaPackages.release} primary>新用户安装包 · APK</PackageButton>
          <PackageButton file={betaPackages.legacy}>旧签名更新包 · APK</PackageButton>
        </section>
        <section className="glass card pc">
          <h2><Monitor />Windows 电脑版</h2>
          <span className="release-tag">v{pcBetaVersion} · 抢先体验版</span>
          <ul className="feature-list">
            <li><MessageSquare />同步正式版 v1.9.4 内置 5 页「新手教程」与「提交反馈」：免开浏览器，自动扫描设备与播放器并直传官网反馈后台。</li>
            <li><ShieldCheck />「截屏自动关词」双层防护：截屏时自动临时隐藏桌面歌词并排除截图画面（Win10 2004+），截屏结束后自动恢复，不影响 OBS 独立输出。</li>
            <li><Palette />延续「八芒星 · 暗夜封面」默认主题、4 色实时自定义配色面板与体验版更新通道防误报保护。</li>
          </ul>
          <PackageButton file={pcBetaPackages.setup} primary>独立安装包 · EXE</PackageButton>
          <PackageButton file={pcBetaPackages.bundle}>SPlayer AI 整合包 · ZIP</PackageButton>
          <div className="feedback-note">
            <h3>试用时遇到问题？</h3>
            <p>请附上系统版本、提词器版本和复现步骤。上传截图前记得遮住个人信息。</p>
            <Feedback>反馈尝鲜体验</Feedback>
          </div>
        </section>
      </div>
    </>
  )
}

function Timeline({ platform, items }: { platform: Platform; items: Release[] }) {
  const pc = platform === 'pc'
  return (
    <article className={'glass card timeline ' + platform}>
      <h2>{pc ? <Monitor /> : <Smartphone />}{pc ? 'Windows PC' : 'Android'}</h2>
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
  const [active, setActive] = useState(platform)
  return (
    <>
      <PageTitle title="版本更新日志" tag="Release notes">按平台查看每个版本的新功能、体验改进与问题修复。</PageTitle>
      <div className="switcher" role="group" aria-label="切换平台">
        <button aria-pressed={active === 'pc'} onClick={() => setActive('pc')}><Monitor />Windows</button>
        <button aria-pressed={active === 'android'} onClick={() => setActive('android')}><Smartphone />Android</button>
      </div>
      <div className={'columns timelines show-' + active}>
        <Timeline platform="pc" items={pcLog} />
        <Timeline platform="android" items={android.changelog} />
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
  const latestPc = pcLog[0]
  return (
    <>
      <PageTitle title="公告与权限" tag="Notice">查看最新版本更新公告、Android 权限用途、平台支持情况和社区消息。</PageTitle>
      <section className="glass card pc release-notice" id="latest-release">
        <h2><Megaphone />最新更新公告 · Windows PC v{pcVersion} 正式版已发布</h2>
        <span className="release-tag">发布日期 {latestPc.date} · H96 扩展 1.18.2 · AI 音乐助手 1.5.1（基于 v1.9.2 纯稳定性与缺陷修复）</span>
        <ul className="feature-list">
          {latestPc.notes.map((note, i) => (
            <li key={i}><Check /><span>{note}</span></li>
          ))}
        </ul>
        <div className="actions">
          <a href="#/#pc" className="btn solid">前往下载 Windows v{pcVersion}<ArrowRight /></a>
          <a href="#/changelog" className="text-link">查看全部版本更新日志<ArrowRight /></a>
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
          <p>这套提词器需要在其他应用上方持续绘制能点击穿透的歌词，并跟随第三方播放器进度。iOS 对跨应用悬浮显示和后台运行有限制，目前没有 iPhone 版本。</p>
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
  'Android 手机版', 'Windows 电脑版（独立安装包）', 'Windows 电脑版（SPlayer 整合包）', '官网 / 其他',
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
                <select name="platform" defaultValue={feedbackPlatforms[platform === 'pc' ? 1 : 0]}>
                  {feedbackPlatforms.map(item => <option key={item}>{item}</option>)}
                </select>
              </label>
              <label>反馈类型
                <select name="category">
                  {feedbackTypes.map(item => <option key={item}>{item}</option>)}
                </select>
              </label>
              <label>软件版本
                <input name="version" maxLength={32} placeholder="Android v1.4.0 / Windows v1.9.3" />
              </label>
              <label><span>系统与播放器环境 <small>选填</small></span>
                <input name="env" maxLength={80} placeholder={platform === 'pc' ? 'Win11 + SPlayer-Next' : '小米 14 + 网易云'} />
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

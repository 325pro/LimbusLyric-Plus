import {
  ArrowDown, ArrowUpRight, AudioLines, Check, ChevronDown, CircleHelp, Code2, CupSoda,
  Download, ExternalLink, Flame, FlaskConical, Github, Heart, Layers3, Monitor, 
  ShieldCheck, Smartphone, type LucideIcon,
} from 'lucide-react'
import { CopyButton, External, Feedback, Logo, PackageButton } from './components'
import { official, pcPackages, pcVersion, repo, type AndroidInfo, type Platform, type Stats } from './data'

const highlights: [LucideIcon, string, string][] = [
  [Layers3, '3D 倾角艺术字', '悬浮显示，逐字入场'],
  [AudioLines, 'SPlayer 毫秒直连', '双语歌词与 AI 乐评'],
  [Smartphone, 'Android 原生', '纯净轻巧，无广告'],
  [Code2, '开源透明', '免费使用，源码可查'],
]

// A deterministic audio ribbon surrounds the supplied eight-pointed emblem.
function Showcase() {
  return (
    <aside className="glass showcase" aria-label="功能亮点">
      <div className="constellation" aria-hidden="true">
        <svg className="ribbon" viewBox="0 0 560 220" preserveAspectRatio="none">
          <defs>
            <linearGradient id="strand">
              <stop stopColor="#d9abff" /><stop offset=".45" stopColor="#ffb0cf" />
              <stop offset="1" stopColor="#96f3e4" />
            </linearGradient>
          </defs>
          <g fill="none" stroke="url(#strand)" strokeWidth=".75">
            {Array.from({ length: 25 }, (_, i) =>
              <path key={i} opacity={0.16 + i / 150}
                d={`M-10 ${95 + i * 2} C100 ${18 + i * 6} 136 ${210 - i * 3} 282 108 S445 ${30 + i * 7} 570 ${112 - i * 1.1}`} />
            )}
          </g>
          {Array.from({ length: 62 }, (_, i) =>
            <circle key={i} cx={(i * 137 + 24) % 560} cy={(i * i * 13 + 8) % 213}
              fill="#fff5ee" r={i % 5 === 0 ? 1.35 : 0.65} opacity={0.25 + (i % 6) / 10} />
          )}
        </svg>
        <div className="orbit"><i /><i /></div>
        <Logo />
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
  const mobile = platform === 'android'
  return (
    <section className="hero">
      <div className="hero-copy">
        <div className="versions"><span className="status-dot" />Windows v{pcVersion}
          <b>·</b> Android v{android.version} <b>·</b> 纯净免费开源
        </div>
        <h1>巴士提词器<span className="hero-star">✦</span></h1>
        <p className="tagline">让歌词，浮在你的屏幕上。</p>
        <p className="intro">边工作，边听歌。逐字浮现的艺术字跟随音乐，在桌面和手机上显示原文与译文。点击穿透，操作不受打扰。</p>
        {stats && <div className="stats">
          <span><Flame />累计已有 <strong>{stats.total.toLocaleString('zh-CN')}</strong> 人次下载体验</span>
          <span>Android {stats.android.toLocaleString('zh-CN')}</span>
          <span>Windows {stats.pc.toLocaleString('zh-CN')}</span>
        </div>}
        <div className="actions hero-actions">
          <a href={'#/#' + platform} className="btn solid"><Download />下载 {mobile ? 'Android' : 'Windows'} 版<ArrowDown /></a>
          <a href="#/beta" className="btn secondary"><FlaskConical />抢先体验</a>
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

function PlatformHead({ pc, version, suggested }: { pc?: boolean; version: string; suggested: boolean }) {
  return (
    <div className="platform-head">
      <div className="icon-box">{pc ? <Monitor /> : <Smartphone />}</div>
      <div><h3>{pc ? 'Windows 电脑版' : 'Android 手机版'}</h3><small>正式版 · v{version}</small></div>
      {suggested && <span className="pill"><Check />当前设备</span>}
    </div>
  )
}

function DownloadChoices({ android, platform }: Omit<Props, 'stats'>) {
  return (
    <section aria-labelledby="downloads">
      <div className="section-head">
        <h2 id="downloads">下载中心</h2>
        <div className="platform-jumps"><a href="#/#pc"><Monitor /> Windows</a><a href="#/#android"><Smartphone /> Android</a></div>
      </div>
      <div className={'columns downloads prefer-' + platform}>
        <article className="glass card platform pc" id="pc">
          <PlatformHead pc version={pcVersion} suggested={platform === 'pc'} />
          <div className="edition">
            <h4>Windows AI 全家桶整合包 <span className="pill">推荐</span></h4>
            <p>包含提词器、SPlayer-Next 和 AI 音乐助手。解压后一键启动，配置模型即可生成乐评和双语歌词。</p>
            <PackageButton primary file={pcPackages.bundle}>下载整合包 · ZIP</PackageButton>
          </div>
          <div className="edition">
            <h4>单提词器独立安装包</h4>
            <p>继续使用熟悉的播放器。安装后默认进入普通模式，已有 SPlayer-Next 也可开启直连。</p>
            <PackageButton file={pcPackages.setup}>下载独立版 · EXE</PackageButton>
          </div>
          <Modes />
        </article>
        <article className="glass card platform android" id="android">
          <PlatformHead version={android.version} suggested={platform === 'android'} />
          <div className="edition">
            <h4>新用户正式安装包 <span className="pill">首次安装</span></h4>
            <p>第一次使用请选择正式版。四大词源自由排序，支持自定义字体、时间轴微调与双语歌词。</p>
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
        <div className="actions">
          <External href={repo}><Github />本项目</External>
          <External href="https://github.com/newnew114514/LimbusLyric">LimbusLyric<ExternalLink /></External>
          <External href="https://github.com/SPlayer-Dev/SPlayer-Next">SPlayer-Next<ExternalLink /></External>
        </div>
      </article>
    </section>
  )
}

export default function Downloads(props: Props) {
  return <><Hero {...props} /><DownloadChoices android={props.android} platform={props.platform} /><Community /></>
}

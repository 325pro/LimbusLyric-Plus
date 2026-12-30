import { useEffect, useRef, useState, type FormEvent } from 'react'
import {
  ArrowRight, ArrowUpRight, BatteryCharging, Bell, BookOpen, Box, Check, CircleAlert, FileType2,
  Github, LoaderCircle, Megaphone, MessageSquare, Send,
  FlaskConical, Globe2, Layers3, LockKeyhole, Monitor, PackageCheck,
  Pickaxe, ShieldCheck, Smartphone, Sparkles, Terminal, type LucideIcon,
} from 'lucide-react'
import { CopyButton, External, Feedback, Logo, PackageButton, PageTitle } from './components'
import {
  allIssues, androidFallback, groupNumber, issues,
  linuxInstallBundleCmd, linuxInstallCmd, linuxInstallWgetCmd, linuxLog, linuxUninstallCmd, linuxVersion,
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
            SPlayer-Next AI 整合包 · ZIP
          </PackageButton>
          <PackageButton file={pcBetaPackages.setup}>
            单提词器独立安装包 · EXE
          </PackageButton>
        </div>
        <div className="actions beta-actions">
          <Feedback className="btn solid">提交尝鲜反馈</Feedback>
          <a className="btn secondary" href="#/community"><Sparkles />逛逛乐友广场</a>
          <a className="text-link beta-back-link" href="#/#pc">日常稳妥使用？返回 Windows v{pcVersion} 正式版<ArrowRight /></a>
        </div>
      </section>

      <section className="glass card pc beta-hero-card" id="legacy-win32">
        <div className="beta-hero-head">
          <h2><Terminal />🕹️ 无限歌词 · 强兼复古版（纯 C 原生 32 位 x86 · 含艺术提词）</h2>
          <span className="pill">209 KB 单文件 · 艺术斜排 + 经典条</span>
        </div>
        <span className="release-tag">v{pcBetaVersion} 升级版 · 新增全屏斜排艺术提词（--art） · 原生兼容 Windows 7 32 位 / Windows XP SP3 / Wine / 512 MB 带屏工控机</span>
        <ul className="feature-list">
          <li><Check /><span><strong>真 32 位原生 PE32（209 KB / 艺术模式私有内存仅 3.31 MiB）</strong>：纯 C99 + Win32 GDI 编写，仅依赖 9 个 Windows 系统自带 DLL，零 Python / Qt / .NET / Aero / 数学库依赖，老家 32 位 Win7 甚至 XP 也能双击秒开！</span></li>
          <li><Check /><span><strong>全新「🎨 艺术提词模式（--art）」+ 经典双渲染</strong>：托盘一键切换或命令行加 <code>--art</code>（配置 <code>art=1</code>）即可开启经典巴士风全屏斜排艺术字（3 层景深堆叠 + 免 Aero 色键全屏点击穿透 + 480×320 防裁切），也可随时切回色键纯字/深色实体歌词条，0 逐帧动画定时器超省资源。</span></li>
          <li><Check /><span><strong>三种同步 + 整活彩蛋</strong>：支持本机 SPlayer-Next（14558）、经典播放器窗口标题（千千静听 / Winamp / foobar2000 / 网易云 / QQ 音乐等，HTTPS 失败自动降级 HTTP 兼容老证书）与本地 UTF-8/GBK 双语 `.lrc`；右键托盘可打开「本机强兼体检」，命令行加 <code>--demo --art</code> 即可播放离线双语艺术试音曲！</span></li>
        </ul>
        <div className="beta-downloads">
          <PackageButton primary file={pcBetaPackages.legacyWin32}>
            下载 32 位强兼复古版 · 单文件 EXE（209 KB）
          </PackageButton>
          <External href={repo + '/tree/main/legacy-win32'} className="btn secondary">
            查看纯 C 源码与使用说明<ArrowUpRight />
          </External>
        </div>
      </section>

      <div className="columns beta-cards">
        <section className="glass card linux">
          <h2><Terminal />Linux 电脑版 v{linuxVersion} 正式版</h2>
          <span className="release-tag">v{linuxVersion} · 原生 DEB/RPM、一行全家桶与 X11/Wayland 适配</span>
          <p>与 Windows v{pcBetaVersion} 实验版共享同一套 Qt6 跨平台架构：支持双击 .deb / .rpm 安装（免 FUSE2）、一行 --bundle 全家桶命令、离线 SPlayer-Next AI 整合包与通用 / 原生 Wayland 双版 AppImage。</p>
          <div className="actions">
            <a className="btn secondary" href="#/#linux">前往 Linux 下载区<ArrowRight /></a>
            <a className="text-link" href="#/notice#linux-guide"><BookOpen />Linux 零基础安装说明<ArrowRight /></a>
          </div>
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
      ? { Icon: Terminal, title: `Linux 电脑版（v${linuxVersion} 正式版）` }
      : { Icon: Smartphone, title: 'Android 手机版' }
  return (
    <article className={'glass card timeline ' + platform}>
      <h2><meta.Icon />{meta.title}</h2>
      {platform === 'pc' && (
        <div className="exp-banner">
          <FlaskConical aria-hidden="true" />
          <div>
            <strong>Windows v{pcBetaVersion} 可选实验重构版已同步上线</strong>
            <span>全新 Qt6 跨平台架构独立于 v{pcVersion} 稳定通道，支持通用 GPU 加速、经典巴士 3D 环绕、16 层景深与丝滑缓隐。</span>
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

const linuxChoiceRows: [string, string, string][] = [
  ['Ubuntu / Mint / Debian / Deepin', '双击 .deb 安装包（或一行命令）', '零终端、免 libfuse2，装完直接从菜单启动'],
  ['Fedora / openSUSE', '双击 .rpm 安装包（或一行命令）', '内置原生 Wayland 穿透，免 libfuse2'],
  ['Arch / Manjaro / 其他发行版', '一行懒人安装命令', '自动识别 X11 / Wayland 与 FUSE2 环境'],
  ['想一步开 SPlayer 超级模式', '一行 --bundle 命令 或 .tar.gz 整合包', '内含 SPlayer-Next + AI 插件 + 双应用图标'],
]

function CmdBox({ label, cmd, note }: { label: string; cmd: string; note?: string }) {
  return (
    <div className="cmd-box">
      <div className="cmd-box-head">
        <span>{label}</span>
        {note && <small>{note}</small>}
      </div>
      <div className="cmd-box-row">
        <code>{cmd}</code>
        <CopyButton value={cmd}>复制</CopyButton>
      </div>
    </div>
  )
}

export function Notice() {
  const debInstallCmd = `sudo apt install ./WuxianLyric_v${linuxVersion}_amd64.deb`
  const fedoraInstallCmd = `sudo dnf install ./WuxianLyric-${linuxVersion}-1.x86_64.rpm`
  const suseInstallCmd = `sudo zypper install ./WuxianLyric-${linuxVersion}-1.x86_64.rpm`
  const appImageFuseCmd = `APPIMAGE_EXTRACT_AND_RUN=1 ./WuxianLyric-v${linuxVersion}-x86_64.AppImage`
  return (
    <>
      <PageTitle title="公告与权限" tag="Notice">查看最新版本更新公告、Linux 零基础安装指南、Android 权限用途和社区消息。</PageTitle>
      <section className="glass card linux release-notice" id="latest-release">
        <h2><Megaphone />v{linuxVersion} 重大版本更新 · 全平台网页听歌伴侣上线 &amp; 三大国内词源全面复活</h2>
        <span className="release-tag">发布日期 2026-12-30 · Linux v{linuxVersion} 正式版与 Windows v{pcBetaVersion} 可选实验版同步上线（Windows v{pcVersion} 正式版继续保留 · 本次大更新已开启客户端更新公告）</span>
        <div className="advisory">
          <CircleAlert />
          <p><strong>实验性质架构说明</strong>　v3.x 是全新的 Qt6 跨平台架构：Windows 原 v{pcVersion} 正式版继续保留且绝不被覆盖，v{pcBetaVersion} 作为可选实验版持续迭代，Linux 版则作为正式通道全量跟进；已安装社区插件的 PC 与 Android 用户支持无感静默热更，未安装继续保持 100% 零后台社区联网。</p>
        </div>
        <ul className="feature-list">
          <li><Sparkles /><span>🌐 全新「网页听歌伴侣」（Chrome / Edge / Firefox 浏览器扩展 + 油猴脚本双形态）：独立本地桥接 <code>127.0.0.1:14569</code>，网易云、QQ 音乐、酷狗、酷我、汽水音乐、咪咕、千千、Spotify Web、YouTube Music、Apple Music、SoundCloud、Bandcamp 等主流网页音乐自动毫秒级同步，支持内网 NAS / 自建音乐站一键接管，B 站 / YouTube / 抖音视频默认待机防误触并支持按需开启与手书/二创指定歌名。</span></li>
          <li><BookOpen /><span>📖 首页显眼伴侣入口 + 离线三步图文教程：打开软件首页「连接与词源」即可查看网页实时状态、阅读内置三步图文教程并一键导出浏览器扩展或油猴脚本。</span></li>
          <li><Terminal /><span>🎶 彻底修复三大国内词源失效导致外语歌丢失中文翻译的重大问题：国内词源优先直连绕过海外代理 405 风控（海外自动兜底代理），QQ 音乐升级 <code>musicu.fcg</code>，酷狗升级 <code>song_search_v2</code>，网易云与 QQ 网页版支持按曲目 ID 免搜索秒取逐字双语歌词。</span></li>
          <li><ShieldCheck /><span>🔐 统一清洗 Windows / Linux 浏览器会话标题与域名假歌手（修复 B 站「发现《歌名》」误拆歌手问题）；完整保留双通道无感静默更新、AI 乐评悬浮胶囊、巴士乐友广场 v1.5.0 与 209 KB 纯 C 32 位复古版。</span></li>
        </ul>
        <div className="actions">
          <a href="#/#linux" className="btn solid">前往 Linux 下载<ArrowRight /></a>
          <a href="#/notice#linux-legacy-hw" className="btn secondary"><BookOpen />Linux 老硬件排障</a>
          <a href="#/beta" className="btn secondary"><FlaskConical />v{pcBetaVersion} 实验版 &amp; 32 位强兼版</a>
          <a href="#/community" className="btn secondary"><Sparkles />去乐友广场看看</a>
          <Feedback className="btn secondary">提交反馈</Feedback>
        </div>
      </section>

      <section className="glass card linux linux-guide" id="linux-guide">
        <h2><BookOpen />Linux 零基础安装与上手说明</h2>
        <span className="release-tag">v{linuxVersion} · 没用过 Linux 终端也能 1 分钟装好 · 自动适配 X11 / 原生 Wayland / FUSE2</span>

        <div className="guide-section">
          <h3>5 秒选对安装方式</h3>
          <div className="guide-table-wrap">
            <table className="guide-table">
              <thead>
                <tr><th>你的系统 / 需求</th><th>推荐安装方式</th><th>特点说明</th></tr>
              </thead>
              <tbody>
                {linuxChoiceRows.map(([sys, method, note]) => (
                  <tr key={sys}><th scope="row">{sys}</th><td>{method}</td><td>{note}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div className="guide-grid">
          <div className="guide-step">
            <h3><span>1</span>一行懒人命令（推荐 · 全发行版）</h3>
            <p>按 <code>Ctrl + Alt + T</code> 打开终端，复制下面任意一行命令，在终端右键「粘贴」（或按 <code>Ctrl + Shift + V</code>）回车即可自动校验 SHA-256 并创建图标。</p>
            <CmdBox label="含 SPlayer AI 全家桶（推荐）" cmd={linuxInstallBundleCmd} note="一步开超级模式" />
            <CmdBox label="仅安装无限歌词单提词器" cmd={linuxInstallCmd} note="自动选包 + 兜底 FUSE2" />
            <CmdBox label="系统未装 curl？用 wget 替代" cmd={linuxInstallWgetCmd} />
            <CmdBox label="一键卸载（默认保留配置）" cmd={linuxUninstallCmd} note="连配置一起删可加 --purge" />
          </div>

          <div className="guide-step">
            <h3><span>2</span>双击 .deb / .rpm 安装（零终端）</h3>
            <p>在下载中心下载对应安装包后，在文件管理器中直接双击用软件中心点「安装」即可，装完直接在应用菜单启动，<strong>不依赖 libfuse2</strong>。</p>
            <CmdBox label="Ubuntu / Debian / Mint 终端备用" cmd={debInstallCmd} note="卸载：sudo apt remove wuxian-lyric" />
            <CmdBox label="Fedora 终端备用" cmd={fedoraInstallCmd} note="卸载：sudo dnf remove wuxian-lyric" />
            <CmdBox label="openSUSE 终端备用" cmd={suseInstallCmd} note="卸载：sudo zypper remove wuxian-lyric" />
            <p className="guide-subnote">提示：若系统双击无反应，打开安装包所在文件夹右键「在此处打开终端」，粘贴上面对应发行版的一行备用命令回车即可。</p>
          </div>

          <div className="guide-step">
            <h3><span>3</span>离线 SPlayer-Next AI 整合包（.tar.gz）</h3>
            <p>内含 SPlayer-Next Linux + 通用/Wayland 双版无限歌词 AppImage 与两款 AI/桥接插件，离线即可完整部署。</p>
            <ol className="guide-ol">
              <li>在下载中心展开「SPlayer AI 离线整合包」，下载 <code>WuxianLyric_Linux_SPlayer_AI_v{linuxVersion}.tar.gz</code> 并右键解压。</li>
              <li>进入解压后的文件夹，在终端运行 <code>./1-一键初始化并启动.sh</code>，脚本会自动写入插件、配置双应用菜单图标并启动。</li>
              <li>后续遇到连接异常可运行 <code>./2-修复连接与插件.sh</code>；如需移除菜单图标可运行 <code>./3-移除应用菜单图标.sh</code>。</li>
            </ol>
            <p className="guide-subnote">安全提示：整合包默认保留 SPlayer-Next 的 Electron 沙箱安全保护；若在 Ubuntu 24.04 AppArmor 限制下遇到 SPlayer 无法启动，可按需使用 <code>WUXIAN_SPLAYER_NO_SANDBOX=1 splayer-next-wuxian</code>。</p>
          </div>

          <div className="guide-step">
            <h3><span>4</span>单提词器 .AppImage（免安装单文件）</h3>
            <p>适合习惯随下随用的进阶用户：通用版兼容全发行版与 X11 / GNOME，Wayland 增强版适配 KDE 6 / Hyprland / Sway / Niri。</p>
            <ol className="guide-ol">
              <li>下载后右键 <code>.AppImage</code> →「属性」→「权限」→ 勾选「允许作为程序执行」（或终端运行 <code>chmod +x WuxianLyric-*.AppImage</code>）。</li>
              <li>双击即可启动；也可在软件「设置」页一键添加应用菜单与桌面图标。</li>
            </ol>
            <CmdBox label="Ubuntu 22.04/24.04 缺 libfuse2 兜底启动" cmd={appImageFuseCmd} note="方式 1 与方式 2 已自动兜底" />
          </div>
        </div>

        <div className="guide-tips">
          <div>
            <strong>KDE Plasma 6 / Hyprland / Sway / Niri</strong>
            <p>原生 Wayland <code>zwlr_layer_shell_v1</code> 透明点击穿透开箱即用，一键命令与 RPM 包自动启用，不抢前台窗口焦点。</p>
          </div>
          <div>
            <strong>GNOME Wayland（Ubuntu 默认桌面）</strong>
            <p>GNOME 暂不支持 wlr-layer-shell，软件会自动以兼容模式平稳运行；推荐使用传统桌面歌词 / 顶部灵动岛，或切回 Xorg 会话。</p>
          </div>
          <div>
            <strong>X11 与 i3wm / bspwm 平铺 WM</strong>
            <p>悬浮窗透明依赖 X11 合成器；如看到纯黑底框请运行 <code>picom -b</code>（老核显推荐 <code>picom --backend xrender -b</code>），软件「设置」页内置一键复制 i3 / picom 规则。</p>
          </div>
        </div>

        <div className="guide-section" id="linux-legacy-hw">
          <h3>🕹️ 老硬件 / 复古本专属排障与极速模式（Intel GMA X3100 · ATI RV515 · 弱 CPU）</h3>
          <p>针对 2006–2012 年老笔记本、弱 CPU 或极简小屏主机，软件内置 <strong>「复古极速模式」</strong>（零显存纯 2D 直绘 + 每句 1 帧瞬切 0 FPS 休眠 + 4 MB 低内存上限 + 480×320 小屏适配，关闭即无损恢复高画质与 GPU），遇到老显卡或黑底问题可直接复制下方命令：</p>
          <div className="guide-grid">
            <div className="guide-step">
              <CmdBox label="老电脑 / 弱 CPU 一键复古极速启动" cmd={`./WuxianLyric-v${linuxVersion}-x86_64.AppImage --retro`} note="也可在设置页勾选「复古极速模式」" />
              <CmdBox label="老核显省显存 X11 透明合成器（替代默认 GLX）" cmd="picom --backend xrender -b" note="避免 i3wm 黑底并大幅减轻老显卡负担" />
            </div>
            <div className="guide-step">
              <CmdBox label="老显卡 GLX 异常 / 强制纯 CPU 稳跑" cmd={`QT_XCB_GL_INTEGRATION=none ./WuxianLyric-v${linuxVersion}-x86_64.AppImage --retro`} note="跳过 GLX 零闪退" />
              <CmdBox label="老显卡改试 EGL 硬件加速 / 自检 OpenGL 2.0" cmd={`QT_XCB_GL_INTEGRATION=xcb_egl ./WuxianLyric-v${linuxVersion}-x86_64.AppImage`} note="自检：加 --probe-gpu" />
            </div>
          </div>
        </div>

        <div className="actions">
          <a href="#/#linux" className="btn solid">回到 Linux 下载卡<ArrowRight /></a>
          <External href={repo + '/blob/main/docs/LINUX_INSTALL_GUIDE.md'} className="btn secondary">
            查看完整 GitHub 安装指南<ArrowUpRight />
          </External>
          <Feedback className="btn secondary">遇到问题？提交反馈</Feedback>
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
  `Windows 电脑版（v${pcBetaVersion} 实验版）`,
  'Linux 电脑版（.deb / .rpm 安装包）',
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
                    ? 'Linux 电脑版（.deb / .rpm 安装包）'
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

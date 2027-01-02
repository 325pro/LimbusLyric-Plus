export const repo = 'https://github.com/325pro/WuxianLyric'
export const allIssues = repo + '/issues'
export const issues = allIssues + '/new/choose'
export const feedbackRoute = '#/feedback'
export const official = 'https://aiwuxian.cc/app/'
export const edgeAddonUrl = 'https://microsoftedge.microsoft.com/addons/detail/ohmjjfhccodhijipojpehdgdeieaelkk'
export const groupNumber = '1092800713'
export const pcVersion = '3.1.3'
export const pcLegacyArchiveVersion = '2.1.1'
export const pcBetaVersion = '3.1.4-beta1'
export const communityPluginPcVersion = '1.5.3'
export const linuxVersion = '3.1.3'
export const linuxInstallBundleCmd = `f=$(mktemp) && code=$(curl -q -fsS --proto '=https' -w '%{http_code}' -o "$f" https://aiwuxian.cc/app/install_lazy.sh) && [ "$code" = 200 ] && bash "$f" --bundle; rm -f "$f"`
export const linuxInstallCmd = `f=$(mktemp) && code=$(curl -q -fsS --proto '=https' -w '%{http_code}' -o "$f" https://aiwuxian.cc/app/install_lazy.sh) && [ "$code" = 200 ] && bash "$f"; rm -f "$f"`
export const linuxInstallWgetCmd = `f=$(mktemp) && wget --no-config --max-redirect=0 --https-only -qO "$f" https://aiwuxian.cc/app/install_lazy.sh && bash "$f" --bundle; rm -f "$f"`
export const linuxUninstallCmd = `f=$(mktemp) && code=$(curl -q -fsS --proto '=https' -w '%{http_code}' -o "$f" https://aiwuxian.cc/app/install_lazy.sh) && [ "$code" = 200 ] && bash "$f" --uninstall; rm -f "$f"`
export type Platform = 'pc' | 'linux' | 'android'

export interface Release {
  version: string
  title: string
  date: string
  notes: string[]
}

export interface PackageLink {
  url: string
  size: string
}

export interface AndroidInfo {
  version: string
  release: PackageLink
  legacy: PackageLink
  changelog: Release[]
}

export interface Stats {
  total: number
  android: number
  pc: number
  linux: number | null
}

export const pcPackages = {
  bundle: { url: '/app/WuxianLyric_PC_SPlayer_AI_v3.1.3.zip', size: '197.1 MB' },
  setup: { url: '/app/WuxianLyric_PC_v3.1.3_Setup.exe', size: '32.9 MB' },
}

export const pcLegacyPackages = {
  bundle: { url: '/app/WuxianLyric_PC_SPlayer_AI_v2.1.1.zip', size: '204.2 MB' },
  setup: { url: '/app/WuxianLyric_PC_v2.1.1_Setup.exe', size: '39.0 MB' },
}

export const linuxPackages = {
  deb: { url: '/app/WuxianLyric_v3.1.3_amd64.deb', size: '38.6 MB' },
  rpm: { url: '/app/WuxianLyric-3.1.3-1.x86_64.rpm', size: '155.8 MB' },
  bundle: { url: '/app/WuxianLyric_Linux_SPlayer_AI_v3.1.3.tar.gz', size: '331.3 MB' },
  universal: { url: '/app/WuxianLyric-v3.1.3-x86_64.AppImage', size: '45.9 MB' },
  wayland: { url: '/app/WuxianLyric-v3.1.3-wayland-x86_64.AppImage', size: '182.2 MB' },
}

export const pcUpgradeHighlights = [
  '🌐 网页听歌伴侣支持 Chrome、Edge、Firefox 扩展和油猴脚本。首页有三步图文教程，音乐网站自动同步，视频按需开启。',
  '🎶 修复网易云、QQ 音乐和酷狗词源。国内优先直连，连接失败时回退代理。网易云和 QQ 音乐网页可按曲目 ID 直接获取歌词与已有的中文翻译。',
  '⚡ 通用 OpenGL 2.0 硬件加速会在后台实测显卡性能并自动优化。老电脑和小屏设备可用家电级「复古极速模式」降低负担。',
  '🎨 经典巴士支持 3D 纵深环绕和 16 层景深。艺术提词可设置每句最长显示时间，长间奏时上一句也能及时退场。',
  '✦ AI 乐评换上全圆角悬浮胶囊和原生双页签工作台。巴士乐友广场 v1.5.0 支持回看周月榜、用原生播放器整单连播。',
  '🔄 开启自动更新后，主程序在后台下载校验，退出时静默升级。已安装的社区插件可在空闲时自动更新。全局单实例可避免重复启动。',
]

const pcHotfix313: Release = {
  version: pcVersion,
  date: '2027-01-01',
  title: '静默稳定性更新 · 修复部分歌曲歌词异常变小 · 乐友广场 v1.5.2 · 软件内手动测试版通道',
  notes: [
    '本次为静默小版本更新（软件内不再自动弹出更新公告弹窗，公告留存于官网与 GitHub Releases），开启自动静默更新的用户将在退出时自动原位升级。',
    '彻底修复部分歌曲歌词突然异常变小或看不见的三类根因：随机艺术字体池与自选字体选择器跳过 Fixedsys / System / Terminal / Small Fonts 等不可缩放点阵字体（旧配置命中自动回退默认字体）；统一清洗歌词中的制表符、换行与软连字符（1:1 保持逐字时间轴对齐）并过滤 Qt 6.12 异常紧边界尺寸；较矮显示区域自适应收敛随机倾角（严格保留手动锁定角度）并按可用空间调整经典巴士 3D 透视强度。',
    '合入外部贡献者 PR #6（感谢 @MRWind999）并同步热更巴士乐友广场 PC 插件至 v1.5.2（已装用户自动无感更新）：按 SPlayer-Next 连接状态与本地 MCP 可达性智能分流，未连接时单曲一键收听与歌单连播均零等待自动回退已装播放器或浏览器，同时增强 MCP 双鉴权头、SSE 帧解析与配置发现。',
    '在「设置 → 版本更新与更新公告」新增独立「🧪 测试版本通道」：正式版用户可直接看到最新测试版本并一键手动确认、SHA-256 校验原位升级（绝不后台自动下载或退出静默安装），大幅降低尝鲜测试门槛；后续发布更高正式版时可平滑升级回正式版。',
  ],
}

const pcHotfix312: Release = {
  version: '3.1.2',
  date: '2026-12-30',
  title: '诚挚致歉与紧急热修 · 修复广场一键收听跳转网易云 & Wayland 悬浮窗拉伸',
  notes: [
    '非常抱歉！这两天大版本升级后接连出现配置漏迁、播放器识别异常、乐友广场一键收听误拉起网易云，以及 Linux Wayland 悬浮窗被拉伸的问题，还害大家连续更新了几次，真的非常对不起大家。接下来我们会放慢发版节奏、先把每个平台的稳定性打磨扎实。',
    '修复乐友广场在 SPlayer-Next 超级模式下点「一键收听」误拉起网易云音乐：恢复第一优先级的 14568 插件直连 play_song 播歌通道（无需开启 MCP 即可秒播），补齐便携整合包与运行中 SPlayer-Next 进程目录的 MCP 自动发现；社区插件同步热更至 v1.5.1 修复歌单整单连播漏传 platform 参数问题。',
    '修复 Linux Wayland 平铺 WM（Hyprland / Niri / Sway 等）下 AI 乐评胶囊变巨型红圆、顶部灵动岛和桌面条变半屏黑方块的问题：AI 胶囊完整接入 Wayland layer-shell 与 X11 防平铺标记，三类悬浮窗统一锁定固定尺寸与紧凑绘制边界，并修复句柄提前创建导致绑定失效。',
    '完整保留 v3.1.1 老版配置逐文件自动补迁（原文件从未删除）、Windows 网易云/QQ音乐/酷狗/Spotify 系统媒体会话修复、网易云零时间轴暂停防归零与 Edge 官方商店直装入口。',
  ],
}

const pcHotfix311: Release = {
  version: '3.1.1',
  date: '2026-12-30',
  title: '紧急热修 · 向老用户致歉，自动找回配置并恢复播放器检测',
  notes: [
    '我们为 v3.1.0 的配置漏迁和 Windows 播放器识别故障郑重道歉。旧版原文件未被删除，从 v2.1.1 或 v3.1.0 升级后，首次启动会逐文件补迁可读取的配置。',
    '补回壁纸与主题四色、艺术提词配色和显示区域、桌面条与灵动岛坐标、单曲与全局偏移、通用开关、SPlayer 桥接和词源顺序。单个文件损坏不再中断其他文件的迁移。',
    '补齐 winrt.windows.media，恢复网易云、QQ 音乐、酷狗、Spotify 等 Windows 系统媒体会话的检测。网易云时间轴持续为零时，暂停和恢复不再重置进度。',
    '原位安装时修正旧 SPlayer 整合包启动脚本。Microsoft Store 的 MSIX 版通过商店更新，网页听歌伴侣可从 Edge 官方扩展商店直接安装。',
  ],
}

export const pcBetaRelease: Release = {
  version: pcBetaVersion,
  date: '2027-01-02',
  title: '测试版本 · 乐友广场单曲/歌单优先超级模式直连播放（免开 MCP）& 杜绝误拉网易云',
  notes: [
    '超级模式直连免开 MCP 即可一键播单曲与连播整张歌单：升级 SPlayer 提词直连插件至 v1.2.2、AI 音乐助手至 v1.5.3，并新增独立播控队列（与 AI 乐评/翻译互不阻塞）；在设置页点击「同步安装到 SPlayer 插件目录」并在 SPlayer 重载/重启后即可免开 MCP 直接起播与入队连播，MCP 降为备选。',
    '同步热更巴士乐友广场 PC 插件至 v1.5.3（已装用户自动无感更新）：只要当前正在使用或已连接 SPlayer-Next，无论直连还是 MCP 暂未能起播，都仅回退到浏览器并给出清晰指引，彻底消除误通过 orpheus:// / qqmusic:// 拉起本机网易云或 QQ 音乐客户端的问题。',
    '全面提升匹配与容错能力：支持帖子自带的网易云/QQ 音乐曲目 ID 优先精确匹配、带括号译名/备注标题去括号补搜与多歌手斜杠容错；修正 SPlayer MCP add_to_queue 数组传参格式，增加单平台超时自动切源容错及会话释放，并补齐脱敏播控诊断日志。',
    '说明：本版本为测试预览版，不会打扰 v3.1.3 正式版用户的自动更新通道；v3.1.3 正式版用户可直接在「设置 → 版本更新与更新公告 → 🧪 测试版本通道」手动一键校验升级体验。',
  ],
}

export const linuxLog: Release[] = [
  {
    version: linuxVersion, date: '2027-01-01', title: '静默稳定性更新 · 修复歌词异常变小 · 乐友广场 v1.5.2 · 软件内手动测试版通道',
    notes: [
      '本次为静默更新（软件内不自动弹出更新公告），全部 5 种 Linux 安装包（通用 AppImage / 原生 Wayland AppImage / .deb / .rpm / SPlayer AI 整合包）与一行懒人脚本同步升级至 v3.1.3。',
      '彻底修复部分歌曲歌词异常变小或看不见的问题：过滤不可缩放点阵字体、清洗制表符/换行/软连字符并校验异常紧边界尺寸；较矮显示区域自适应收敛随机倾角（保留手动锁定角度）与经典巴士 3D 透视强度。',
      '合入外部贡献者 PR #6（感谢 @MRWind999）并同步热更社区插件 v1.5.2：按 SPlayer-Next 连接态与本地 MCP 可达性分流，未连接秒回退浏览器/已装播放器；扩展 Linux 多路径（SPlayer / splayer / ~/.local/share）、嵌套 mcp 节点与 access_key 别名发现。',
      '在「设置 → 版本更新与更新公告」新增独立「🧪 测试版本通道」：正式版用户可在软件内直见测试版并手动点击一键校验升级（AppImage 原位原子替换，永不自动静默安装测试版）。',
    ],
  },
  {
    version: '3.1.2', date: '2026-12-30', title: '诚挚致歉与紧急热修 · 修复 Wayland 平铺悬浮窗拉伸 & 广场 SPlayer 直连播放',
    notes: [
      '向这两天受连续 Bug 与频繁更新困扰的每一位乐友诚挚道歉！非常感谢 Linux 用户发来实拍图和日志帮助我们第一时间定位根因。',
      '彻底修复 Hyprland / Niri / Sway 等 Wayland 平铺 WM 下 AI 乐评桌面悬浮胶囊被拉伸成巨型红圆、顶部灵动岛和桌面条被拉伸成半屏黑方块的问题：AI 胶囊接入 Wayland layer-shell 与 X11 防平铺标记，三类悬浮窗统一锁定 setFixedSize 并约束绘制边界，同时修复子控件提前建句柄导致的 layer-shell 绑定遗漏。',
      '恢复乐友广场 SPlayer-Next 14568 直连播歌通道（无需开启 MCP 即可一键收听），配合社区插件 v1.5.1 热更修复歌单连播；全部 5 种 Linux 安装包与一行懒人脚本同步升级至 v3.1.2。',
    ],
  },
  {
    version: '3.1.1', date: '2026-12-30', title: '桌面端紧急热修 · 升级致歉与配置补迁',
    notes: [
      '我们为 v3.1.0 升级时的配置遗漏向老用户致歉。共享内核会逐个读取配置目录中的旧版文件，补迁可用的壁纸、配色、布局和歌词偏移，保留原文件。',
      '修复播放器持续上报零位置、零时长时暂停再恢复导致进度归零的问题。网页听歌伴侣教程新增 Edge 官方商店直装入口。',
      '同步更新 DEB、RPM、两种 AppImage 和 SPlayer AI 整合包的下载入口，以及 Arch 打包与一键安装脚本。',
    ],
  },
  {
    version: '3.1.0',
    date: '2026-12-30',
    title: '重大版本更新 · 全平台网页听歌伴侣双形态上线 + 三大国内词源复活 + 首页三步图文教程',
    notes: [
      '全新「🌐 网页听歌伴侣」（Chrome / Edge / Firefox 浏览器扩展 + 油猴脚本双形态）：独立本地桥接 `127.0.0.1:14569`，主流网页音乐站开箱自动毫秒同步，内网 NAS / 自建音乐站支持扩展弹窗一键接管，B 站 / YouTube / 抖音视频按需点亮防误触并支持手书/二创手动指定原曲歌名。',
      '软件首页「连接与词源」新增显眼网页伴侣入口与离线三步图文教程弹窗，支持直接导出扩展目录（自动生成 Chromium 与 Firefox 两份清单）或油猴脚本。',
      '彻底修复三大国内词源失效导致外语歌回落纯英文无中文翻译的问题：国内词源优先直连（网络异常自动兜底代理），QQ 音乐升级 `u.y.qq.com musicu.fcg`，酷狗升级 `songsearch.kugou.com`，网易云/QQ 网页版支持直传曲目 ID 免搜索秒取逐字双语歌词。',
      'Windows 与 Linux 系统浏览器会话统一清洗网页后缀与无效歌手，修复 B 站「发现《歌名》」误拆歌手问题；全部 5 种 Linux 安装包与一行懒人脚本同步升级至 v3.1.0。',
    ],
  },
  {
    version: '3.0.9',
    date: '2026-12-29',
    title: '无感静默更新与插件热更 + AI 胶囊全圆角重绘 + 巴士乐友广场 v1.5.0 原生整单连播',
    notes: [
      '新增主页非阻塞更新横幅与「后台自动下载并在退出时静默更新（含已安装社区插件）」策略（未安装社区插件继续保持 100% 零后台社区联网）；常规修 Bug 与小更新默认不再弹出更新公告，随时可在设置页手动回看。',
      'AI 乐评桌面悬浮胶囊（`✦ AI 乐评`）重绘为抗锯齿全圆角玻璃胶囊与柔和双层阴影，并为右键菜单配置独立不透明深色主题样式，跨桌面与 Windows 11 均告别方角与黑色块。',
      '巴士乐友广场重做升级至 **v1.5.0**（已装用户支持自动静默热更）：彻底移除 30 秒试听条，上线周/月热榜自动归档与往期切换；修复 SPlayer-Next MCP 双鉴权整单入队，新增 QQ 音乐多首协议一步开播与网易云自动归档云歌单直达。',
      '同步修复 Windows v3.x 检查更新通道并保留稳定版 v2.1.1 独立通道；全部 5 种 Linux 安装包（通用 AppImage / Fedora 41 原生 Wayland AppImage / `.deb` / `.rpm` / SPlayer AI `.tar.gz` 整合包）与一行懒人脚本同步升级至 v3.0.9。',
    ],
  },
  {
    version: '3.0.8',
    date: '2026-12-29',
    title: 'AI 乐评桌面入口与工作台回归 + 艺术提词「最长显示」+ 显卡横幅修复 + 巴士乐友广场 v1.4.0',
    notes: [
      '完整回归 **AI 音乐助手桌面悬浮入口（`✦ AI 乐评` 悬浮胶囊）** 与跨平台 PySide6 原生双页签 **「AI 乐评与双语工作台」**（顶栏 / 超级模式页 / 托盘直达），同步补全 `14568` 桥接端口全部 8 个 AI 协议接口（中继、指令队列、乐评库与逐字 TTML 双语回传），与 SPlayer-Next `limbus-ai-assistant.js v1.5.1` 完整互通。',
      '艺术提词新增「⏳ 最长显示」（可调 `0–120` 秒，默认 `15` 秒，`0` = 不限制）：按实际播放时长计时（暂停自动冻结），超时按当前退场动效柔缓淡出并锁定当前句，彻底消除长间奏或纯音乐段落屏幕上一直挂着旧词的问题，兼容复古与省电模式。',
      '通用修复所有正常独显/核显在切换标签页或使用 `Ctrl+F` 筛选时误翻出隐藏显卡警告横幅与误提示「显卡加速不可用」的缺陷；同步引入 Windows 严格置顶 Z 序守卫。',
      '巴士乐友广场同步升级至 **v1.4.0**（官网 + PC / Android 插件免重装软件一键更新）：新增「💬 帖子频道」（支持标题、正文、标签与可选配图）、周/月热榜自动打包歌单与全端一键连播（PC 端优先 SPlayer-Next 整单入队连播，并内置 Linux `ffplay`/`mpv`/`gst-play-1.0` 与 Windows MCI 零依赖连播底栏），同时修复周/月荣耀榜封面缺失；全部 5 种 Linux 安装包与一键脚本同步升级至 v3.0.8。',
    ],
  },
  {
    version: '3.0.7',
    date: '2026-12-29',
    title: '后台真显卡测速自优化（可强行开 GPU）+ 修复 X11 灵动岛展开瞬缩 & 高分屏扫光截断 + 32 位强兼艺术提词',
    notes: [
      '新增「🧠 后台真显卡离屏性能实测 + 智能自优化」：独立子进程 `--probe-gpu` 实测 `960×540` FBO 多帧耗时（带 1 秒防卡死看门狗，后台异步不阻塞启动）；对 ThinkPad T60（ATI RV515）等老旧显卡自动切换脏矩形 CPU + 30 FPS 节流 + 1× 缓存并弹出托盘/首页横幅提示，仍支持一键「⚡ 仍强行启用 GPU」或「🕹️ 开启复古极速模式」。',
      '彻底修复 Linux X11 下悬停展开顶部灵动岛后鼠标下移点击播控按钮即瞬间收起的问题：关闭点击穿透后同步调用 X11 `XShapeCombineMask` 重置完整窗口 `ShapeInput` 区域并加固悬停防抖，Fedora X11 实机实测全高 `540×136` 稳定可点。',
      '彻底修复高分屏（125%/150%+ 缩放）OpenGL2 模式下灵动岛逐字扫光提前在 66% 处截断跳句的缺陷，并将 3D 艺术提词平面阴影与厚边精灵缓存统一降为 1× DPR（显存/内存立省 75%）；反馈日志自动附带显卡型号、OpenGL 版本、实测帧耗时与自动优化状态。',
      '同版本 32 位纯 C「强兼复古版」（`WuxianLyric_Legacy_Win32_x86.exe`，209 KB）同步升级新增全屏倾斜「🎨 艺术提词模式（`--art` / 托盘切换）」；全部 5 种 Linux 安装包与一键脚本同步升级至 v3.0.7。',
    ],
  },
  {
    version: '3.0.6',
    date: '2026-12-28',
    title: '家电级「复古极速模式」与显眼老硬件排障指引（专治 Intel GMA X3100 / ATI RV515 / 弱 CPU）',
    notes: [
      '新增家电级「🕹️ 复古极速模式（Retro Mode）」（设置页一键开关或命令行加 `--retro`，关闭即无损恢复原画质与 GPU）：强制零显存纯 2D 软绘、每句仅 1 帧瞬切（静止 0 FPS 休眠）、清空字形纹理缓存并将 QPixmapCache 限制在 4 MB、跳过封面取色与音频高潮轮询，支持 480×320 极小屏自动缩字，老机单帧渲染最高提速 18.9×。',
      '全面强化 Linux 老硬件排障可见度：在软件设置页、首次欢迎引导、整合包说明与官网公告页均醒目展示老显卡/平铺 WM 一键复制命令（`--retro`、`picom --backend xrender -b`、`QT_XCB_GL_INTEGRATION=none`、`--probe-gpu`）与一键开启复古模式入口。',
      '同版本配套推出 200 KB 纯 C99 原生 32 位 Windows「强兼复古版」（`WuxianLyric_Legacy_Win32_x86.exe`，支持 32 位 Win7 / XP SP3 / Wine / 512 MB 老机），可于官网「强兼与归档」页或 GitHub Release 下载。',
      '完整保留 v3.0.5 全部稳定性修复（子进程隔离 GPU 探测防 GLX 闪退、剔除冲突宿主 Mesa/C++ 运行库、原生 Wayland 自包含 Qt6 与 5 种分发格式），全部 5 种 Linux 安装包与一键脚本同步升级至 v3.0.6。',
    ],
  },
  {
    version: '3.0.5',
    date: '2026-12-28',
    title: 'Linux 老显卡 / Arch 启动 GLX 防闪退热修（子进程隔离探测 + 清理冲突宿主库）',
    notes: [
      '彻底根治 Linux 老旧显卡（如 ThinkPad T60 / ATI RV515 r300）与 Arch 等滚动更新发行版上 v3.0.4 启动即报 `Could not initialize GLX -> Aborted (core dumped)` 的问题：移除启动期 `AA_ShareOpenGLContexts`，改为独立短命子进程（`--probe-gpu`）探测 OpenGL 与透明 FBO 能力，即使底层 GLX/驱动直接 `SIGABRT` 或段错误也绝不拖垮主程序，自动无感回退 CPU 渲染。',
      'X11 无合成器环境（如未开 `picom` 的 i3wm）提前短路跳过 GL 探测，进一步提速启动并避免无谓 GLX 初始化。',
      '统一清理通用版与 Wayland 版 AppImage（及复用的 `.deb` / `.rpm`）中会劫持宿主 Mesa/LLVM 驱动的旧版 `libstdc++` / `libgcc_s` / `libX11` / `libxcb-glx` / `libexpat` / `libzstd` / `libglib-2.0` 运行库，在最新 Arch（GCC 16 + Mesa 26）容器实测零缺库、零冲突。',
      '完整保留 v3.0.4 全部升级（通用 GPU 加速、经典巴士 3D 纵深环绕、16 层精细景深、三形态暂停缓隐、Wayland 自包含 Qt6 与单实例防多开），全部 5 种 Linux 分发格式同步更新至 v3.0.5。',
    ],
  },
  {
    version: '3.0.4',
    date: '2026-12-27',
    title: 'Wayland 自包含 Qt6 修复、通用 GPU 加速、经典巴士 3D 环绕与全局防多开',
    notes: [
      '彻底修复 Arch / CachyOS / Niri 等滚动更新发行版上 Wayland Layer-Shell 的 Qt_6.8_PRIVATE_API 加载失败（GitHub Issue #1）：Wayland 增强版 AppImage 与 RPM 现内置自包含 Qt6 运行时与 ABI 强校验；同时补齐 XWayland 兼容降级、源码构建 PKGBUILD.source 与本机重编脚本 rebuild_layershell_local.sh。',
      '新增全局单实例防多开与 IPC 唤醒：重复点击图标或命令行启动直接聚焦已有窗口，彻底消除多开导致的 SPlayer 推流端口 127.0.0.1:14568 冲突告警。',
      '新增通用 GPU 硬件加速（广泛兼容 OpenGL 2.0 / ES 2.0 核显与独显，附自动 / 60 / 30 FPS 帧率上限与无感 CPU 回退），显著改善低配 CPU 设备的动画流畅度。',
      '全新「经典巴士 · 3D 纵深强化」排版风格（替换旧版整体倾斜卡片）+「围绕中心区域 3D 环绕」（自由框选中心、可选避让、实时亮框预览）+ 16 层精细景深曲线；三形态同步升级暂停缓隐消退与恢复柔和浮现。',
      '全部 5 种 Linux 分发格式（原生 .deb / .rpm、离线 SPlayer AI .tar.gz 整合包、通用与自包含原生 Wayland 双版 AppImage）及一行懒人安装脚本同步升级至 v3.0.4。',
    ],
  },
  {
    version: '3.0.3',
    date: '2026-12-27',
    title: '顺滑热修 · 彻底根治切歌时歌词重复渲染（5 处同步与渲染链闭环）',
    notes: [
      '彻底根治切歌时歌词重复渲染问题：在首帧渲染前同步清理旧曲缓存帧并限制 apply_settings() 仅在隐藏恢复显示时回放缓存，同时用冻结样式快照锁死退场旧词的字体与配色，彻底消除开启「每首随机艺术字体 / 随机配色」时切歌旧词闪回、变色或跳位。',
      '加固 SPlayer-Next 切歌同步与并发防护：拆离曲目身份签名与歌词元数据计数、引入全量语义比较（含逐字时间轴 / 罗马音 / 和声）与独立刷新代际锁，且 lyric_empty 仅在上升沿生效，避免切歌元数据分步补齐触发二次重载。',
      '完善切歌短窗与超时原子冻结：单锁原子读取状态快照并在切歌短窗及超时宽限期内持续冻结时钟、屏蔽系统 MPRIS2 / GSMTC 镜像回落，同时区分「歌词加载中」与「确认无歌词」，不再误闪假纯音乐标题卡片。',
      '全部 5 种 Linux 分发格式（原生 .deb / .rpm、离线 SPlayer AI .tar.gz 整合包、通用与原生 Wayland 双版 AppImage）及一行懒人安装脚本同步升级至 v3.0.3，完整保留 v3.0.2 全量 MPRIS2 连接修复。',
    ],
  },
  {
    version: '3.0.2',
    date: '2026-12-27',
    title: 'Linux 紧急热修 · 彻底修复全量 MPRIS2 播放器连接失败与极简桌面 D-Bus 兜底',
    notes: [
      '彻底修复 Linux 全量 MPRIS2 播放器连接失败的 P0 缺陷（覆盖 go-musicfox / Spotify / YesPlayMusic / 网易云音乐等所有 MPRIS2 播放器）：修复 jeepney 0.9.0 底层 D-Bus 握手参数错位与收到 NameAcquired 信号时缺少过滤器对象导致静默断连的问题。',
      '新增极简 i3wm / startx / tmux 会话环境下的 /run/user/<uid>/bus 受控有界兜底连接，即使 DBUS_SESSION_BUS_ADDRESS 缺失或过期也能自动重连活跃会话总线。',
      '消除 MPRIS2 轮询静默吞异常：补充无刷屏状态变更诊断日志（首次连接/重连、发现总线变化与当前活跃播放器切换记录 INFO，异常与错误回复 30 秒节流告警），方便配合「提交反馈」秒级定位问题。',
      '全部 5 种 Linux 分发格式（原生 .deb / .rpm、离线 SPlayer AI .tar.gz 整合包、通用与原生 Wayland 双版 AppImage）及一行懒人安装脚本同步升级至 v3.0.2。',
    ],
  },
  {
    version: '3.0.1',
    date: '2026-12-27',
    title: 'Linux 新手零门槛安装大升级 · 原生 DEB/RPM 双击安装包、一行全家桶与 4 项桌面热修',
    notes: [
      '新增原生双击安装包（免终端、免 FUSE2）：正式推出 Ubuntu / Debian / Mint / Deepin 专用 .deb 与 Fedora / openSUSE 专用 .rpm（内置原生 Wayland 穿透），像 Windows 一样双击即可安装并自动注册应用菜单图标，同时完整保留原有 .tar.gz 离线整合包与双版 AppImage。',
      '一行懒人安装脚本全面升级：新增 --bundle 参数一行安装完整 Linux SPlayer-Next AI 整合包（自动同步插件与双应用菜单图标），新增 --uninstall / --purge 一键卸载，并在无 libfuse2 环境（如 Ubuntu 22.04/24.04）自动启用 APPIMAGE_EXTRACT_AND_RUN=1 兜底，彻底告别双击无反应。',
      '合流桌面 4 项实机热修：启动无播放时不弹出空白黑条灵动岛；优化系统包与 AppImage 菜单快捷方式启动路径；随机与自选艺术字体池严格过滤工程符号字体；彻底修复歌曲播完后最后一句歌词重新渲染一遍的问题。',
      '官网公告页与仓库同步上线《Linux 零基础安装与上手说明》，5 秒选对安装方式，零命令行基础也能 1 分钟轻松开听。',
    ],
  },
  {
    version: '3.0.0',
    date: '2026-12-26',
    title: 'Linux 首个正式版发布 · 全新 Qt6 跨平台架构、原生 Wayland 与 SPlayer AI 整合包',
    notes: [
      '全新 PySide6 / Qt6 跨平台重写正式登陆 Linux：完整支持 X11（含 i3wm / bspwm 等平铺 WM 合成器检测与配置指引）、原生 Wayland（zwlr_layer_shell_v1 适配 KDE Plasma 6 / Hyprland / Sway / Niri）以及 GNOME Wayland 友好兼容回退。',
      '双形态分发与一行懒人安装：提供「Linux SPlayer-Next AI 整合包（.tar.gz）」（解压运行 ./1-一键初始化并启动.sh 即开超级模式）与通用 / 原生 Wayland 双版单提词器 AppImage，更附带一行 curl 懒人命令自动识别桌面选包并创建应用菜单与桌面图标。',
      '三形态同开与丝滑 120Hz 退场：3D 艺术提词、传统桌面歌词与顶部灵动岛支持任意组合同开与严格独立双语设置；暂停、停播与切歌平滑渐隐退场，快节奏歌词自适应压缩不跳句。',
      '严格 MPRIS2 播放器绑定与视频屏蔽：支持锁定 SPlayer-Next / 网易云 / QQ音乐 / 酷狗 / Spotify 或「仅音乐模式」，自动屏蔽浏览器视频与本地视频播放器（VLC / mpv / Bilibili 等）。',
      '作为全新跨平台架构的实验性迈步，非常欢迎大家使用主界面内置「💬 提交反馈」（自动附带脱敏日志）帮助打磨，也欢迎去「巴士乐友广场」推歌聊天、交流 Linux 听歌体验！',
    ],
  },
]

export const pcLog: Release[] = [
  pcHotfix313,
  pcHotfix312,
  pcHotfix311,
  {
    version: '3.1.0', date: '2026-12-30', title: 'Windows 3.x 正式转正 · 从 v2.1.1 原位升级到 Qt6 正式版',
    notes: [
      'Windows 与 Linux 共享 PySide6 / Qt6 内核。v2.1.1 原位无损迁移字体、三态布局与配色、播放器绑定、AI 配置和本地歌词库。主程序更名为 WuxianLyric.exe，快捷方式和开机自启自动迁移，手动固定的任务栏图标请重新固定。',
      ...pcUpgradeHighlights,
    ],
  },
  {
    version: '3.0.x', date: '2026-12-29', title: '跨平台架构演进回顾 · 截至 v3.0.9',
    notes: [
      '早期体验版将三态悬浮窗、系统媒体会话和 SPlayer 直连接入统一 Qt6 内核。v3.0.4 至 v3.0.7 逐步加入 OpenGL 2.0、3D 环绕、独立显卡测速和复古极速模式。',
      '至 v3.0.9，加入后台校验与退出升级、已安装插件热更、AI 乐评胶囊和乐友广场原生歌单连播。',
    ],
  },
  {
    version: pcLegacyArchiveVersion, date: '2026-12-25', title: '三态彻底隔离、渲染稳定性修复与新品牌命名包',
    notes: [
      '温馨提示：近期集中推进了品牌焕新、多形态上线与实机反馈修复，版本更新比较频繁，给大家带来较多的更新提示敬请谅解！',
      '三态彻底互不影响：艺术悬浮提词、传统桌面歌词与灵动岛不仅显示配置独立，公共主轨选源、异步译文补取与窗口刷新也完全隔离；开启桌面歌词或灵动岛双语不再影响艺术提词正文与逐字时间轴。',
      '艺术提词渲染与仅译文残留修复：修复冻结宿主 H95F5b 层绕过模式导致的双语重叠与错位并补齐同名入口幂等保护，修复倾斜折行反向与左缘跳行，切换「仅译文」时仅清理艺术窗口历史与退场行。',
      '译文精准配对防串译：后台补取译文新增正文 SHA-256 与规范化行/时间戳版本校验及真实词源记录，并在投递与缓存回放前二次核验，杜绝 Live/翻唱/手动改词串译；±120ms 时间戳兜底强制匹配规范化正文并核验曲目身份。',
      '安装包与整合包文件名统一焕新为纯英文 WuxianLyric_*，原有安装标识、配置目录与自动更新通道保持不变。',
    ],
  },
  {
    version: '2.1.0', date: '2026-12-25', title: '无限歌词 · 三态同开、托盘一键切换与灵动岛/桌面歌词全面重塑',
    notes: [
      '巴士提词器正式更名为无限歌词（WuxianLyric），H96 扩展升级至 1.20.0；原有安装标识、配置目录与自动更新通道保持不变，老用户可直接原位覆盖升级。',
      '艺术悬浮提词、传统桌面歌词与灵动岛歌词支持任意 1 / 2 / 3 种形态同时开启，互不冲突；右键系统托盘即可一键开启/关闭各形态或快速解锁，且三形态各自独立设置「双语 / 仅正文 / 仅译文」。',
      '顶部灵动岛歌词全面精修：支持自定义宽度（300–1600 px）、高度（自动或 32–160 px）、字号与 4 套丝滑转场，默认开启「鼠标移入自动隐藏避让」不挡标题栏与浏览器标签，支持逐字流光扫色与专辑封面淡入切换。',
      '传统桌面歌词视觉与体验重塑：新增毛玻璃 / 柔光 / 纯字三套底板与矢量按钮，宽度调节改为居中缩放不平移漂移，支持自定义高度与 6 种丝滑转场；超长歌词智能平衡换行告别省略号，并彻底根治切歌滞留与偶发退出问题。',
      '新增自定义暂停超时（0–300 秒，默认 45 秒，设 0 秒即可暂停即隐）：淡出后自动释放全屏置顶、恢复播放无焦点唤醒；优化 Win10 捕获排除时机，三态均支持截屏自动关词。',
    ],
  },
  {
    version: '2.0.3', date: '2026-12-24', title: '社区插件入口全面升级（首页直达 · 设置置顶 · 顶栏零裁切）',
    notes: [
      '在「播放」首页顶部新增醒目的「巴士乐友广场」精简入口卡片：未安装时提供高亮「↓ 下载社区插件」按钮，安装后直达「✦ 打开乐友广场」与「检查更新」，首次打开主界面即可一眼找到。',
      '将「设置」页「扩展插件 · 巴士乐友广场（可选）」卡片置顶至最上方，优化主题主色按钮样式；修复顶部导航栏社区按钮垂直裁切问题，未安装时直接显示「✦ 下载社区插件」，延续纯插件化零打扰设计。',
    ],
  },
  {
    version: '2.0.2', date: '2026-12-24', title: '全链路代理失效自动直连修复与乐友广场 v1.3.1',
    notes: [
      '修复提词器运行中关闭梯子/本地代理端口或系统残留失效代理（ProxyError）后，乐友广场报「连接广场失败」的问题：社区插件 v1.3.1 全部 API、头像与歌曲封面、网易云/QQ 一键收听搜歌，以及主扩展的插件下载、内置反馈上报与网易云词源探测均支持代理失效自动直连重试一次。',
      '普通读取超时不重复提交 POST（防重复发帖/评论），正常使用代理或 Fake-IP 的用户行为完全不变；已安装旧版社区插件的用户可在设置页一键更新至 v1.3.1。',
    ],
  },
  {
    version: '2.0.1', date: '2026-12-24', title: '修复代理失效导致歌曲封面空白（自动直连兜底）',
    notes: [
      '修复系统代理端口暂时关闭或连接被拒（ProxyError）时，SPlayer 直连封面与网易云/QQ 音乐兜底同时失败导致主界面黑胶盘无封面的问题：遇到代理不可达自动切换直连重试，国内音乐 CDN 秒级出图；正常使用代理或 Fake-IP 的用户行为完全不变。',
      '同步补齐 SPlayer /api/now-playing 的 coverOriginal 封面字段兜底，以及乐友广场发帖自动读封面的代理失效直连容错。',
    ],
  },
  {
    version: '2.0.0', date: '2026-12-24', title: '全新可选插件化「巴士乐友广场」（自动读封面、无缝切歌、内联评论与版本公告）',
    notes: [
      '纯插件化零打扰设计 + 顶部醒目入口：未安装时零后台社区联网，听歌与提词体验与旧版完全一致；主界面顶部导航栏新增醒目「✦ 巴士乐友广场」按钮，支持一键下载（SHA-256 校验）并热加载自动打开，随时可在设置页一键卸载。',
      '乐友广场插件 v1.3.0 全面打磨：推荐源聚焦网易云音乐、QQ音乐、酷狗音乐三大平台；发帖自动读取当前在听歌曲与专辑封面（仅无封面时才需手动上传）；支持卡片内联展开评论、可视化标签点选、自定义圆形头像与东八区周/月榜专属头衔。',
      '当前播放器无缝一键收听 & 深度主题统一：支持 SPlayer-Next 超级模式直连无缝切歌（不弹浏览器）与网易云/QQ音乐/酷狗桌面端原生直达；窗口配色、Windows 11 标题栏及外边框实时跟随主程序当前主题。',
      '新增版本更新公告系统：每升级至新版本自动弹出一次功能介绍公告（支持「以后不再接收版本更新公告」与设置页随时开关/回看）；官网同步上线「乐友广场」（#/community），三端互通。',
    ],
  },
  {
    version: '1.9.8', date: '2026-12-23', title: '内置反馈自动附带今日脱敏日志与主界面直达入口',
    notes: [
      '内置反馈默认自动附带今日排障日志：自动采集主程序与扩展当日运行日志，智能折叠高频诊断噪声并完整保留启动头、崩溃堆栈与近期现场，自动脱敏用户目录与常见凭据后压缩上传；提供「查看今日日志」全文预览、复制、重新扫描及随时取消勾选。',
      '主界面显眼直达入口：在主面板底部常驻栏与首页顶部模式卡片均新增暖色高亮「💬 提交反馈」按钮，点击一步直达反馈页并动态切换窗口标题，让遇到问题的用户一眼就能找到。',
      '官网反馈服务端同步升级：独立落盘存储压缩日志（50 MB 防爆仓配额 + 删除自动清理），后台支持在线查看与一键下载排障日志，完全向后兼容旧版客户端。',
    ],
  },
  {
    version: '1.9.7', date: '2026-12-23', title: '彻底根治双语双重绘制与反倾角重叠',
    notes: [
      '彻底根治双语模式下同时画出两遍中文翻译并交叉重叠的渲染层根因：在窗口与面板初始化时幂等重挂抑制与去重钩子（抵御主程序晚期覆盖），并对旧版翻译绘制入口增加纵深拦截，确保每帧严格只绘制一次翻译。',
      '修复双语翻译布局缓存未随倾角、主行文本、字间距或折行状态变化刷新的问题，彻底消除主行与翻译反倾角交叉错位。',
    ],
  },
  {
    version: '1.9.6', date: '2026-12-22', title: '零黑框原位更新与双语重复翻译修复',
    notes: [
      '彻底消除更新命令行黑框并强制原位替换当前文件夹：以无控制台原生 GUI 方式拉起安装器，进度窗清晰标识「巴士提词器 LimbusLyric 安装与更新」；修复注册表历史路径覆盖 /DIR= 导致新建文件夹的问题，并记忆真实运行目录（兼容整合包与自定义路径），禁止套娃追加子目录，更新弹窗直接展示原位覆盖路径。',
      '修复双语模式下偶发两遍中文翻译重叠：自动合并 SPlayer 同时间戳外文+中文拆行、抑制主唱/和声/单行重复译文、补齐混合词源双语缓存回落键、新增对齐与显示层重复中文守门，并在超长主行自动折行时动态下移副行翻译偏移。',
    ],
  },
  {
    version: '1.9.5', date: '2026-12-20', title: '体验版全量合流、静默原位更新与 QQ 全屏截图适配',
    notes: [
      '静默原位自动更新与自动重启：软件内检查更新在 SHA-256 校验通过且原目录可写时，自动在旧安装目录静默升级并重启新版（安装脚本同步升级支持记忆旧目录与等待退出）。',
      '新增「截屏自动关词」并专项加固 QQ 全屏截图适配：Win10 19041+ 自动排除截图画面中的桌面歌词，系统截图、QQ 截图、微信、Snipaste、PixPin 等截屏时自动临时隐藏歌词并在结束后恢复，不影响 OBS 独立输出。',
      '抢先体验版视觉大升级正式并入正式版：启用「八芒星 · 暗夜封面」默认配色与「自定义配色」4 色实时取色面板，统一现代界面。',
      '延续 5 页内置零基础「新手教程」与第 ⑤ 页提词器内自动扫描环境直传官网「提交反馈」。',
    ],
  },
  {
    version: '1.9.4', date: '2026-12-19', title: '内置零基础新手教程与提词器内直传反馈',
    notes: [
      '新增提词器内置「新手教程」（底部常驻栏与「播放」页模式卡片双入口，按需打开、不打扰日常使用），分四页手把手介绍普通模式 3 步上手、外观与歌词快慢微调、常见问题排查，以及超级模式两类插件的安装、重启生效与更新核对（含一键复制本地歌词库路径）。',
      '教程内新增第 ⑤ 页「提交反馈」：无需打开官网浏览器，自动扫描并透明展示系统、屏幕、当前模式与运行中的音乐播放器（不含任何个人隐私），直接写下描述即可后台上传至官网反馈系统并返回编号。',
      '纯教程与反馈体验更新，不改动原有歌词同步、渲染、缓存与播放器联动核心逻辑。',
    ],
  },
  {
    version: '1.9.3', date: '2026-12-19', title: '稳定性、配置安全与多源/AI 联动修复',
    notes: [
      'AI 歌词回传保护：遇到用户手动编辑或未登记的同名 TTML 文件会自动另存，保留原件不被覆盖。',
      '配置与整合包安全升级：兼容 UTF-8 BOM 配置，文件损坏时拒绝覆写并提示；保留较新版、手改版或自定义文件名的 SPlayer 插件与原有歌词目录。',
      '多源搜词与 L1 缓存修复：按曲目 ID / 逐字 / 双语 / 混合顺序隔离缓存并在跨线程命中时恢复元数据；修复网易云混合词源命中 QQ 音乐或酷狗被拒收、QQ 时长容差与纯音乐标记丢失及 SPlayer 直连同名异曲误配问题。',
      'AI 助手 v1.5.1 与双语 TTML 导入优化：乐评、翻译与氛围过滤缓存按平台隔离，修复启动竞态丢首首歌词；双语 TTML 清晰分隔原文、译文、罗马音及嵌套和声译文，保留纯和声行；修复退出时 AI 悬浮入口重复清理异常。',
    ],
  },
  {
    version: '1.9.2', date: '2026-12-16', title: '软件内更新进度、版本显示与自动清理旧安装包',
    notes: [
      '修正设置页「更新」卡片静态版本号显示，与当前发布版本保持同步。',
      '在软件内下载安装包时实时展示已下载体积（MB）与百分比进度，完成后自动校验 SHA-256 并拉起安装向导。',
      '更新完成后下次启动自动清理配置目录 updates/ 下已安装的旧版本安装包与残留临时文件。',
    ],
  },
  {
    version: '1.9.1', date: '2026-12-15', title: '修复 Windows 11 任务栏歌词跳动',
    notes: [
      '切换显示器或调整窗口时，歌词悬浮窗会留在可用工作区，避免遮住任务栏。',
      '取消对 SPlayer-Next 任务栏歌词的周期性强制置顶，解决反复闪烁问题。',
    ],
  },
  {
    version: '1.9.0', date: '2026-12-15', title: '八芒星暗夜封面与独立更新通道',
    notes: [
      '桌面、托盘和安装向导启用八芒星图标。面板支持自定义背景和纯色显示。',
      '优化 Windows 11 任务栏兼容性。检查更新改用官网 HTTPS 清单和 SHA-256 校验。',
    ],
  },
  {
    version: '1.8.0', date: '2026-12-15', title: '从面板直达官网',
    notes: ['清理旧版反馈、赞赏和教学入口。', '在面板底部即可打开发布页，查看版本目录和双端安装包。'],
  },
  {
    version: '1.7.0', date: '2026-12-14', title: '普通模式与超级模式',
    notes: [
      '独立安装默认进入普通模式。接入 SPlayer-Next 后自动收起词源栏，可对比两种模式并随时切换。',
      '减少置顶闪烁和多余的播放器界面探测，移除旧 Spotify 选项。',
      '修复 IPv6 Fake-IP 代理兼容问题，以及回传译文后重播仍显示旧歌词的问题。',
    ],
  },
  {
    version: '1.6.0', date: '2026-12-13', title: '艺术字体退场与三层字号',
    notes: ['重构字形缓存，改善复杂手写体和毛笔字的退场流畅度。',
      '增加每句最小停留和边缘防裁切，字间距上限提升至 100 px。',
      '统一基础、每行、每字字号设置，移除旧任务栏歌词功能。'],
  },
]

const androidLog: Release[] = [
  {
    version: '1.7.2', date: '2026-12-29', title: '乐友广场 v1.5.0 原生整单连播桥接、已装插件自动热更与静默小更新',
    notes: [
      '新增原生整单连播桥接（playPlaylist / playRecommendedSongWithIds）：配合乐友广场插件 v1.5.0，QQ 音乐支持多首协议一步到位自动开播整张归档歌单，网易云支持直达服务端自动归档云歌单，单曲收听复用服务端预解析 ID 秒开。',
      '已安装乐友广场插件的用户启动时支持后台静默校验热更至最新版（绝不打断正在浏览的广场页面，未安装用户继续保持 100% 零后台社区联网）。',
      '优化版本更新公告策略：常规修 Bug 与小更新不再自动弹出更新公告打扰使用，随时可在「支持」页手动回看。',
    ],
  },
  {
    version: '1.7.1', date: '2026-12-25', title: '桌面歌词贴底零抖动、双击解锁手势隔离与切屏宽度重置',
    notes: [
      '温馨提示：近期集中推进了品牌焕新、新形态上线与实机反馈修复，版本更新比较频繁，给大家带来较多的更新提示敬请谅解！',
      '彻底修复贴底大字号下长短句切换与动画收尾上下回弹：按最大折行高度固定安全行程，并统一普通绘制、打字机与升行动画的整数像素对齐，消除末帧微闪。',
      '修复锁定后双击解锁瞬间可能误触发拖动跳位的问题：引入手势状态隔离，双击解锁后的残留滑动不再拖动或覆盖原记忆位置。',
      '补齐横竖屏旋转、换字体、开关双行、词显模式与动效变化时的宽度棘轮重置，并拆分动画重置与宽度重置（同曲 seek 清爽重置动画同时保留本曲宽度）。',
      '安装包文件名统一焕新为纯英文 WuxianLyric_*，应用包名与双渠道签名保持不变，支持无缝原位覆盖更新。',
    ],
  },
  {
    version: '1.7.0', date: '2026-12-25', title: '无限歌词 · 挖孔屏灵动岛、独立双语与桌面歌词双击解锁',
    notes: [
      '巴士提词器正式更名为无限歌词（WuxianLyric），保留应用包名与原有双签名更新通道，老用户可从「支持」页直接原位更新。',
      '新增挖孔屏灵动岛歌词：胶囊自动对齐顶部摄像头挖孔（无挖孔默认居中），支持自定义宽高、字号、4 套丝滑转场与逐帧防抖柔光扫色，轻触即可展开封面与播放控制。',
      '经典桌面歌词全面优化：超长歌词改为智能平衡多行换行（告别省略号截断），并新增「锁定后双击快捷解锁」（默认开启），无需切回软件即可随时解锁拖动，同时左右空白区仍可点击穿透。',
      '3D 艺术提词、经典桌面歌词与灵动岛三种形态支持各自独立设置「双语 / 仅原文 / 仅译文」，互不影响。',
      '三形态共用自定义暂停自动隐藏（0–300 秒，默认 45 秒，选 0 秒即暂停即隐，也可关闭），恢复播放时立即同步当前句。',
    ],
  },
  {
    version: '1.6.3', date: '2026-12-24', title: '弹幕式歌词显示区域调节与一键带日志反馈',
    notes: [
      '3D 艺术提词新增弹幕式「显示区域」调节：支持 1/4 屏、半屏、3/4 屏、全屏快捷切换与 20%–100% 滑块，可选择顶部/居中/底部锚点或自定义上下左右范围，拖动时在手机缩略图与真实悬浮屏幕上同步实时亮框预览。',
      '新增应用内一键反馈至官网功能：首页横幅与支持页双醒目入口，自动扫描设备型号、权限体检与当前播放器状态，默认附带今日脱敏排障日志（支持发送前预览、复制与文件分享），免开浏览器一键直达开发者反馈箱。',
      '配套乐友广场插件 v1.3.1 同步上线：修复移动端卡片中 track / track-body / track-meta 类名文本泄漏问题，重做手机竖屏推歌卡片双层排版与顶部搜索栏间距，已安装用户可在支持页一键更新插件。',
    ],
  },
  {
    version: '1.6.2', date: '2026-12-24', title: '移植 PC 全套歌词入场/退场动效与经典桌面歌词丝滑转场重做',
    notes: [
      '完整移植电脑端全部歌词入场与退场动效风格：3D 艺术提词支持 8 种入场（智能平滑、柔和淡入、打字机、轻轻上浮、侧滑淡入、轻弹入场、整句齐出、随机入场）与 10 种退场（整行淡出、逐字消失、从左到右、从右到左、快速收缩、轻跃下坠、柔和下沉、渐进失焦、直接消失、随机退场），内置随退场切换的专属「退场风味」滑块。',
      '经典桌面歌词转场引擎全面重做告别生硬硬切：提供 6 种切句风格（丝滑上推接力、打字机逐字敲击、轻弹跃动、侧滑切换、柔光淡入、随机风格），引入独立图层合成淡化消除描边发灰与暂停闪跳。',
    ],
  },
  {
    version: '1.6.1', date: '2026-12-24', title: '乐友广场深度重构（首页大入口、自动读封面、内联评论、活跃播放器一键收听与版本公告）',
    notes: [
      '首页新增大号高亮「巴士乐友广场」入口卡片（支持一键安装并自动打开，未安装前零后台社区联网），并新增每版本一次更新公告弹窗（支持「以后不再接收版本更新公告」与支持页随时开关/回看）。',
      '配合乐友广场插件 v1.3.0：推荐源聚焦网易云音乐、QQ音乐、酷狗音乐三大平台；发帖自动读取当前播放媒体会话封面并支持异步兜底；点击评论直接在卡片内展开互动；窗口与页面色板实时同步主程序当前主题。',
      '升级原生「▶ 一键收听」：自动记忆并优先切入用户当前/最近活跃的音乐播放器（原生深链 + MEDIA_PLAY_FROM_SEARCH 覆盖网易云、QQ音乐、酷狗、Spotify、Apple Music、酷我、椒盐等），联动悬浮提词体验更丝滑。',
    ],
  },
  {
    version: '1.6.0', date: '2026-12-24', title: '可选插件化「巴士乐友广场」（按需下载、一键填歌与自定义头像）',
    notes: [
      '彻底插件化：默认未安装时首页零社区入口、零社区后台联网，体验与 v1.5.0 完全一致；在「支持」页可按需下载 SHA-256 校验的离线社区插件包并随时一键卸载，无动态 DEX 安全风险。',
      '插件内支持账号注册登录（SVG 验证码）、系统相册选图上传自定义头像、7 种流光头衔切换佩戴、推歌发帖（原生桥接「一键填入当前正在听的歌」）、点赞评论举报与周榜/月榜实时排行。',
    ],
  },
  {
    version: '1.5.0', date: '2026-12-23', title: '经典桌面歌词模式与 6 套主题外观正式合流',
    notes: [
      '首页一键切换 3D 艺术提词与经典桌面歌词。解锁后可上下拖动歌词条，用迷你控条直接切歌、暂停和继续播放。',
      '锁定后只保留歌词，点击可穿透到下方应用，通知栏可一键解锁。支持双行歌词、5 种高亮色和 14–34 sp 字号。',
      '6 套主题和 RGB 滑块调色正式上线。通过系统文件选择器（SAF）选取自定义底图，还能调节图片可见度。',
    ],
  },
  {
    version: '1.4.0', date: '2026-12-15', title: '八芒星暗夜封面与更新包清理',
    notes: ['启用八芒星图标、星纹底图与首页封面。',
      '安装后自动清理应用内下载的更新包，启动时也会离线清理。',
      '支持从旧版同签名覆盖升级，保留字体和原有权限。'],
  },
  {
    version: '1.3.0', date: '2026-12-15', title: '应用内更新与支持中心',
    notes: ['自动检查更新，根据应用签名选择安装包。', '显示下载进度，校验 SHA-256 和签名后打开系统安装器。',
      '新增支持页，可手动检查、分享官网链接和查看更新记录。'],
  },
  {
    version: '1.2.0', date: '2026-12-15', title: '四大混合词源与歌词微调',
    notes: ['加入 QQ 音乐，与网易云、酷狗、LRCLIB 一起支持自由排序和单源切换。',
      '支持每首歌独立调整 ±10 秒、手动编辑双语 LRC 与恢复在线歌词。',
      '采用 v1 + v2 签名，关闭代码与资源裁剪以提升安装兼容性。'],
  },
  {
    version: '1.1.0', date: '2026-12-14', title: '3D 倾角与逐字出场',
    notes: ['加入空间透视、随机倾角、逐字出场与柔光投影。', '优化中英文换行，修复暂停或停止后歌词闪现。'],
  },
  {
    version: '1.0.0', date: '2026-12-14', title: 'Android 原生首发',
    notes: ['支持网易云、QQ 音乐、酷狗和通用媒体会话，悬浮歌词支持点击穿透。',
      '支持导入 TTF / OTF 字体、三层字号、每句最小停留与边缘防裁切。'],
  },
]

export const androidFallback: AndroidInfo = {
  version: '1.7.2',
  release: { url: '/app/WuxianLyric_v1.7.2_install.apk', size: '11.6 MB' },
  legacy: { url: '/app/WuxianLyric_v1.7.2_update.apk', size: '11.6 MB' },
  changelog: androidLog,
}

export const pcBetaPackages = {
  setup: { url: '/app/beta/WuxianLyric_PC_v3.1.4-beta1_Setup.exe', size: '32.9 MB' },
  linuxUniversal: { url: '/app/beta/WuxianLyric-v3.1.4-beta1-x86_64.AppImage', size: '46.7 MB' },
  linuxWayland: { url: '/app/beta/WuxianLyric-v3.1.4-beta1-wayland-x86_64.AppImage', size: '180.1 MB' },
  linuxDeb: { url: '/app/beta/WuxianLyric_v3.1.4-beta1_amd64.deb', size: '39.0 MB' },
  linuxRpm: { url: '/app/beta/WuxianLyric-3.1.4-beta1-1.x86_64.rpm', size: '153.8 MB' },
  linuxBundle: { url: '/app/beta/WuxianLyric_Linux_SPlayer_AI_v3.1.4-beta1.tar.gz', size: '330.0 MB' },
  communityPlugin: { url: '/app/plugins/LimbusLyric_Community_PC_v1.5.3.zip', size: '41.0 KB' },
  legacyWin32: { url: '/app/beta/WuxianLyric_Legacy_Win32_x86.exe', size: '209 KB' },
}

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isRelease(item: unknown): item is Release {
  return record(item) && typeof item.version === 'string' && typeof item.title === 'string'
    && typeof item.date === 'string' && Array.isArray(item.notes)
    && item.notes.every((note: unknown) => typeof note === 'string')
}

function readPackage(input: unknown, fallback: PackageLink): PackageLink | null {
  if (!record(input) || typeof input.url !== 'string') return null
  try {
    const url = new URL(input.url, official)
    if (url.origin !== new URL(official).origin || url.username || url.password
      || !/^\/app\/[^/]+\.apk$/i.test(url.pathname)) return null
    const bytes = Number(input.sizeBytes)
    return {
      url: url.pathname + url.search,
      size: Number.isFinite(bytes) && bytes > 0 ? (bytes / 1048576).toFixed(1) + ' MB'
        : url.pathname === fallback.url ? fallback.size : 'APK',
    }
  } catch {
    return null
  }
}

async function readJson(path: string, signal: AbortSignal): Promise<unknown> {
  const response = await fetch(path, { signal, cache: 'no-store' })
  if (!response.ok) throw new Error('HTTP ' + response.status)
  return response.json()
}

export async function getAndroid(signal: AbortSignal): Promise<AndroidInfo> {
  const data = await readJson('/app/version.json', signal)
  if (!record(data)) return androidFallback
  const history = Array.isArray(data.changelog) ? data.changelog.filter(isRelease) : []
  const changelog = history.length ? history : androidLog
  const version = typeof data.latestVersion === 'string' ? data.latestVersion.trim().replace(/^v/i, '') : ''
  const packages: Record<string, unknown> = record(data.packages) ? data.packages : {}
  const release = readPackage(packages.release, androidFallback.release)
  const legacy = readPackage(packages.legacy, androidFallback.legacy)
  // Keep both signature channels and the displayed release number in sync.
  if (!release || !legacy || !/^\d+\.\d+\.\d+(?:[-.][\w.-]+)?$/.test(version)) {
    return { ...androidFallback, changelog }
  }
  return { version, release, legacy, changelog }
}

export async function getStats(signal: AbortSignal): Promise<Stats | null> {
  const data = await readJson('/app/api/stats', signal)
  if (!record(data) || data.ok === false) return null
  const { total, android, pc } = data
  if (typeof total !== 'number' || typeof android !== 'number' || typeof pc !== 'number'
    || ![total, android, pc].every(n => Number.isSafeInteger(n) && n >= 0)) return null
  const linux = typeof data.linux === 'number' && Number.isSafeInteger(data.linux) && data.linux >= 0
    ? data.linux : null
  return { total, android, pc, linux }
}

export interface FeedbackFields {
  platform: string
  category: string
  version: string
  env: string
  content: string
  contact: string
}

export async function submitFeedback(fields: FeedbackFields, signal: AbortSignal): Promise<number> {
  const body = JSON.stringify(fields)
  if (new TextEncoder().encode(body).length > 8192) {
    throw new Error('提交内容超过 8 KB，请精简描述后再试。')
  }
  const response = await fetch('/app/api/feedback', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body,
    signal,
  })
  const result: unknown = await response.json().catch(() => null)
  if (response.ok && record(result) && result.ok === true &&
      typeof result.id === 'number' && Number.isSafeInteger(result.id)) {
    return result.id
  }
  if (record(result) && typeof result.error === 'string' && result.error.trim()) {
    throw new Error(result.error)
  }
  throw new Error(response.status === 429 ? '提交过于频繁，请稍后再试。' : '暂时无法确认提交结果，请稍后再试。')
}

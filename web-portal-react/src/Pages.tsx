import { useState } from 'react'
import {
  ArrowRight, ArrowUpRight, BatteryCharging, Bell, Box, Check, CircleAlert, FileType2,
  FlaskConical, Globe2, ImagePlus, Layers3, LockKeyhole, Monitor, PackageCheck,
  Palette, Pickaxe, ShieldCheck, SlidersHorizontal, Smartphone, type LucideIcon,
} from 'lucide-react'
import { CopyButton, External, Feedback, Logo, PackageButton, PageTitle } from './components'
import { betaPackages, betaVersion, groupNumber, pcLog, pcVersion, repo,
  type AndroidInfo, type Platform, type Release } from './data'

export function Beta() {
  return (
    <>
      <section className="glass beta-cover">
        <Logo beta />
        <div>
          <span className="eyebrow"><FlaskConical />LimbusLyric Beta</span>
          <h1>抢先体验</h1>
          <p>给提词器换一张你喜欢的背景。</p>
        </div>
      </section>
      <div className="advisory">
        <CircleAlert />
        <p><strong>尝鲜须知</strong>　测试版可能存在兼容性问题，请先备份重要设置，选择与当前版本签名一致的安装包。系统可能不允许直接降级。</p>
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
          <span className="release-tag">v{pcVersion} · 正式版</span>
          <p>上一期电脑端体验功能已全部并入正式版。前往下载中心，即可获得八芒星封面、独立更新通道和 Windows 11 任务栏歌词修复。</p>
          <a className="btn secondary" href="#/#pc">前往 Windows 下载区<ArrowRight /></a>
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
  return (
    <>
      <PageTitle title="公告与权限" tag="Notice">了解 Android 权限用途、平台支持情况和社区消息。</PageTitle>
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

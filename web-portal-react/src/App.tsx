import { useEffect, useLayoutEffect, useRef, useState, type MouseEvent } from 'react'
import { ArrowUpRight, ExternalLink, Github, Heart } from 'lucide-react'
import { BrowserGuide, External, Feedback, Logo } from './components'
import { androidFallback, feedbackRoute, getAndroid, getStats, repo, type Platform, type Stats } from './data'
import Downloads from './Downloads'
import Community from './Community'
import { Beta, Changelog, FeedbackPage, Notice } from './Pages'

const navigation = [
  ['#/', '下载中心'], ['#/community', '乐友广场'], ['#/beta', '测试与归档'], ['#/changelog', '更新日志'], ['#/notice', '公告'],
] as const
const views = [...navigation, [feedbackRoute, '反馈建议']] as const
const ua = navigator.userAgent
const embedded = /MicroMessenger|QQ\//i.test(ua)
const platform: Platform = /Android|Mobile|iPhone|iPad|iPod/i.test(ua)
  ? 'android'
  : !/Android/i.test(ua) && /Linux|X11/i.test(ua)
    ? 'linux'
    : 'pc'

function App() {
  const [hash, setHash] = useState(window.location.hash)
  const [android, setAndroid] = useState(androidFallback)
  const [stats, setStats] = useState<Stats | null>(null)
  const [guide, setGuide] = useState(false)
  const header = useRef<HTMLElement>(null)
  const [, path, anchor] = hash === '#preview' ? ['', '/', 'preview'] : hash.split('#')
  const [route, label] = views.find(([href]) => href === '#' + path) ?? navigation[0]

  useEffect(() => {
    const change = () => {
      setGuide(false)
      setHash(window.location.hash)
    }
    window.addEventListener('hashchange', change)
    return () => window.removeEventListener('hashchange', change)
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    void getAndroid(signal).then(data => { if (!signal.aborted) setAndroid(data) }).catch(() => {})
    const refresh = () => {
      if (document.hidden) return
      void getStats(signal).then(data => { if (!signal.aborted && data) setStats(data) }).catch(() => {})
    }
    refresh()
    const timer = window.setInterval(refresh, 60000)
    document.addEventListener('visibilitychange', refresh)
    return () => {
      controller.abort()
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', refresh)
    }
  }, [])

  function scrollToRoute() {
    const target = anchor && document.getElementById(anchor)
    const top = target ? target.getBoundingClientRect().top + window.scrollY
      - (header.current?.offsetHeight ?? 0) - 18 : 0
    const smooth = target && !window.matchMedia('(prefers-reduced-motion: reduce)').matches
    window.scrollTo({ top: Math.max(0, top), behavior: smooth ? 'smooth' : 'auto' })
  }

  useLayoutEffect(() => {
    document.title = label + ' · 无限歌词 WuxianLyric'
    scrollToRoute()
  }, [hash])

  function handleClick(event: MouseEvent<HTMLDivElement>) {
    if (!(event.target instanceof Element)) return
    const link = event.target.closest<HTMLAnchorElement>('a[href]')
    if (!link) return
    if (embedded && /\.apk$/i.test(link.pathname)) {
      event.preventDefault()
      setGuide(true)
    } else if (link.getAttribute('href') === hash) {
      event.preventDefault()
      scrollToRoute()
    }
  }

  return (
    <div onClickCapture={handleClick}>
      <div className="night-sky" aria-hidden="true"><i /><i /><i /></div>
      <header className="mast" ref={header}>
        {embedded && <button className="browser-hint" onClick={() => setGuide(true)}>
          <ExternalLink /> 下载 APK 请在默认浏览器中打开 <ArrowUpRight />
        </button>}
        <div className="shell mast-inner">
          <a className="brand" href="#/" aria-label="无限歌词 WuxianLyric 首页">
            <Logo /><span>WuxianLyric</span><span className="brand-cn">无限歌词</span>
          </a>
          <nav aria-label="主导航">
            {navigation.map(([href, text]) => (
              <a key={href} href={href} aria-current={route === href ? 'page' : undefined}>{text}</a>
            ))}
          </nav>
          <div className="tools">
            <Feedback className="tool feedback" active={route === feedbackRoute}>反馈建议</Feedback>
            <External href={repo} className="tool repo"><Github aria-label="GitHub" /><span>GitHub</span></External>
          </div>
        </div>
      </header>
      <main className="shell" key={route}>
        {route === '#/' && <Downloads android={android} stats={stats} platform={platform} />}
        {route === '#/community' && <Community />}
        {route === '#/beta' && <Beta />}
        {route === '#/changelog' && <Changelog android={android} platform={platform} />}
        {route === '#/notice' && <Notice />}
        {route === feedbackRoute && <FeedbackPage platform={platform} />}
      </main>
      <footer className="shell footer">
        <span><Heart /> 无限歌词 · WuxianLyric（原巴士提词器）</span>
        <External className="text-link" href={repo + '/blob/main/LICENSE'}>GPL-3.0 <ArrowUpRight /></External>
      </footer>
      {guide && <BrowserGuide close={() => setGuide(false)} />}
    </div>
  )
}

export default App

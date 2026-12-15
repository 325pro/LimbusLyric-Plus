import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Bug, Check, ChevronRight, Copy, Download, Ellipsis, ExternalLink, Sparkles, X } from 'lucide-react'
import { feedbackRoute, official, type PackageLink } from './data'

export function External({ href, children, className = 'btn secondary' }: {
  href: string; children: ReactNode; className?: string
}) {
  return <a href={href} className={className} target="_blank" rel="noopener noreferrer">{children}</a>
}

export function Feedback({ children = '反馈问题', className = 'btn secondary', active = false }: {
  children?: ReactNode; className?: string; active?: boolean
}) {
  return <a href={feedbackRoute} className={className} aria-current={active ? 'page' : undefined}>
    <Bug />{children}
  </a>
}

export function Logo({ beta = false }: { beta?: boolean }) {
  const [failed, setFailed] = useState(false)
  if (failed) return (
    <svg className="emblem" viewBox="-100 -100 200 200" aria-hidden="true" fill="none" stroke="currentColor">
      {[0, 45, 90, 135, 180, 225, 270, 315].map(angle =>
        <path key={angle} transform={'rotate(' + angle + ')'} d="M-27-20 Q-8-40 0-94 Q8-40 27-20 L0-10Z M0-83V-16" />)}
      {[12, 26, 48, 52, 65].map(r => <circle key={r} r={r} />)}
    </svg>
  )
  return <img className="emblem" src={beta ? '/app/beta/app_logo_256.png' : '/app/app_logo_256.png'}
    alt="" width="256" height="256" onError={() => setFailed(true)} />
}

export function CopyButton({ value, children }: { value: string; children: ReactNode }) {
  const [status, setStatus] = useState<'idle' | 'success' | 'manual'>('idle')
  useEffect(() => {
    if (status !== 'success') return
    const timer = window.setTimeout(() => setStatus('idle'), 2200)
    return () => window.clearTimeout(timer)
  }, [status])

  async function copy() {
    try {
      await navigator.clipboard.writeText(value)
      setStatus('success')
    } catch {
      const field = document.createElement('textarea')
      field.value = value
      field.readOnly = true
      field.style.cssText = 'position:fixed;top:0;left:0;opacity:0'
      document.body.appendChild(field)
      try {
        field.select()
        field.setSelectionRange(0, value.length)
        setStatus(document.execCommand('copy') ? 'success' : 'manual')
      } catch {
        setStatus('manual')
      } finally {
        field.remove()
      }
    }
  }
  return (
    <>
      <button className="btn secondary" onClick={copy} aria-live="polite">
        {status === 'success' ? <><Check />已复制</> : <><Copy />{children}</>}
      </button>
      {status === 'manual' && <input className="copy-field" aria-label="请长按或选中复制" readOnly
        value={value} autoFocus onFocus={event => event.currentTarget.select()} />}
    </>
  )
}

export function PackageButton({ file, children, primary = false }: {
  file: PackageLink; children: ReactNode; primary?: boolean
}) {
  return (
    <a className={'package' + (primary ? ' primary' : '')} href={file.url} download>
      <Download aria-hidden="true" /><span>{children}</span><small>{file.size}</small>
    </a>
  )
}

export function BrowserGuide({ close }: { close: () => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const dialog = ref.current
    if (!dialog) return
    const previous = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    if (typeof dialog.showModal === 'function') dialog.showModal()
    else dialog.setAttribute('open', '')
    return () => {
      document.body.style.overflow = previous
      dialog.close?.()
    }
  }, [])
  return (
    <div className="guide-screen" onClick={e => { if (e.target === e.currentTarget) close() }}>
      <dialog ref={ref} aria-labelledby="guide-title" onCancel={close} onClick={e => {
        if (e.target === e.currentTarget) close()
      }}>
        <div className="guide-content">
          <button className="close" aria-label="关闭提示" onClick={close}><X /></button>
          <div className="icon-box"><ExternalLink /></div>
          <h2 id="guide-title">请用手机浏览器下载</h2>
          <p>微信和 QQ 可能拦截 APK 文件。打开系统浏览器后，再点击对应的安装包。</p>
          <div className="guide-steps">右上角 <Ellipsis /><ChevronRight /> 在默认浏览器中打开</div>
          <CopyButton value={official + window.location.hash}>复制当前页面链接</CopyButton>
          <button className="btn solid" onClick={close}>知道了</button>
        </div>
      </dialog>
    </div>
  )
}

export function PageTitle({ tag, title, children }: { tag: string; title: string; children: ReactNode }) {
  return <header className="page-title">
    <span className="eyebrow"><Sparkles />{tag}</span><h1>{title}</h1><p>{children}</p>
  </header>
}

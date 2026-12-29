import {
  createContext, useCallback, useContext, useEffect, useRef, useState,
  type FormEvent, type ReactNode,
} from 'react'
import {
  ArrowRight, AudioLines, Award, Check, ChevronDown, Crown, Disc3, Flag, Flame,
  Heart, ImagePlus, KeyRound, LogOut, MessageCircle, Music2, PenLine, Pin, Play, Plus, Quote,
  Copy, Download, Headphones, ListMusic, Pause, Repeat, Shuffle, SkipBack, SkipForward,
  RefreshCw, Search, Send, ShieldCheck, Sparkles, Trash2, Trophy, X,
} from 'lucide-react'
import './community.css'

const base = '/app/api/community'
const tokenKey = 'limbus_community_token'
const tags = ['燃曲', '治愈', '日语', '二次元', '纯音乐', '深夜', '怀旧', '欧美']
const discussionTags = ['日常聊天', '歌单交流', '提词器美化', '老机点亮', '求歌寻曲', '功能建议']
const platforms = ['网易云音乐', 'QQ音乐', '酷狗音乐']
const sources = { web: '网页', pc: 'PC 插件', android: 'Android 插件' }
const tabs = [
  ['latest', '最新推歌', Sparkles], ['hot', '热门推歌', Flame],
  ['discussion', '帖子频道', MessageCircle], ['week', '周榜', Trophy], ['month', '月榜', Crown],
] as const
type Tab = typeof tabs[number][0]
type Title = { id: number; name: string; icon: string; style: string; description?: string }
type Author = { id: number; display_name: string; username: string; is_admin: boolean; title: Title | null; avatar_url?: string }
type Profile = {
  user: Author & { muted_until: number }; current_title: Title | null; titles: Title[]
  unread: number; stats: { posts: number; likes: number; comments: number }
}
type Song = {
  id: number; song_title: string; artist: string; like_count: number; platform?: string; cover_url?: string
  netease_song_id?: string; qq_songmid?: string
}
type Track = Omit<Song, 'id'> & { post_id: number; album: string; audio_url: string; author_name: string }
type Playlist = {
  id: string; title: string; period: 'week' | 'month'; covers: string[]
  track_count: number; total_likes: number; tracks: Track[]
  archive_id?: string; frozen?: boolean; netease_playlist_id?: string
}
type Post = Song & {
  post_type?: 'song' | 'discussion'; title?: string; content?: string; image_url?: string
  author: Author; album: string; platform: string; tags: string[]; lyric_quote: string; comment: string
  source_client: keyof typeof sources; created_at: number; pinned: boolean; liked: boolean; comment_count: number
}
type Reply = { id: number; author: Author; content: string; created_at: number }
type Ranking = { rank: number; author: Author; like_count: number }
type BoardArchive = {
  id: string; label: string; start_at: number; end_at: number; frozen: boolean; is_current: boolean
  track_count: number; total_likes: number; netease_playlist_id?: string
}
type Board = {
  period: 'week' | 'month'; playlist?: Playlist
  archives?: BoardArchive[]; selected_archive?: string
  top_posts: Post[]; top_recommenders: (Ranking & { best_post: Song })[]
  last_winners: (Ranking & { post_id: number; title: Title })[]
}
type Target = { target_type: 'post' | 'comment'; target_id: number }
type Panel = 'login' | 'register' | 'password' | 'publish' | 'discussion' | 'titles' | Target
type Options = { body?: object; method?: 'DELETE'; signal?: AbortSignal; anonymous?: boolean }
type Api = <T = void>(path: string, options?: Options) => Promise<T>
type Session = {
  player: ReturnType<typeof usePlayer>
  updateProfile: (data: Profile) => void
  api: Api; me: Profile | null; open: (panel: Panel) => void; notify: (message: string) => void
  refresh: () => void; logout: () => void; ready: boolean
}
const Plaza = createContext<Session | null>(null)
function usePlaza() { return useContext(Plaza)! }
function message(error: unknown) { return error instanceof Error ? error.message : '暂时无法连接广场，请稍后重试。' }
function date(seconds: number) {
  return new Date(seconds * 1000).toLocaleString('zh-CN', { dateStyle: 'medium', timeStyle: 'short', hour12: false })
}
function readToken() {
  try { return localStorage.getItem(tokenKey) || '' } catch { return '' }
}
const badgeStyles = new Set(['prism', 'mythic', 'crimson', 'violet', 'mint', 'rose', 'gold'])
function Badge({ title }: { title: Title }) {
  return <span className={'ly-badge ly-' + (badgeStyles.has(title.style) ? title.style : 'rose')}
    title={title.description}><span>{title.icon} {title.name}</span></span>
}

async function prepareImage(file: File, pixels: 128 | 240 | 960) {
  if (!file.size || file.size > 16 * 1024 * 1024) throw Error('请选择 16 MB 以内的照片。')
  const bytes = new Uint8Array(await file.slice(0, 12).arrayBuffer())
  const header = String.fromCharCode(...bytes)
  if (!(header.startsWith('\x89PNG\r\n\x1a\n') || header.startsWith('\xff\xd8\xff') ||
        (header.startsWith('RIFF') && header.slice(8) === 'WEBP'))) {
    throw Error('请选择 PNG、JPG 或 WebP 图片。')
  }
  const picture = await createImageBitmap(file).catch(() => { throw Error('图片无法读取，请换一张试试。') })
  try {
    const canvas = document.createElement('canvas')
    const { width, height } = picture
    const fit = pixels === 960
    const scale = Math.min(1, pixels / Math.max(width, height))
    canvas.width = fit ? Math.max(1, Math.round(width * scale)) : pixels
    canvas.height = fit ? Math.max(1, Math.round(height * scale)) : pixels
    const ctx = canvas.getContext('2d')
    if (!ctx) throw Error('无法处理图片，请更新浏览器组件。')
    const side = Math.min(width, height)
    ctx.fillStyle = '#241829'
    ctx.fillRect(0, 0, pixels, pixels)
    ctx.imageSmoothingQuality = 'high'
    if (fit) ctx.drawImage(picture, 0, 0, canvas.width, canvas.height)
    else ctx.drawImage(picture, (width - side) / 2, (height - side) / 2, side, side, 0, 0, pixels, pixels)
    const maxEncoded = fit ? Math.floor(280 * 1024 * 4 / 3) : 128 * 1024
    for (const quality of [0.84, 0.7, 0.55, 0.4, 0.28]) {
      let encoded = canvas.toDataURL('image/webp', quality)
      if (!encoded.startsWith('data:image/webp;')) encoded = canvas.toDataURL('image/jpeg', quality)
      if (encoded.length <= maxEncoded && /^data:image\/(webp|jpeg);base64,/.test(encoded)) return encoded
    }
    throw Error('图片压缩失败，请换一张图片。')
  } finally { picture.close() }
}

function Avatar({ user, compact }: { user: Author; compact: boolean }) {
  const [failed, setFailed] = useState('')
  const path = user.avatar_url || ''
  const valid = /^\/app\/api\/community\/avatar\/[1-9]\d*\?v=\d+$/.test(path)
  return <span className="ly-avatar" data-compact={compact} data-ring={user.title?.style} aria-hidden="true">
    {valid && failed !== path
      ? <img src={path} alt="" loading="lazy" decoding="async" referrerPolicy="no-referrer" onError={() => setFailed(path)} />
      : Array.from(user.display_name)[0]}
  </span>
}

function Identity({ author, compact = false, pick, award }: {
  author: Author; compact?: boolean; pick?: () => void; award?: Title
}) {
  const { me } = usePlaza()
  const user = me?.user.id === author.id ? me.user : author
  const face = <Avatar user={user} compact={compact} />
  return <div className="ly-identity">
    {pick ? <button className="ly-pick" aria-label="更换头像" onClick={pick}>{face}</button> : face}
    <strong title={'@' + user.username}>{user.display_name}</strong>
    {user.is_admin && <span className="ly-admin"><ShieldCheck />管理员</span>}
    {award ? <Badge title={award} /> : user.title && <Badge title={user.title} />}
  </div>
}

function Dialog({ heading, close, children, busy }: {
  heading: string; close: () => void; children: ReactNode; busy: boolean
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const box = ref.current!
    box.showModal()
    const previous = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => { box.close(); document.body.style.overflow = previous }
  }, [])
  return <dialog ref={ref} className="ly-dialog" aria-labelledby="ly-heading"
    onCancel={event => { event.preventDefault(); if (!busy) close() }}>
    <div className="ly-dialog-head"><h2 id="ly-heading">{heading}</h2>
      <button type="button" disabled={busy} aria-label="关闭弹窗" onClick={close}><X /></button>
    </div>
    {children}
  </dialog>
}

function TagEditor({ selected, change, discussion }: { discussion: boolean; selected: string[]; change: (items: string[]) => void }) {
  const [draft, setDraft] = useState('')
  const [hint, setHint] = useState('')
  function toggle(tag: string) {
    setHint('')
    if (selected.includes(tag)) change(selected.filter(t => t !== tag))
    else if (selected.length >= 3) setHint('最多选 3 个标签，可点已选标签取消。')
    else change([...selected, tag])
  }
  function add() {
    const tag = draft.trim().replace(/^#+/, '').trim()
    if (!tag) return
    if (selected.some(t => t.normalize('NFKC').toLowerCase() === tag.normalize('NFKC').toLowerCase())) {
      setHint('已经选过这个标签了。')
      return
    }
    toggle(tag)
    if (selected.length < 3) setDraft('')
  }
  return <div className="ly-tag-edit">
    <span>{discussion ? '帖子标签' : '歌曲标签'} <small>{selected.length} / 3</small></span>
    <div className="ly-tags">{Array.from(new Set([...(discussion ? discussionTags : tags), ...selected])).map(tag =>
      <button key={tag} type="button" aria-pressed={selected.includes(tag)} onClick={() => toggle(tag)}>#{tag}</button>)}</div>
    <div className="ly-inline"><input maxLength={16} aria-label="自定义标签" placeholder="自定义标签，按回车添加"
      value={draft} onChange={e => setDraft(e.target.value)} onKeyDown={e => {
        if (e.key === 'Enter' && !e.nativeEvent.isComposing) { e.preventDefault(); add() }
      }} />
      <button className="btn secondary" type="button" onClick={add}><Plus />添加</button></div>
    {hint && <small role="status">{hint}</small>}
  </div>
}

function PostDraft({ discussion, active, cropping, setCropping }: {
  discussion: boolean; active: boolean; cropping: boolean; setCropping: (busy: boolean) => void
}) {
  const [selected, setSelected] = useState<string[]>([])
  const coverInput = useRef<HTMLInputElement>(null)
  const [cover, setCover] = useState('')
  const [coverError, setCoverError] = useState('')
  async function chooseCover(file: File) {
    setCropping(true)
    setCoverError('')
    try { setCover(await prepareImage(file, discussion ? 960 : 240)) }
    catch (e) { setCoverError(message(e)) }
    finally { setCropping(false) }
  }
  // Inactive drafts keep their inputs but do not participate in validation or FormData.
  return <fieldset className="ly-draft" hidden={!active} disabled={!active}>
    {discussion ? <>
      <label>帖子标题<input required name="title" minLength={2} maxLength={80} placeholder="用 2–80 个字概括你想聊的话题" /></label>
      <label>正文<textarea name="content" required rows={7} minLength={4} maxLength={2000}
        placeholder="和乐友分享你的想法，4–2000 字。" /></label>
    </> : <div className="ly-pair">
      <label>歌名<input required name="song_title" maxLength={80} placeholder="想和大家分享哪首歌？" /></label>
      <label>歌手（选填）<input name="artist" maxLength={80} /></label>
      <label>专辑（选填）<input name="album" maxLength={80} /></label>
      <label>音乐平台<select name="platform">{platforms.map(p => <option key={p}>{p}</option>)}</select></label>
    </div>}
    <div className="ly-cover-edit">
      <input ref={coverInput} hidden type="file" accept="image/jpeg,image/png,image/webp" onChange={event => {
        const file = event.currentTarget.files?.[0]
        event.currentTarget.value = ''
        if (file) void chooseCover(file)
      }} />
      <button type="button" className="ly-cover-square" aria-label={discussion ? '选择帖子配图' : '选择歌曲封面'} disabled={cropping}
        onClick={() => coverInput.current?.click()}>
        {cover ? <img src={cover} alt={discussion ? '帖子配图预览' : '裁切后的歌曲封面'} /> : <ImagePlus aria-hidden="true" />}
      </button>
      <div>
        <strong>{discussion ? '帖子配图' : '歌曲封面'}（选填）</strong>
        <small>JPG、PNG 或 WebP · {discussion ? '保留比例，最长边 960 px，限 280 KB' : '自动居中裁切为 240 × 240'}</small>
        <div className="ly-inline">
          <button type="button" disabled={cropping} onClick={() => coverInput.current?.click()}>
            {cropping ? '正在处理…' : cover ? '重新选择' : '选择图片'}
          </button>
          {cover && <button type="button" disabled={cropping} onClick={() => { setCover(''); setCoverError('') }}>移除</button>}
        </div>
        {coverError && <p role="alert" className="ly-error">{coverError}</p>}
      </div>
    </div>
    {cover && <input type="hidden" name="picture" value={cover.split(',')[1]} />}
    {selected.map(tag => <input key={tag} type="hidden" name="tags" value={tag} />)}
    <TagEditor selected={selected} change={setSelected} discussion={discussion} />
    {discussion ? <small>请勿发布外链。30 分钟内请勿重复发布同标题帖子。</small> : <>
      <label>精选歌词（选填）<textarea name="lyric_quote" rows={2} maxLength={180} placeholder="摘录一句打动你的歌词" /></label>
      <label>推荐理由<textarea name="comment" required minLength={4} maxLength={1000} rows={4}
        placeholder="你在什么时候听到它？分享让你心动的瞬间，4–1000 字。" /></label>
      <small>请勿发布外链。每首歌 30 分钟内只能推荐一次。</small>
    </>}
  </fieldset>
}

type Challenge = { captcha_id: string; svg: string; expires_in: number }
function CommunityDialog({ panel, close, signedIn, published, equipped }: {
  panel: Panel; close: () => void; signedIn: (data: Profile & { token: string }) => void
  published: (discussion: boolean) => void; equipped: (profile: Profile) => void
}) {
  const { api, me, open, notify } = usePlaza()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const publishing = panel === 'publish' || panel === 'discussion'
  const [discussion, setDiscussion] = useState(panel === 'discussion')
  const [cropping, setCropping] = useState(false)
  const [captcha, setCaptcha] = useState<Challenge | null>(null)
  const [refreshId, setRefreshId] = useState(0)
  const [captchaError, setCaptchaError] = useState('')
  const isRegister = panel === 'register'
  const isAuth = isRegister || panel === 'login'
  const heading = typeof panel === 'object' ? '举报' + (panel.target_type === 'post' ? '帖子' : '评论') :
    publishing ? (discussion ? '发布帖子' : '发布推歌') :
    { register: '加入乐友广场', login: '登录乐友广场', publish: '发布推歌', titles: '我的头衔', password: '修改密码' }[panel]

  useEffect(() => {
    if (!isRegister) return
    const ctrl = new AbortController()
    setCaptcha(null)
    setCaptchaError('')
    api<Challenge>('/captcha', { signal: ctrl.signal, anonymous: true })
      .then(data => { if (!ctrl.signal.aborted) setCaptcha(data) })
      .catch(e => { if (!ctrl.signal.aborted) setCaptchaError(message(e)) })
    return () => ctrl.abort()
  }, [isRegister, refreshId, api])

  async function perform(action: () => Promise<void>) {
    if (busy) return
    setBusy(true)
    setError('')
    try { await action() } catch (e) { setError(message(e)) } finally { setBusy(false) }
  }
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (cropping) return
    const data = new FormData(event.currentTarget)
    const value = (name: string) => String(data.get(name) ?? '')
    const text = (name: string) => value(name).trim()
    void perform(async () => {
      if (isAuth) {
        const body = { username: text('username'), password: value('password'),
          ...(isRegister && { captcha_id: captcha?.captcha_id, captcha_code: text('captcha_code') }),
          ...(isRegister && text('display_name') && { display_name: text('display_name') }) }
        try {
          signedIn(await api<Profile & { token: string }>('/auth/' + panel, { body, anonymous: true }))
        } catch (e) {
          if (isRegister) setRefreshId(i => i + 1)
          throw e
        }
        return
      }
      if (publishing) {
        const shared = { tags: data.getAll('tags'), source_client: 'web' }
        const image = text('picture')
        if (discussion && (Array.from(text('title')).length < 2 || Array.from(text('content')).length < 4)) {
          throw Error('请填写至少 2 个字的标题和 4 个字的正文。')
        }
        await api('/posts', { body: discussion ? {
          ...shared, post_type: 'discussion', title: text('title'), content: text('content'),
          ...(image && { image_b64: image }),
        } : {
          ...shared, song_title: text('song_title'), artist: text('artist'), album: text('album'), platform: text('platform'),
          lyric_quote: text('lyric_quote'), comment: text('comment'), ...(image && { cover_b64: image }),
        } })
        published(discussion)
        return
      }
      if (panel === 'password') {
        if (value('new_password') !== value('confirm')) throw new Error('两次输入的新密码不一致。')
        await api('/auth/password', { body: { old_password: value('old_password'), new_password: value('new_password') } })
        notify('密码已更新，其他设备已退出登录。')
      } else if (typeof panel === 'object') {
        await api('/reports', { body: { ...panel, reason: text('reason') } })
        notify('举报已提交，感谢你帮忙维护广场。')
      }
      close()
    })
  }
  function wear(id: number | null) {
    void perform(async () => {
      equipped(await api<Profile>('/me/title', { body: { title_id: id } }))
      close()
      notify(id ? '已佩戴新头衔。' : '已卸下头衔。')
    })
  }

  return <Dialog heading={heading} close={close} busy={busy}>
    <form onSubmit={submit}>
      <fieldset disabled={busy}>
        {isAuth && <>
          <label>用户名<input required name="username" minLength={2} maxLength={20} autoComplete="username"
            placeholder="2–20 位中文、字母、数字、下划线或短横线" /></label>
          {isRegister && <label>昵称（选填）<input name="display_name" maxLength={24} placeholder="留空则展示用户名" /></label>}
          <label>密码<input required type="password" name="password" minLength={8} maxLength={64}
            autoComplete={isRegister ? 'new-password' : 'current-password'} placeholder="8–64 位，包含字母和数字" /></label>
          {isRegister && <div>
            <div className="ly-inline">
              <input key={refreshId} aria-label="图形验证码" required name="captcha_code" autoComplete="off"
                maxLength={4} minLength={4} placeholder="4 位验证码" />
              <button className="ly-captcha" aria-label="刷新验证码" type="button"
                disabled={!captcha && !captchaError} onClick={() => setRefreshId(i => i + 1)}>
                {captcha ? <img alt="图形验证码" width="164" height="56"
                  src={'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(captcha.svg)} /> : captchaError ? '点击重试' : '正在加载…'}
              </button>
            </div>
            <small>{captchaError || '验证码 3 分钟内有效，点击图片可更换。'}</small>
          </div>}
        </>}
        {panel === 'password' && <>
          <label>当前密码<input name="old_password" type="password" required autoComplete="current-password" maxLength={64} /></label>
          <label>新密码<input name="new_password" type="password" required autoComplete="new-password"
            minLength={8} maxLength={64} placeholder="8–64 位，包含字母和数字" /></label>
          <label>确认新密码<input name="confirm" required type="password" autoComplete="new-password" maxLength={64} /></label>
          <small>修改成功后，其他设备需要重新登录。</small>
        </>}
        {publishing && <>
          <div className="ly-switch" role="group" aria-label="发布类型">
            <button type="button" disabled={cropping} aria-pressed={!discussion} onClick={() => { setDiscussion(false); setError('') }}><Music2 />推歌</button>
            <button type="button" disabled={cropping} aria-pressed={discussion} onClick={() => { setDiscussion(true); setError('') }}><MessageCircle />帖子</button>
          </div>
          {[false, true].map(kind => <PostDraft key={String(kind)} discussion={kind} active={kind === discussion}
            cropping={cropping} setCropping={setCropping} />)}
        </>}
        {typeof panel === 'object' && <label>举报原因<textarea name="reason" required minLength={2} maxLength={200}
          rows={4} placeholder="请简要说明问题，2–200 字。" /></label>}
        {panel === 'titles' && me && <>
          {!me.titles.length && <p>还未解锁头衔。参与推歌，周榜或月榜前三名会获得专属头衔。</p>}
          {me.titles.map(t => <button className="ly-title-option" type="button" key={t.id}
            aria-pressed={me.current_title?.id === t.id} onClick={() => wear(t.id)}>
            <Badge title={t} /><small>{t.description}</small>
            {me.current_title?.id === t.id ? <Check /> : '佩戴'}
          </button>)}
          {me.current_title && <button type="button" className="btn secondary" onClick={() => wear(null)}>卸下头衔</button>}
        </>}
        {error && <p className="ly-error" role="alert">{error}</p>}
        {panel !== 'titles' && <button className="btn solid" disabled={cropping || (isRegister && !captcha)}>
          {busy ? '正在提交…' : panel === 'login' ? '登录' : isRegister ? '注册并登录' : publishing ? heading : panel === 'password' ? '确认修改' : '提交举报'}
          <ArrowRight />
        </button>}
        {isAuth && <button type="button" className="text-link" onClick={() => open(isRegister ? 'login' : 'register')}>
          {isRegister ? '已有账号，去登录' : '还没有账号？注册加入'}
        </button>}
      </fieldset>
    </form>
  </Dialog>
}

function usePages<T extends { id: number }>(url: string, collection: 'posts' | 'comments') {
  const { api } = usePlaza()
  const [items, setItems] = useState<T[]>([])
  const [page, setPage] = useState(0)
  const [more, setMore] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const request = useRef<AbortController | null>(null)
  const load = useCallback(async (next: number) => {
    request.current?.abort()
    const ctrl = new AbortController()
    request.current = ctrl
    setLoading(true)
    setError('')
    try {
      const path = url + (url.includes('?') ? '&' : '?') + 'limit=20&page=' + next
      const data = await api<{ posts?: T[]; comments?: T[]; has_more: boolean }>(path, { signal: ctrl.signal })
      if (ctrl.signal.aborted) return
      const records = data[collection] ?? []
      setItems(old => {
        const merged = new Map((next === 1 ? [] : old).map(item => [item.id, item]))
        for (const item of records) merged.set(item.id, item)
        return Array.from(merged.values())
      })
      setMore(data.has_more)
      setPage(next)
    } catch (e) {
      if (!ctrl.signal.aborted) setError(message(e))
    } finally {
      if (!ctrl.signal.aborted) setLoading(false)
    }
  }, [api, collection, url])
  useEffect(() => {
    void load(1)
    return () => request.current?.abort()
  }, [load])
  const pager = <>
    {error && <p role="alert" className="ly-error">{error}</p>}
    {(more || error || loading) && <button className="ly-more" disabled={loading} onClick={() => load(page + 1)}>
      {loading ? '正在加载…' : error ? '重新加载' : collection === 'posts' ? '加载更多' : '加载更多评论'}
      {error ? <RefreshCw /> : <ChevronDown />}
    </button>}
  </>
  return { items, setItems, pager, loading, error, reload: () => load(1) }
}

function Actions({ kind, id, author, removed }: {
  kind: Target['target_type']; id: number; author: Author; removed: () => void
}) {
  const { api, me, open, notify } = usePlaza()
  const [pending, setPending] = useState(false)
  const own = me?.user.id === author.id
  const label = kind === 'post' ? '帖子' : '评论'
  async function remove() {
    if (pending || !window.confirm('确定删除这条' + label + '吗？删除后无法恢复。')) return
    setPending(true)
    try {
      await api('/' + kind + 's/' + id, { method: 'DELETE' })
      removed()
      notify(label + '已删除。')
    } catch (e) { notify(message(e)) } finally { setPending(false) }
  }
  return <>
    {!own && <button onClick={() => open({ target_id: id, target_type: kind })} aria-label={'举报' + label}><Flag />举报</button>}
    {(own || me?.user.is_admin) && <button className="ly-danger" aria-label={'删除' + label} disabled={pending} onClick={remove}><Trash2 />删除</button>}
  </>
}

function Comments({ id, changeCount }: { id: number; changeCount: (delta: number) => void }) {
  const { me, api, open, refresh } = usePlaza()
  const url = '/posts/' + id + '/comments'
  const { items, setItems, loading, error, pager, reload } = usePages<Reply>(url, 'comments')
  const [text, setText] = useState('')
  const [sending, setSending] = useState(false)
  const [issue, setIssue] = useState('')
  async function send(event: FormEvent) {
    event.preventDefault()
    if (!me || sending) return
    if (text.trim().length < 2) return setIssue('请至少写两个字。')
    setSending(true)
    setIssue('')
    const content = text.trim()
    try {
      const result = await api<{ id: number }>(url, { body: { content } })
      setItems(list => [...list, { id: result.id, content, author: me.user, created_at: Date.now() / 1000 }])
      setText('')
      changeCount(1)
      refresh()
    } catch (e) { setIssue(message(e)) } finally { setSending(false) }
  }
  return <section className="ly-comments" id={'replies-' + id} aria-label="评论区">
    {me ? <form onSubmit={send}>
      <textarea placeholder="聊聊你的听感，2–400 字" aria-label="评论内容" value={text}
        onChange={e => setText(e.target.value)} maxLength={400} rows={2} required disabled={sending} />
      <button className="btn secondary" disabled={sending || loading || !text.trim()}><Send />{sending ? '发送中' : '发表评论'}</button>
    </form> : <button className="text-link" onClick={() => open('login')}>登录后参与讨论 <ArrowRight /></button>}
    {issue && <p role="alert" className="ly-error">{issue}</p>}
    {!items.length && !loading && !error && <p>还没有评论，来分享你的听感吧。</p>}
    {[...items].sort((a, b) => a.id - b.id).map(r => <div className="ly-reply" key={r.id}>
      <Identity author={r.author} compact />
      <p>{r.content}</p>
      <div className="ly-actions"><small>{date(r.created_at)}</small>
        <Actions kind="comment" id={r.id} author={r.author} removed={() => {
          setItems(list => list.filter(item => item.id !== r.id))
          changeCount(-1)
          refresh()
          void reload()
        }} />
      </div>
    </div>)}
    {pager}
  </section>
}

const listeningSites = new Map([
  ['网易云音乐', 'https://music.163.com/#/search/m/?s='],
  ['QQ音乐', 'https://y.qq.com/n/ryqq/search?w='],
  ['酷狗音乐', 'https://www.kugou.com/yy/html/search.html#searchType=song&searchKeyWord='],
  ['Spotify', 'https://open.spotify.com/search/'],
  ['Apple Music', 'https://music.apple.com/search?term='],
])

function ListenLink({ post, compact }: { post: Pick<Song, 'song_title' | 'artist' | 'platform'>; compact?: boolean }) {
  const platform = post.platform && listeningSites.has(post.platform) ? post.platform : '网易云音乐'
  const query = [post.song_title, post.artist].filter(Boolean).join(' ')
  const label = '在' + platform + '搜索「' + query + '」（新标签页）'
  return <a className={compact ? 'ly-external' : 'ly-listen'} target="_blank" rel="noopener noreferrer" title={label} aria-label={label}
    href={listeningSites.get(platform)! + encodeURIComponent(query)}>
    {compact ? <>{platform}收听 <ArrowRight aria-hidden="true" /></> : <>
      <Play fill="currentColor" aria-hidden="true" />
      <span>一键收听{platform !== post.platform && <small>网易云搜索</small>}</span>
    </>}
  </a>
}

function validCover(src?: string) {
  return src && /^\/app\/api\/community\/cover\/[1-9]\d*\?v=\d+$/.test(src) ? src : ''
}

function SongCover({ post }: { post: Pick<Song, 'id' | 'song_title' | 'cover_url'> }) {
  const [failed, setFailed] = useState('')
  const src = validCover(post.cover_url)
  if (src !== failed && src.startsWith(base + '/cover/' + post.id + '?v=')) {
    return <img className="ly-cover" src={src} alt={post.song_title + ' 封面'} width={68} height={68}
      loading="lazy" decoding="async" referrerPolicy="no-referrer" onError={() => setFailed(src)} />
  }
  return <div className="ly-disc" data-hue={post.id % 4} aria-hidden="true"><Music2 /></div>
}

type CardProps = {
  post: Post; remove: () => void
  onLike: (like: Pick<Post, 'liked' | 'like_count'>) => void; filter: (tag: string) => void
}

function DiscussionCard(props: CardProps) {
  const { post } = props
  const image = validCover(post.image_url || post.cover_url)
  const title = post.title || post.song_title
  return <PostCard {...props}>
    <div className="ly-meta ly-topic-title">
      {post.pinned && <span className="ly-pinned"><Pin />置顶</span>}
      <h3>{title}</h3>
    </div>
    <p className="ly-reason">{post.content || post.comment}</p>
    {image && <a className="ly-photo" href={image} target="_blank" rel="noopener noreferrer" aria-label="在新标签页查看大图">
      <img src={image} alt={title + ' 的配图'} loading="lazy" decoding="async" />
    </a>}
  </PostCard>
}

function SongCard({ rank, playlist, ...props }: CardProps & { rank?: number; playlist?: Playlist }) {
  const { post } = props
  return <PostCard {...props}>
    <div className="ly-song">
      <SongCover post={post} />
      <div className="ly-song-info">
        <div className="ly-meta">
          {rank && <b className="ly-place" data-rank={rank}>#{rank}</b>}
          {post.pinned && <span className="ly-pinned"><Pin />置顶</span>}
          <h3>{post.song_title}</h3>
          <span className="ly-platform">{post.platform}</span>
        </div>
        {(post.artist || post.album) && <p>{[post.artist, post.album].filter(Boolean).join(' · ')}</p>}
      </div>
      <div className="ly-song-actions">
        {playlist && <PlaySong song={post} playlist={playlist} />}
        <ListenLink post={post} compact={!!playlist} />
      </div>
    </div>
    {post.lyric_quote && <blockquote><Quote aria-hidden="true" /><span>{post.lyric_quote}</span></blockquote>}
    <p className="ly-reason">{post.comment}</p>
  </PostCard>
}

function PostCard({ post, remove, onLike, filter, children }: CardProps & { children: ReactNode }) {
  const { me, api, open, notify } = usePlaza()
  const [expanded, setExpanded] = useState(false)
  const [pending, setPending] = useState(false)
  const [comments, setComments] = useState(post.comment_count)
  useEffect(() => setComments(post.comment_count), [post.comment_count])
  async function like() {
    if (pending) return
    if (!me) return open('login')
    if (post.author.id === me.user.id) return notify(post.post_type === 'discussion' ? '不能给自己的帖子点赞。' : '不能给自己的推歌点赞，去听听其他乐友的推荐吧。')
    setPending(true)
    try {
      onLike(await api<Pick<Post, 'liked' | 'like_count'>>('/posts/' + post.id + '/like', { body: {} }))
    } catch (e) { notify(message(e)) } finally { setPending(false) }
  }
  return <article className="glass ly-post">
    <div className="ly-meta">
      <Identity author={post.author} />
      <small>{sources[post.source_client]} · <time dateTime={new Date(post.created_at * 1000).toISOString()}>{date(post.created_at)}</time></small>
    </div>
    {children}
    {!!post.tags.length && <div className="ly-post-tags">{post.tags.map(tag =>
      <button key={tag} onClick={() => filter(tag)}>#{tag}</button>)}</div>}
    <div className="ly-actions">
      <button aria-label={post.liked ? '取消点赞' : '点赞'} aria-pressed={post.liked} disabled={pending} onClick={like}>
        <Heart fill={post.liked ? 'currentColor' : 'none'} />{post.like_count}
      </button>
      <button aria-expanded={expanded} aria-controls={expanded ? 'replies-' + post.id : undefined}
        onClick={() => setExpanded(!expanded)}><MessageCircle />{expanded ? '收起评论' : '评论'} {comments}</button>
      <span className="ly-spacer" />
      <Actions kind="post" id={post.id} author={post.author} removed={remove} />
    </div>
    {expanded && <Comments id={post.id} changeCount={delta => setComments(n => Math.max(0, n + delta))} />}
  </article>
}

type Filters = { q: string; tag: string; filter: (tag: string) => void }
function Empty({ children }: { children: ReactNode }) {
  return <div className="glass ly-empty"><AudioLines /><p>{children}</p></div>
}

function Feed({ tab, sort, q, tag, filter }: Filters & { tab: Tab; sort: 'latest' | 'hot' }) {
  const { refresh } = usePlaza()
  const discussion = tab === 'discussion'
  const Card = discussion ? DiscussionCard : SongCard
  const query = new URLSearchParams({ tab: discussion ? sort : tab, q, tag })
  if (discussion) query.set('post_type', 'discussion')
  const { items, setItems, loading, error, pager, reload } = usePages<Post>('/posts?' + query, 'posts')
  return <div className="ly-stack">
    {items.map(post => <Card key={post.id} post={post} filter={filter}
      remove={() => {
        setItems(old => old.filter(p => p.id !== post.id))
        refresh()
        void reload()
      }}
      onLike={({ liked, like_count }) => setItems(old => old.map(p => p.id === post.id ? { ...p, liked, like_count } : p))}
    />)}
    {!loading && !items.length && !error && <Empty>{q || tag ? '暂无匹配结果，换个关键词或标签试试。' : discussion ? '还没有帖子，来发起第一个话题吧。' : '广场还在等第一首歌。分享一首最近循环的好歌吧。'}</Empty>}
    {pager}
  </div>
}

function Honors({ board, week }: { board: Board; week: boolean }) {
  return <>
    <section className="glass ly-side">
      <h3><Trophy />推荐者荣耀榜 <small>Top 10</small></h3>
      <p>按{board.playlist?.frozen ? '该期' : week ? '本周' : '本月'}发布的推歌累计获赞排序</p>
      {!board.top_recommenders.length && <p>第一份赞还在路上。</p>}
      <ol>{board.top_recommenders.map(entry =>
        <li key={entry.author.id}>
          <b className="ly-place" data-rank={entry.rank}>{entry.rank}</b>
          <div><Identity author={entry.author} compact />
            <div className="ly-best-song">
              <SongCover post={entry.best_post} />
              <small>{entry.best_post.song_title}{entry.best_post.artist && ' / ' + entry.best_post.artist}</small>
            </div>
            <div className="ly-best-links">
              {board.playlist && <PlaySong song={entry.best_post} playlist={board.playlist} />}
              <ListenLink post={entry.best_post} compact />
            </div>
          </div>
          <span>{entry.like_count} 赞</span>
        </li>)}</ol>
    </section>
    <section className="glass ly-side">
      <h3><Crown />上期获奖名单与头衔</h3>
      {!board.last_winners.length && <p>上期暂无获奖记录。</p>}
      <ol>{board.last_winners.map(entry =>
        <li key={entry.rank}>
          <b className="ly-place" data-rank={entry.rank}>{entry.rank}</b>
          <div><Identity author={entry.author} compact award={entry.title} /></div>
          <span>{entry.like_count} 赞</span>
        </li>)}</ol>
    </section>
  </>
}

function ProfileCard() {
  const { me, ready, open, logout, refresh, api, notify, updateProfile } = usePlaza()
  const picker = useRef<HTMLInputElement>(null)
  const [saving, setSaving] = useState(false)
  const choose = () => { if (!saving) picker.current?.click() }
  async function changeAvatar(file?: File) {
    if (saving || !me) return
    setSaving(true)
    try {
      const options: Options = file ? { body: { image_b64: (await prepareImage(file, 128)).split(',')[1] } } : { method: 'DELETE' }
      updateProfile(await api<Profile>('/me/avatar', options))
      notify(file ? '头像已更新' : '已恢复默认头像')
    } catch (error) { notify(message(error)) }
    finally { setSaving(false) }
  }
  async function read() {
    try { await api('/me/read', { body: {} }); refresh() } catch (e) { notify(message(e)) }
  }
  if (!ready) return <div className="glass ly-side"><p>正在读取个人名片…</p></div>
  if (!me) return <section className="glass ly-side ly-profile">
    <h3><Disc3 />欢迎来到乐友广场</h3>
    <p>登录后就能推歌、点赞、参与讨论，解锁专属头衔。</p>
    <div className="ly-inline">
      <button className="btn solid" onClick={() => open('login')}>登录</button>
      <button className="btn secondary" onClick={() => open('register')}>注册账号</button>
    </div>
  </section>
  return <section className="glass ly-side ly-profile">
    <Identity author={me.user} pick={choose} />
    <input ref={picker} type="file" hidden accept="image/png,image/jpeg,image/webp" onChange={event => {
      const file = event.target.files?.[0]
      event.target.value = ''
      if (file) void changeAvatar(file)
    }} />
    <div className="ly-account">
      <button disabled={saving} onClick={choose}>{saving ? '处理中…' : '更换头像'}</button>
      {me.user.avatar_url && <button disabled={saving} onClick={() => changeAvatar()}>恢复默认</button>}
    </div>
    <small>@{me.user.username}</small>
    {me.user.muted_until * 1000 > Date.now() && <p>禁言至 {date(me.user.muted_until)}</p>}
    <div className="ly-stats">
      <span><b>{me.stats.posts}</b>推歌</span><span><b>{me.stats.likes}</b>获赞</span><span><b>{me.stats.comments}</b>评论</span>
    </div>
    <div className="ly-account">
      <button onClick={() => open('titles')}><Award />我的头衔 · {me.titles.length}</button>
      <button onClick={() => open('password')}><KeyRound />改密</button>
      <button onClick={logout}><LogOut />退出</button>
      {me.unread > 0 && <button onClick={read}><Check />{me.unread} 条新互动 · 标为已读</button>}
    </div>
  </section>
}

const modes = ['顺序连播', '列表循环', '随机播放'] as const
const modeIcons = [ListMusic, Repeat, Shuffle]
type Playback = { list: Playlist; index: number; playing: boolean }

function usePlayer(notify: (message: string) => void) {
  const audio = useRef<HTMLAudioElement>(null)
  const [current, setCurrent] = useState<Playback | null>(null)
  // Native events can arrive before React has committed the next render.
  const live = useRef<Playback | null>(null)
  const ticket = useRef(0)
  const failed = useRef(new Set<number>())
  const [mode, setMode] = useState(0)
  const modeRef = useRef(0)
  const track = current?.list.tracks[current.index]

  function update(next: Playback | null) {
    live.current = next
    setCurrent(next)
  }
  function changeMode() {
    modeRef.current = (modeRef.current + 1) % modes.length
    setMode(modeRef.current)
    notify('播放模式已切换为' + modes[modeRef.current])
  }
  function pause() {
    const state = live.current
    if (!state?.playing) return
    ticket.current++
    update({ ...state, playing: false })
    audio.current?.pause()
  }
  function close() {
    ticket.current++
    failed.current.clear()
    update(null)
    const el = audio.current!
    el.pause()
    el.removeAttribute('src')
    el.load()
  }
  function advance(direction: number, reason: 'manual' | 'ended' | 'error') {
    const state = live.current
    if (!state) return
    const { list, index } = state
    const count = list.tracks.length
    const bad = failed.current
    if (reason === 'error') {
      if (!state.playing || bad.has(index)) return
      bad.add(index)
      if (bad.size >= count) {
        pause()
        notify('整张歌单暂时没有可用音源，可在队列中前往原平台收听。')
        return
      }
      notify('已跳过暂无在线音源的《' + list.tracks[index].song_title + '》（可点原平台收听）')
    } else {
      bad.clear()
    }
    let next = index + direction
    if (modeRef.current === 2) {
      const choices = list.tracks.map((_, i) => i).filter(i => i !== index && !bad.has(i))
      next = choices.length ? choices[Math.floor(Math.random() * choices.length)] : index
    } else {
      for (let i = 0; i < count; i++, next += direction) {
        if (next >= count && modeRef.current === 0 && reason !== 'manual') {
          pause()
          return
        }
        next = (next + count) % count
        if (!bad.has(next)) break
      }
    }
    play(list, next, reason === 'error')
  }
  function attempt(el: HTMLAudioElement) {
    const id = ++ticket.current
    void el.play().catch(error => {
      if (id !== ticket.current || !live.current?.playing) return
      if (error.name === 'NotAllowedError') {
        pause()
        notify('浏览器已暂停自动播放，请点击底部播放键继续。')
      } else if (error.name !== 'AbortError') {
        advance(1, 'error')
      }
    })
  }
  function play(list: Playlist, index = 0, skipping = false) {
    const item = list.tracks[index]
    const el = audio.current
    if (!item || !el) return
    if (!skipping) failed.current.clear()
    update({ list, index, playing: true })
    const id = ++ticket.current
    el.pause()
    if (!Number.isSafeInteger(item.post_id) || item.post_id < 1 ||
        item.audio_url !== base + '/posts/' + item.post_id + '?audio=1') {
      el.removeAttribute('src')
      el.load()
      queueMicrotask(() => { if (id === ticket.current) advance(1, 'error') })
      return
    }
    el.src = item.audio_url
    attempt(el)
  }
  function resume() {
    const state = live.current
    const el = audio.current
    if (!state || state.playing || !el) return
    if (el.ended) return play(state.list, state.index === state.list.tracks.length - 1 ? 0 : state.index)
    if (el.error || !el.hasAttribute('src') || failed.current.has(state.index)) return play(state.list, state.index)
    update({ ...state, playing: true })
    attempt(el)
  }
  function toggle() { if (live.current?.playing) pause(); else resume() }
  function onError() {
    if (audio.current?.error) advance(1, 'error')
  }
  function onEnded() {
    if (audio.current?.ended && live.current?.playing) advance(1, 'ended')
  }
  function onPause() {
    const el = audio.current
    if (el?.paused && !el.error && !el.ended && el.readyState >= 2) pause()
  }

  useEffect(() => {
    const el = audio.current!
    return () => {
      ticket.current++
      el.pause()
      el.removeAttribute('src')
      el.load()
    }
  }, [])
  useEffect(() => {
    if (!('mediaSession' in navigator) || !track) return
    const session = navigator.mediaSession
    const cover = validCover(track.cover_url)
    if (typeof MediaMetadata !== 'undefined') {
      session.metadata = new MediaMetadata({
        title: track.song_title, artist: track.artist, album: track.album || current?.list.title,
        artwork: cover ? [{ src: new URL(cover, location.origin).href }] : [],
      })
    }
    const handlers: [MediaSessionAction, () => void][] = [
      ['play', resume], ['pause', pause], ['previoustrack', () => advance(-1, 'manual')],
      ['nexttrack', () => advance(1, 'manual')],
    ]
    for (const [name, handler] of handlers) {
      try { session.setActionHandler(name, handler) } catch { /* optional hardware key */ }
    }
    return () => {
      for (const [name] of handlers) {
        try { session.setActionHandler(name, null) } catch { /* unsupported key */ }
      }
      session.metadata = null
      session.playbackState = 'none'
    }
  }, [track])
  useEffect(() => {
    if ('mediaSession' in navigator && current) navigator.mediaSession.playbackState = current.playing ? 'playing' : 'paused'
  }, [current])
  return { current, track, audio, play, close, advance, toggle, mode, changeMode, onEnded, onError, onPause }
}

function clockText(time: number) {
  const value = Math.floor(Number.isFinite(time) ? time : 0)
  return String(Math.floor(value / 60)).padStart(2, '0') + ':' + String(value % 60).padStart(2, '0')
}

// Keep timeupdate renders local to the slider, away from the feed and comments.
function Timeline({ audio }: { audio: HTMLAudioElement }) {
  const [time, setTime] = useState(0)
  const [duration, setDuration] = useState(0)
  useEffect(() => {
    const sync = () => {
      setTime(audio.currentTime)
      setDuration(Number.isFinite(audio.duration) ? audio.duration : 0)
    }
    sync()
    const events = ['timeupdate', 'durationchange', 'loadedmetadata', 'emptied']
    for (const event of events) audio.addEventListener(event, sync)
    return () => { for (const event of events) audio.removeEventListener(event, sync) }
  }, [audio])
  return <div className="ly-timeline">
    <span>{clockText(time)}</span>
    <input type="range" min={0} max={duration || 1} step={0.1} value={Math.min(time, duration)}
      disabled={!duration} aria-label="播放进度" aria-valuetext={clockText(time) + ' / ' + clockText(duration)}
      onChange={event => { audio.currentTime = event.currentTarget.valueAsNumber; setTime(audio.currentTime) }} />
    <span>{clockText(duration)}</span>
  </div>
}

function PlayerDock() {
  const { player } = usePlaza()
  const { audio, track, current, play, close, advance, toggle, mode, changeMode, onError, onPause, onEnded } = player
  const [expanded, setExpanded] = useState(false)
  const queueButton = useRef<HTMLButtonElement>(null)
  const ModeIcon = modeIcons[mode]
  return <>
    <audio ref={audio} preload="none" onEnded={onEnded} onError={onError} onPause={onPause} />
    {current && track && <section className="ly-dock" aria-label="歌单播放器" onKeyDown={e => {
      if (e.key === 'Escape' && expanded) { setExpanded(false); queueButton.current?.focus() }
    }}>
      <div className="ly-now">
        <SongCover post={{ ...track, id: track.post_id }} />
        <div aria-live="polite">
          <strong title={track.song_title}>{track.song_title}</strong>
          <small><span>在线试听</span>{track.artist || track.platform}</small>
        </div>
      </div>
      <div className="ly-transport">
        <button aria-label="上一首" onClick={() => advance(-1, 'manual')}><SkipBack /></button>
        <button className="ly-play" aria-label={current.playing ? '暂停' : '播放'} onClick={toggle}>
          {current.playing ? <Pause fill="currentColor" /> : <Play fill="currentColor" />}
        </button>
        <button aria-label="下一首" onClick={() => advance(1, 'manual')}><SkipForward /></button>
      </div>
      {audio.current && <Timeline audio={audio.current} />}
      <div className="ly-options">
        <button title={modes[mode]} aria-label={'切换播放模式，当前' + modes[mode]} onClick={changeMode}>
          <ModeIcon /><span>{modes[mode]}</span>
        </button>
        <button ref={queueButton} aria-label="播放队列" title="播放队列" aria-expanded={expanded}
          aria-controls={expanded ? 'ly-queue' : undefined} onClick={() => setExpanded(v => !v)}>
          <ListMusic />{current.index + 1}/{current.list.tracks.length}
        </button>
        <button aria-label="关闭播放器" onClick={() => { setExpanded(false); close() }}><X /></button>
      </div>
      {expanded && <section id="ly-queue" className="ly-queue" aria-label="播放队列">
        <div><strong>{current.list.title}</strong>
          <button aria-label="收起队列" onClick={() => { setExpanded(false); queueButton.current?.focus() }}><ChevronDown /></button>
        </div>
        <ol>{current.list.tracks.map((item, i) => <li key={item.post_id}>
          <button aria-current={i === current.index ? 'true' : undefined} onClick={() => play(current.list, i)}>
            {i === current.index ? <AudioLines /> : <b>{i + 1}</b>}
            <span>{item.song_title}<small>{item.artist}</small></span>
          </button>
          <ListenLink post={item} compact />
        </li>)}</ol>
      </section>}
    </section>}
  </>
}

function PlaySong({ song, playlist }: { song: Song; playlist: Playlist }) {
  const { player } = usePlaza()
  const active = player.current?.list.id === playlist.id && player.track?.post_id === song.id
  function select() {
    if (active) return player.toggle()
    const index = playlist.tracks.findIndex(t => t.post_id === song.id)
    if (index >= 0) return player.play(playlist, index)
    // A representative post can fall outside the top 20 or be a duplicate.
    const extra = { ...song, post_id: song.id, album: '', author_name: '', audio_url: base + '/posts/' + song.id + '?audio=1' }
    const tracks = [extra, ...playlist.tracks.filter(t => t.song_title !== song.song_title || t.artist !== song.artist)]
    player.play({ ...playlist, track_count: tracks.length, tracks })
  }
  const playing = active && player.current?.playing
  return <button className="ly-track-play" onClick={select} aria-label={(playing ? '暂停' : '播放') + song.song_title}>
    {playing ? <Pause /> : <Play />}{playing ? '暂停' : '播放'}
  </button>
}

function boardPath(period: Playlist['period'], archive?: string, format?: 'm3u') {
  const params = new URLSearchParams({ period })
  if (archive) params.set('archive', archive)
  if (format) params.set('format', format)
  return '/leaderboard?' + params.toString()
}

function ArchivePicker({ board, select }: { board: Board; select: (archive: string) => void }) {
  if (!board.archives?.length) return null
  const selected = board.selected_archive || board.playlist?.archive_id || board.playlist?.id
  const active = board.archives.find(entry => entry.id === selected)
  return <label className="glass ly-archive-picker">
    <span><ListMusic />{board.period === 'week' ? '周榜' : '月榜'}期次</span>
    <select value={active?.is_current ? '' : active?.id || ''} onChange={event => select(event.target.value)}>
      {board.archives.map(entry => <option key={entry.id} value={entry.is_current ? '' : entry.id}>
        {entry.label} · {entry.is_current ? '本期' : '已归档'} · {entry.track_count} 首{entry.netease_playlist_id ? ' · 网易云已同步' : ''}
      </option>)}
    </select>
  </label>
}

function PlaylistCard({ list, archive }: { list: Playlist; archive?: string }) {
  const { player, notify } = usePlaza()
  const active = player.current?.list.id === list.id
  const playing = active && player.current?.playing
  async function copy() {
    try {
      await navigator.clipboard.writeText(list.tracks.map(t => (t.song_title + ' - ' + t.artist).replace(/[\r\n]+/g, ' ')).join('\n'))
      notify('歌单已复制，可在网易云或 QQ 音乐中用文字导入。')
    } catch { notify('无法访问剪贴板，请允许浏览器复制后重试。') }
  }
  return <section className="glass ly-playlist" aria-label={list.title}>
    <div className="ly-mosaic" aria-hidden="true">
      {[0, 1, 2, 3].map(i => {
        const src = validCover(list.covers[i])
        return <SongCover key={i} post={{ id: Number(src.split('/').pop()?.split('?')[0]) || i, cover_url: src, song_title: '' }} />
      })}
    </div>
    <div className="ly-list-info">
      <div className="ly-list-state">
        <small><Headphones />在线连播试听</small>
        <span>{list.frozen ? '已归档' : '本期进行中'}</span>
      </div>
      <h2>{list.title}</h2>
      <p>{list.track_count} 首曲目　·　累计 {list.total_likes} 赞</p>
    </div>
    <div className="ly-list-actions">
      <button className="btn solid" disabled={!list.tracks.length} onClick={() => active ? player.toggle() : player.play(list)}>
        {playing ? <Pause /> : <Play />}{playing ? '暂停' : active ? '继续播放' : '一键连播歌单'}
      </button>
      <button disabled={!list.tracks.length} onClick={copy}><Copy />复制歌单</button>
      {list.netease_playlist_id && /^[0-9]{1,20}$/.test(list.netease_playlist_id) &&
        <a className="ly-netease" href={'https://music.163.com/#/playlist?id=' + list.netease_playlist_id}
          target="_blank" rel="noopener noreferrer"><Music2 />网易云打开歌单</a>}
      <a href={base + boardPath(list.period, archive || list.archive_id, 'm3u')}
        download={list.title + '.m3u'}><Download />导出 .m3u</a>
    </div>
  </section>
}

function useBoard(period: 'week' | 'month' | null, archive: string, api: Api, refresh: () => void) {
  const [board, setBoard] = useState<Board | null>(null)
  const [error, setError] = useState('')
  const current = useRef<AbortController | null>(null)
  const load = useCallback(async () => {
    if (!period) return
    current.current?.abort()
    const ctrl = new AbortController()
    current.current = ctrl
    setError('')
    try {
      const data = await api<Board>(boardPath(period, archive), { signal: ctrl.signal })
      if (!ctrl.signal.aborted) {
        setBoard(data)
        // Reading a leaderboard may have just awarded a new title.
        refresh()
      }
    } catch (e) { if (!ctrl.signal.aborted) setError(message(e)) }
  }, [period, archive, api, refresh])
  useEffect(() => {
    setBoard(null)
    setError('')
    void load()
    return () => current.current?.abort()
  }, [load])
  return { board, setBoard, error, load }
}

function playlistLink() {
  const params = new URLSearchParams(location.hash.split('?')[1] || '')
  const target = params.get('playlist')
  const period: Playlist['period'] | null = target === 'week' || target === 'month' ? target : null
  return { period, autoplay: params.get('autoplay') === '1' } as const
}

function Square({ published }: { published: Tab | null }) {
  const { api, open, refresh, player } = usePlaza()
  const [link] = useState(playlistLink)
  const [tab, setTab] = useState<Tab>(published || link.period || 'latest')
  const [autoplay, setAutoplay] = useState(!published && link.autoplay ? link.period : null)
  const discussion = tab === 'discussion'
  const presets = discussion ? discussionTags : tags
  const [sort, setSort] = useState<'latest' | 'hot'>('latest')
  const [draft, setDraft] = useState('')
  const [q, setQuery] = useState('')
  const [tag, setTag] = useState('')
  const [revision, setRevision] = useState(0)
  const period = tab === 'week' || tab === 'month' ? tab : null
  const [archives, setArchives] = useState({ week: '', month: '' })
  const archive = period ? archives[period] : ''
  const { board: loaded, setBoard, error, load } = useBoard(period, archive, api, refresh)
  const board = loaded?.period === period ? loaded : null
  useEffect(() => {
    function followLink() {
      const target = playlistLink()
      if (!target.period) return
      setTab(target.period)
      setAutoplay(target.autoplay ? target.period : null)
      setTag(''); setQuery(''); setDraft('')
    }
    window.addEventListener('hashchange', followLink)
    return () => window.removeEventListener('hashchange', followLink)
  }, [])
  const pending = useRef(false)
  useEffect(() => {
    if (!autoplay) { pending.current = false; return }
    if (!pending.current && autoplay === period && board?.playlist) {
      pending.current = true
      setAutoplay(null)
      player.play(board.playlist)
    }
  }, [autoplay, period, board, player])
  const controls = useRef<HTMLDivElement>(null)
  const filter = (item: string) => {
    setTag(previous => previous === item ? '' : item)
    controls.current?.scrollIntoView({ block: 'start' })
  }
  const matches = (board?.top_posts || []).map((post, index) => ({ post, rank: index + 1 }))
    .filter(({ post }) => (!tag || post.tags.some(t => t.toLowerCase() === tag.toLowerCase())) &&
      [post.song_title, post.artist, post.album, post.comment, post.lyric_quote, ...post.tags]
        .join(' ').normalize('NFKC').toLowerCase().includes(q.normalize('NFKC').toLowerCase()))
  useEffect(() => {
    if (published || link.period) controls.current?.scrollIntoView({ block: 'start' })
  }, [published, link])

  return <>
    <section className="ly-hero">
      <div>
        <div className="ly-kicker"><AudioLines /> WUXIANLYRIC　/　MUSIC COMMUNITY</div>
        <h1>乐友广场</h1>
        <p>今天循环的那首歌，也许正是别人想听的。</p>
      </div>
      <div className="ly-art" aria-hidden="true"><i /><i /><i /><div className="ly-vinyl"><Music2 /></div></div>
      <div className="ly-publish">
        <button className={'btn ' + (discussion ? 'secondary' : 'solid')} onClick={() => open('publish')}><PenLine />发布推歌</button>
        <button className={'btn ' + (discussion ? 'solid' : 'secondary')} onClick={() => open('discussion')}><MessageCircle />发布帖子</button>
      </div>
    </section>
    <div className="ly-layout">
      <aside className="ly-account-box"><ProfileCard /></aside>
      <div className="ly-stream ly-stack">
        <div ref={controls} className="glass ly-tools">
          <div className="ly-tabs" role="group" aria-label="广场栏目">{tabs.map(([value, label, Icon]) =>
            <button key={value} aria-pressed={tab === value} onClick={() => {
              if (tab === value) {
                if (period) void load()
                else setRevision(i => i + 1)
              } else {
                setAutoplay(null)
                if (discussion || value === 'discussion') { setTag(''); setQuery(''); setDraft('') }
                setTab(value)
              }
            }}><Icon />{label}</button>)}</div>
          {discussion && <div className="ly-switch" role="group" aria-label="帖子排序">
            <button aria-pressed={sort === 'latest'} onClick={() => setSort('latest')}>最新</button>
            <button aria-pressed={sort === 'hot'} onClick={() => setSort('hot')}>热门</button>
          </div>}
          <form className="ly-search" role="search" onSubmit={e => { e.preventDefault(); setQuery(draft.trim()) }}>
            <Search /><input type="search" placeholder={discussion ? '搜帖子标题、正文或标签' : period ? '在本期 Top 20 内搜索' : '搜歌名、歌手、专辑或推荐理由'}
              value={draft} onChange={e => { setDraft(e.target.value); if (!e.target.value) setQuery('') }}
              aria-label={discussion ? '搜索帖子' : '搜索推歌'} maxLength={100} />
            <button>搜索</button>
          </form>
          <div className="ly-tags" role="group" aria-label="按标签筛选">
            <button aria-pressed={!tag} onClick={() => setTag('')}>全部</button>
            {Array.from(new Set(tag ? [...presets, tag] : presets)).map(item =>
              <button aria-pressed={item === tag} key={item} onClick={() => setTag(tag === item ? '' : item)}>#{item}</button>)}
          </div>
          {(q || tag) && <button className="ly-clear" onClick={() => { setTag(''); setQuery(''); setDraft('') }}>
            <X />清除筛选 {q && '· ' + q}
          </button>}
        </div>
        {period ? <>
          {board && <ArchivePicker board={board} select={id => {
            setAutoplay(null)
            setArchives(previous => ({ ...previous, [period]: id }))
          }} />}
          {board?.playlist && <PlaylistCard list={board.playlist} archive={board.selected_archive || board.playlist.archive_id || archive} />}
          <div className="ly-board-head"><Trophy /><h2>{board?.playlist?.frozen ? '该期' : period === 'week' ? '本周' : '本月'}最受欢迎推歌</h2><span>Top 20</span>
            {board && <button className="ly-jump" onClick={() => document.getElementById('ly-honors')?.focus()}>
              荣耀榜<ChevronDown />
            </button>}
          </div>
          {error && <button className="ly-more" onClick={load}><RefreshCw />{error} 点击重试</button>}
          {error && archive && <button className="ly-more" onClick={() => setArchives(previous => ({ ...previous, [period]: '' }))}>返回本期</button>}
          {!board && !error && <Empty>正在读取榜单…</Empty>}
          {board && !matches.length && <Empty>{q || tag ? '本期 Top 20 中没有符合筛选的歌曲。' : '还没有上榜歌曲，来推荐第一首吧。'}</Empty>}
          {matches.map(({ post, rank }) => <SongCard key={post.id} post={post} rank={rank} playlist={board?.playlist} filter={filter}
            remove={() => {
              setBoard(b => b && { ...b, top_posts: b.top_posts.filter(p => p.id !== post.id) })
              void load()
            }}
            onLike={({ liked, like_count }) => {
              setBoard(b => b && { ...b, top_posts: b.top_posts.map(p => p.id === post.id ? { ...p, liked, like_count } : p) })
              void load()
            }} />)}
        </> : <Feed key={JSON.stringify([tab, sort, q, tag, revision])} tab={tab} sort={sort} q={q} tag={tag} filter={filter} />}
      </div>
      <aside className="ly-aside ly-stack" id="ly-honors" tabIndex={-1}>
        {period && board && <Honors board={board} week={period === 'week'} />}
        <section className="glass ly-side ly-rules">
          <h3><Award />头衔怎么获得？</h3>
          <p>每周一、每月 1 日东八区 00:00 自动结算。按本期推歌累计获赞数，前三名获得专属头衔。</p>
          <div><b>周榜</b><span>👑 本周首席荐曲官<br />✨ 周榜人气推手</span></div>
          <div><b>月榜</b><span>🏆 月度殿堂荐曲师<br />🌟 月榜星辉推手</span></div>
          <small>每榜第一名获得首个头衔，第二、三名获得第二个头衔。可在「我的头衔」切换佩戴。</small>
        </section>
      </aside>
    </div>
  </>
}

export default function Community() {
  const [token, setToken] = useState(readToken)
  const activeToken = useRef(token)
  const [me, setMe] = useState<Profile | null>(null)
  const [ready, setReady] = useState(!token)
  const [panel, setPanel] = useState<Panel | null>(null)
  const [published, setPublished] = useState<{ count: number; tab: Tab | null }>({ count: 0, tab: null })
  const [toast, setToast] = useState('')
  const intent = useRef<Panel | null>(null)
  const requests = useRef(new Set<AbortController>())
  const toastTimer = useRef<number | undefined>(undefined)
  const profileRequest = useRef<AbortController | null>(null)
  const notify = useCallback((text: string) => {
    clearTimeout(toastTimer.current)
    setToast(text)
    toastTimer.current = window.setTimeout(() => setToast(''), 3800)
  }, [])
  const player = usePlayer(notify)
  const session = useCallback((value: string, profile: Profile | null = null, sync = true) => {
    profileRequest.current?.abort()
    activeToken.current = value
    setToken(value)
    setMe(profile)
    setReady(!value || !!profile)
    if (sync) {
      try {
        if (value) localStorage.setItem(tokenKey, value)
        else localStorage.removeItem(tokenKey)
      } catch { notify('浏览器未开放本地存储，登录状态仅在本页有效。') }
    }
  }, [notify])
  useEffect(() => {
    function changed(event: StorageEvent) {
      if (event.key !== tokenKey && event.key !== null) return
      intent.current = null
      setPanel(null)
      session(readToken(), null, false)
    }
    window.addEventListener('storage', changed)
    return () => {
      window.removeEventListener('storage', changed)
      clearTimeout(toastTimer.current)
      requests.current.forEach(ctrl => ctrl.abort())
      profileRequest.current?.abort()
    }
  }, [session])

  const api = useCallback(async <T,>(path: string, options: Options = {}): Promise<T> => {
    const { body, method, signal, anonymous } = options
    const headers: Record<string, string> = {}
    if (token && !anonymous) headers.Authorization = 'Bearer ' + token
    if (body) headers['Content-Type'] = 'application/json; charset=utf-8'
    const controller = new AbortController()
    requests.current.add(controller)
    const abort = () => controller.abort()
    signal?.addEventListener('abort', abort, { once: true })
    const timeout = window.setTimeout(abort, 15000)
    try {
      const response = await fetch(base + path, {
        method: method ?? (body ? 'POST' : 'GET'), signal: controller.signal, headers,
        body: body ? JSON.stringify(body) : undefined, redirect: 'error', cache: 'no-store', credentials: 'omit',
      })
      const data = await response.json()
      if (activeToken.current !== token) throw new Error('登录状态已变化，请重试。')
      if (!response.ok || data?.ok !== true) {
        if (response.status === 401 && token && !anonymous) {
          session('')
          setPanel(null)
          notify('登录状态已过期，请重新登录。')
        }
        throw new Error(typeof data?.error === 'string' ? data.error : '请求未成功，请稍后重试。')
      }
      return data as T
    } catch (e) {
      if (controller.signal.aborted) throw new Error('请求已取消或超时，请刷新确认后再试。')
      if (e instanceof TypeError || e instanceof SyntaxError) throw new Error('暂时无法连接乐友广场，请稍后重试。')
      throw e
    } finally {
      requests.current.delete(controller)
      clearTimeout(timeout)
      signal?.removeEventListener('abort', abort)
    }
  }, [token, session, notify])

  const refresh = useCallback(() => {
    if (!token || token !== activeToken.current) return
    profileRequest.current?.abort()
    const ctrl = new AbortController()
    profileRequest.current = ctrl
    api<Profile>('/me', { signal: ctrl.signal })
      .then(data => { if (!ctrl.signal.aborted) setMe(data) })
      .catch(e => { if (!ctrl.signal.aborted) notify(message(e)) })
      .finally(() => { if (!ctrl.signal.aborted) setReady(true) })
  }, [api, token, notify])
  useEffect(() => { refresh() }, [refresh])
  function open(next: Panel) {
    if (next !== 'login' && next !== 'register' && !me) {
      intent.current = next
      setPanel('login')
    } else setPanel(next)
  }
  function close() {
    setPanel(null)
    intent.current = null
  }
  async function logout() {
    try {
      await api('/auth/logout', { body: {} })
      notify('已退出登录。')
    } catch {
      if (activeToken.current === token) notify('已清除本机登录状态，未能确认服务器会话是否已注销。')
    } finally {
      if (activeToken.current === token) session('')
    }
  }
  function updateProfile(data: Profile) {
    profileRequest.current?.abort()
    setMe(data)
  }
  return <Plaza.Provider value={{ api, me, open, ready, refresh, notify, logout, updateProfile, player }}>
    <div className="plaza" data-playing={!!player.current}>
      <Square key={published.count} published={published.tab} />
      <PlayerDock />
      {panel && <CommunityDialog key={typeof panel === 'string' ? panel : 'report'} panel={panel} close={close}
        signedIn={data => {
          session(data.token, data)
          setPanel(intent.current)
          intent.current = null
        }}
        published={discussion => {
          close()
          setPublished(prev => ({ count: prev.count + 1, tab: discussion ? 'discussion' : 'latest' }))
          refresh()
          notify(discussion ? '帖子已发布，快来看看吧。' : '推歌已发布，快来看看吧。')
        }}
        equipped={updateProfile}
      />}
      <div className="ly-toast" role="status">{toast}</div>
    </div>
  </Plaza.Provider>
}

/* 无限歌词 · 强兼复古版 | Windows XP SP3 and later, Unicode Win32 */
#define WIN32_LEAN_AND_MEAN
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0501
#endif
#ifndef WINVER
#define WINVER 0x0501
#endif
#ifndef PSAPI_VERSION
#define PSAPI_VERSION 1
#endif

#ifndef _WIN32_IE
#define _WIN32_IE 0x0600
#endif
#include <winsock2.h>
#include <windows.h>
#include <wininet.h>
#include <psapi.h>
#include <tlhelp32.h>
#include <shellapi.h>
#include <shlobj.h>
#include <commdlg.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>
#include <wctype.h>
#include <limits.h>
#include <strsafe.h>

#define COUNT(a) (sizeof(a) / sizeof((a)[0]))
#define COPY(dst, src) copyw((dst), COUNT(dst), (src))
#define CAT(dst, src) StringCchCatW((dst), COUNT(dst), (src))
#define FMT(dst, ...) StringCchPrintfW((dst), COUNT(dst), __VA_ARGS__)
#define IDI_APP_ICON 101
#define WM_TRAY (WM_APP+1)
#define WM_LINE (WM_APP+2)
#define KEY_RGB RGB(1,2,3)
#define BODY_LIMIT (1024u*1024u)
#define LYRIC_LEN 512
#define MAX_MS 604800000
#define TITLE L"无限歌词 · 强兼复古版"
#define MUTEX_NAME L"Local\\WuxianLyric_Legacy_Win32_Mutex"

static int bound(int v, int lo, int hi) { return v < lo ? lo : v > hi ? hi : v; }
static void copyw(WCHAR *dst, size_t cap, const WCHAR *src)
{
    size_t n = 0;
    if (!cap) return;
    if (src) while (n + 1 < cap && src[n]) ++n;
    if (n && src[n-1] >= 0xd800 && src[n-1] <= 0xdbff) --n;
    if (n) memmove(dst, src, n * sizeof(*dst));
    dst[n] = 0;
}
static void trim(WCHAR *s)
{
    WCHAR *p = s;
    size_t n;
    while (*p && iswspace(*p)) ++p;
    n = wcslen(p);
    while (n && iswspace(p[n-1])) --n;
    memmove(s, p, n * sizeof(*s));
    s[n] = 0;
}
static BOOL same(const WCHAR *a, const WCHAR *b) { return lstrcmpiW(a, b) == 0; }
static BOOL digit(WCHAR c) { return c >= L'0' && c <= L'9'; }
static int hexdigit(WCHAR c)
{
    if (digit(c)) return c - L'0';
    if (c >= L'a' && c <= L'f') return c - L'a' + 10;
    if (c >= L'A' && c <= L'F') return c - L'A' + 10;
    return -1;
}

static WCHAR *decode(const char *data, int n, UINT fallback)
{
    UINT cp = CP_UTF8;
    int len;
    WCHAR *s;
    if (!data || n <= 0 || n > (int)BODY_LIMIT) return NULL;
    if (n >= 3 && !memcmp(data, "\xef\xbb\xbf", 3)) {
        data += 3;
        n -= 3;
    }
    if (!n || memchr(data, 0, n)) return NULL;
    len = MultiByteToWideChar(cp, MB_ERR_INVALID_CHARS, data, n, NULL, 0);
    if (!len && fallback != CP_UTF8) {
        cp = fallback;
        len = MultiByteToWideChar(cp, 0, data, n, NULL, 0);
    }
    if (len <= 0) return NULL;
    s = (WCHAR *)calloc((size_t)len + 1, sizeof(*s));
    if (s && !MultiByteToWideChar(cp, 0, data, n, s, len)) {
        free(s);
        return NULL;
    }
    return s;
}

/* Timeline owns its strings. Sort by insertion order as well as time so the
   first original and first distinct translation always win. */
typedef struct { int ms, order; WCHAR *a, *b; } Row;
typedef struct { Row *v; int n, cap; } Book;

static void clear_book(Book *b)
{
    int i;
    for (i = 0; i < b->n; ++i) {
        free(b->v[i].a);
        free(b->v[i].b);
    }
    free(b->v);
    memset(b, 0, sizeof(*b));
}
static WCHAR *line_copy(const WCHAR *src)
{
    WCHAR buf[LYRIC_LEN], *p;
    size_t size;
    if (!src || !*src) return NULL;
    COPY(buf, src);
    for (p = buf; *p; ++p) if (*p < 32) *p = L' ';
    trim(buf);
    if (!*buf) return NULL;
    size = (wcslen(buf) + 1) * sizeof(WCHAR);
    p = (WCHAR *)malloc(size);
    if (p) memcpy(p, buf, size);
    return p;
}
static void add_line(Book *b, int ms, const WCHAR *a, const WCHAR *tr)
{
    Row *r;
    if (ms < 0 || ms > MAX_MS || b->n >= 4096) return;
    if (b->n == b->cap) {
        int cap = b->cap ? b->cap * 2 : 64;
        r = (Row *)realloc(b->v, sizeof(*r) * cap);
        if (!r) return;
        b->v = r;
        b->cap = cap;
    }
    r = &b->v[b->n];
    r->a = line_copy(a);
    r->b = line_copy(tr);
    if (!r->a && !r->b) return;
    r->ms = ms;
    r->order = b->n++;
}
static int row_cmp(const void *a, const void *b)
{
    const Row *x = (const Row *)a, *y = (const Row *)b;
    return x->ms != y->ms ? x->ms - y->ms : x->order - y->order;
}
static void merge_rows(Book *b)
{
    int i = 0, out = 0;
    if (!b->n) return;
    qsort(b->v, b->n, sizeof(Row), row_cmp);
    while (i < b->n) {
        Row row = b->v[i++];
        while (i < b->n && b->v[i].ms == row.ms) {
            Row extra = b->v[i++];
            if (!row.a) { row.a = extra.a; extra.a = NULL; }
            if (!row.b && extra.b) { row.b = extra.b; extra.b = NULL; }
            if (!row.b && extra.a && row.a && wcscmp(extra.a, row.a)) {
                row.b = extra.a;
                extra.a = NULL;
            }
            free(extra.a);
            free(extra.b);
        }
        if (!row.a) { free(row.b); continue; }
        if (row.b && !wcscmp(row.a, row.b)) { free(row.b); row.b = NULL; }
        b->v[out++] = row;
    }
    b->n = out;
}
static int line_at(const Book *b, int pos)
{
    int lo = 0, hi = b->n;
    while (lo < hi) {
        int mid = lo + (hi - lo) / 2;
        if (b->v[mid].ms <= pos) lo = mid + 1;
        else hi = mid;
    }
    return lo - 1;
}
static const WCHAR *read_stamp(const WCHAR *p, int *time_ms)
{
    int m = 0, s = 0, frac = 0, mul = 100;
    if (*p++ != L'[' || !digit(*p)) return NULL;
    while (digit(*p)) {
        m = m * 10 + *p++ - L'0';
        if (m > 9999) return NULL;
    }
    if (*p++ != L':' || !digit(*p)) return NULL;
    while (digit(*p)) {
        s = s * 10 + *p++ - L'0';
        if (s > 59) return NULL;
    }
    if (*p == L'.' || *p == L':') {
        ++p;
        while (digit(*p)) {
            frac += (*p++ - L'0') * mul;
            mul /= 10;
        }
    }
    if (*p != L']') return NULL;
    *time_ms = (m * 60 + s) * 1000 + frac;
    return p + 1;
}
static void parse_lrc(Book *b, WCHAR *p, BOOL translation)
{
    int first = b->n, offset = 0, i;
    while (p && *p && b->n < 4096) {
        WCHAR *next = wcspbrk(p, L"\r\n");
        const WCHAR *t, *q;
        int times[64], n = 0;
        if (next) *next++ = 0;
        trim(p);
        if (!wcsncmp(p, L"[offset:", 8)) offset = bound(wcstol(p + 8, NULL, 10), -60000, 60000);
        t = p;
        while (n < 64 && (q = read_stamp(t, &times[n])) != NULL) {
            t = q;
            ++n;
        }
        for (i = 0; i < n; ++i)
            add_line(b, times[i], translation ? NULL : t, translation ? t : NULL);
        p = next;
    }
    for (i = first; i < b->n; ++i) b->v[i].ms = bound(b->v[i].ms - offset, 0, MAX_MS);
}

static const WCHAR demo_lrc[] =
    L"[00:00.00]八芒星亮了，老朋友！\n[00:00.00]Eight points of light. Hello, old friend!\n"
    L"[00:04.00]风扇小声点，轮到我唱啦\n[00:04.00]Hush, little fan. My turn to sing.\n"
    L"[00:08.00]口袋里还剩半个 G\n[00:08.00]Half a gig in my pocket\n"
    L"[00:12.00]装得下窗外一整片晚霞\n[00:12.00]Still enough for the whole sunset\n"
    L"[00:16.00]你按下播放，我负责发光\n[00:16.00]You press play. I bring the light.\n"
    L"[00:20.00]再转一圈，青春还在线\n[00:20.00]One more spin. Still young, still here.\n";

/* Bounded JSON reader. Nodes are indices, so realloc never invalidates links.
   'next' skips a complete subtree. String escapes are decoded in place. */
typedef struct { WCHAR *key, *s, *end; int next; WCHAR type; } Node;
typedef struct { WCHAR *buf, *p; Node *v; int n, cap; } Json;

static void js_free(Json *j)
{
    free(j->v);
    free(j->buf);
    memset(j, 0, sizeof(*j));
}
static void spaces(Json *j)
{
    while (*j->p && iswspace(*j->p)) ++j->p;
}
static WCHAR *js_string(Json *j)
{
    WCHAR *start, *out;
    if (*j->p != L'"') return NULL;
    start = out = ++j->p;
    while (*j->p && *j->p != L'"') {
        WCHAR c = *j->p++;
        if (c < 32) return NULL;
        if (c == L'\\') {
            c = *j->p;
            if (!c) return NULL;
            ++j->p;
            switch (c) {
            case L'n': c = L'\n'; break;
            case L'r': c = L'\r'; break;
            case L't': c = L'\t'; break;
            case L'b': case L'f': c = L' '; break;
            case L'\\': case L'/': case L'"': break;
            case L'u': {
                int i, u = 0;
                for (i = 0; i < 4; ++i) {
                    int x = hexdigit(*j->p);
                    if (x < 0) return NULL;
                    ++j->p;
                    u = u * 16 + x;
                }
                c = (WCHAR)(u ? u : 0xfffd);
                break;
            }
            default: return NULL;
            }
        }
        *out++ = c;
    }
    if (!*j->p) return NULL;
    ++j->p;
    *out = 0;
    return start;
}
static int js_value(Json *j, WCHAR *key, int depth)
{
    int idx;
    WCHAR c;
    if (depth > 24 || j->n >= 65535) return 0;
    if (j->n + 1 >= j->cap) {
        int cap = j->cap ? j->cap * 2 : 128;
        Node *v = (Node *)realloc(j->v, sizeof(*v) * cap);
        if (!v) return 0;
        j->v = v;
        j->cap = cap;
    }
    spaces(j);
    c = *j->p;
    idx = ++j->n;
    j->v[idx] = (Node){key, NULL, NULL, 0, c};
    if (c == L'{' || c == L'[') {
        WCHAR close = c == L'{' ? L'}' : L']';
        ++j->p;
        spaces(j);
        if (*j->p != close) {
            for (;;) {
                WCHAR *k = NULL;
                spaces(j);
                if (c == L'{') {
                    k = js_string(j);
                    if (!k) return 0;
                    spaces(j);
                    if (*j->p != L':') return 0;
                    ++j->p;
                }
                if (!js_value(j, k, depth + 1)) return 0;
                spaces(j);
                if (*j->p == close) break;
                if (*j->p != L',') return 0;
                ++j->p;
            }
        }
        ++j->p;
    } else if (c == L'"') {
        j->v[idx].s = js_string(j);
        if (!j->v[idx].s) return 0;
    } else {
        WCHAR *start = j->p;
        if (digit(c) || c == L'-') {
            if (c == L'-') ++j->p;
            if (!digit(*j->p)) return 0;
            while (digit(*j->p)) ++j->p;
            if (*j->p == L'.') {
                ++j->p;
                if (!digit(*j->p)) return 0;
                while (digit(*j->p)) ++j->p;
            }
            if (*j->p == L'e' || *j->p == L'E') {
                ++j->p;
                if (*j->p == L'+' || *j->p == L'-') ++j->p;
                if (!digit(*j->p)) return 0;
                while (digit(*j->p)) ++j->p;
            }
            if (j->p - start > 64) return 0;
        } else if (!wcsncmp(start, L"true", 4) || !wcsncmp(start, L"null", 4)) j->p += 4;
        else if (!wcsncmp(start, L"false", 5)) j->p += 5;
        else return 0;
        if (c != L'n') j->v[idx].s = start;
        j->v[idx].end = j->p;
    }
    j->v[idx].next = j->n + 1;
    return idx;
}
static BOOL js_parse(Json *j, const char *data, int n)
{
    int i;
    memset(j, 0, sizeof(*j));
    j->buf = j->p = decode(data, n, CP_UTF8);
    if (!j->buf || !js_value(j, NULL, 0)) { js_free(j); return FALSE; }
    spaces(j);
    if (*j->p) { js_free(j); return FALSE; }
    for (i = 1; i <= j->n; ++i) if (j->v[i].end) *j->v[i].end = 0;
    return TRUE;
}
static int field(const Json *j, int obj, const WCHAR *key)
{
    int i;
    if (!obj || j->v[obj].type != L'{') return 0;
    for (i = obj + 1; i < j->v[obj].next; i = j->v[i].next)
        if (!wcscmp(j->v[i].key, key)) return i;
    return 0;
}
static int either(const Json *j, int obj, const WCHAR *a, const WCHAR *b)
{
    int i = field(j, obj, a);
    return i && j->v[i].type != L'n' && (!j->v[i].s || *j->v[i].s) ? i : field(j, obj, b);
}
static const WCHAR *val(const Json *j, int i) { return i && j->v[i].s ? j->v[i].s : L""; }
static int root_of(const Json *j)
{
    int data = field(j, 1, L"data");
    return data && (j->v[data].type == L'{' || j->v[data].type == L'[') ? data : 1;
}
static int millis(const Json *j, int i)
{
    const WCHAR *s = val(j, i);
    return digit(*s) ? bound(wcstol(s, NULL, 10), 0, MAX_MS) : -1;
}
static BOOL yes(const WCHAR *s) { return same(s, L"true") || same(s, L"1"); }
static void artist_of(const Json *j, int obj, WCHAR *dst, size_t size)
{
    int a = either(j, obj, L"artists", L"artist");
    if (!a) a = field(j, obj, L"ar");
    *dst = 0;
    if (!a) return;
    if (j->v[a].type == L'[') {
        int i;
        for (i = a + 1; i < j->v[a].next && wcslen(dst) + 4 < size; i = j->v[i].next) {
            const WCHAR *name = val(j, field(j, i, L"name"));
            if (!*name) name = val(j, i);
            if (!*name) continue;
            if (*dst) StringCchCatW(dst, size, L" / ");
            StringCchCatW(dst, size, name);
        }
    } else copyw(dst, size, val(j, field(j, a, L"name") ? field(j, a, L"name") : a));
    trim(dst);
}

typedef struct {
    WCHAR title[192], artist[160], id[64], player[40];
    int pos, line_count;
    BOOL playing;
} Song;

static BOOL parse_now(const Json *j, Song *s)
{
    int root = root_of(j), track = field(j, root, L"track"), k;
    const WCHAR *state = val(j, field(j, root, L"state"));
    memset(s, 0, sizeof(*s));
    if (!track) track = root;
    k = either(j, track, L"title", L"name");
    if (!k) k = either(j, root, L"title", L"name");
    COPY(s->title, val(j, k));
    trim(s->title);
    if (!*s->title || same(state, L"stopped") || same(state, L"idle")) return FALSE;
    artist_of(j, track, s->artist, COUNT(s->artist));
    if (!*s->artist && track != root) artist_of(j, root, s->artist, COUNT(s->artist));
    k = field(j, track, L"id");
    if (!k) k = field(j, root, L"trackId");
    COPY(s->id, val(j, k));
    COPY(s->player, L"SPlayer-Next");
    s->playing = *state ? same(state, L"playing") || same(state, L"play") :
        yes(val(j, either(j, root, L"playing", L"isPlaying")));
    s->pos = millis(j, either(j, root, L"positionMs", L"position"));
    if (s->pos < 0) s->pos = 0;
    s->line_count = millis(j, field(j, root, L"lyricLineCount"));
    return TRUE;
}
static BOOL same_song(const Song *a, const Song *b)
{
    return same(a->player, b->player) && same(a->title, b->title) &&
           same(a->artist, b->artist) && !wcscmp(a->id, b->id);
}
static void read_splayer_lines(Json *j, const Song *song, Book *b)
{
    int root = root_of(j), id = field(j, root, L"trackId"), t = field(j, root, L"track");
    int rows, i;
    const WCHAR *name = val(j, either(j, t, L"title", L"name"));
    if (!id) id = field(j, t, L"id");
    if (id && *val(j, id) && *song->id && wcscmp(song->id, val(j, id))) return;
    if (*name && !same(name, song->title)) return;
    if (yes(val(j, field(j, root, L"lyric_empty"))) || yes(val(j, field(j, root, L"loading")))) return;
    rows = either(j, root, L"lyric", L"lines");
    if (!rows) rows = field(j, root, L"lyrics");
    if (!rows) rows = root;
    if (j->v[rows].type == L'{') rows = either(j, rows, L"lines", L"lyric");
    if (!rows) return;
    if (j->v[rows].type == L'"') parse_lrc(b, j->v[rows].s, FALSE);
    if (j->v[rows].type != L'[') return;
    for (i = rows + 1; i < j->v[rows].next; i = j->v[i].next) {
        int start = millis(j, either(j, i, L"startTime", L"startMs"));
        int text = either(j, i, L"text", L"content");
        int tr = either(j, i, L"translatedLyric", L"translation");
        int words = field(j, i, L"words");
        WCHAR joined[LYRIC_LEN] = L"";
        if (start < 0) start = millis(j, either(j, i, L"time", L"start"));
        if (!text) text = field(j, i, L"lyric");
        if (words && j->v[words].type == L'[') {
            int w;
            for (w = words + 1; w < j->v[words].next; w = j->v[w].next) {
                int word = either(j, w, L"word", L"text");
                if (start < 0) start = millis(j, field(j, w, L"startTime"));
                if (!text && FAILED(CAT(joined, val(j, word ? word : w)))) break;
            }
        }
        add_line(b, start, text ? val(j, text) : joined, val(j, tr));
    }
}
static BOOL search_id(const Json *j, const Song *want, WCHAR *id, size_t size)
{
    int songs = field(j, field(j, 1, L"result"), L"songs"), i;
    if (!songs || j->v[songs].type != L'[') return FALSE;
    for (i = songs + 1; i < j->v[songs].next; i = j->v[i].next) {
        const WCHAR *name = val(j, field(j, i, L"name"));
        const WCHAR *number = val(j, field(j, i, L"id"));
        WCHAR artist[160];
        size_t n = wcslen(number);
        if (!n || n >= size || wcsspn(number, L"0123456789") != n) continue;
        if (!same(want->title, name) && !same(want->artist, name)) continue;
        artist_of(j, i, artist, COUNT(artist));
        if (*want->artist && !same(artist, same(want->title, name) ? want->artist : want->title)) continue;
        copyw(id, size, number);
        return TRUE;
    }
    return FALSE;
}
static void read_netease(Json *j, Book *b)
{
    int a = field(j, field(j, 1, L"lrc"), L"lyric");
    int t = field(j, field(j, 1, L"tlyric"), L"lyric");
    if (a && j->v[a].type == L'"') parse_lrc(b, j->v[a].s, FALSE);
    if (b->n && t && j->v[t].type == L'"') parse_lrc(b, j->v[t].s, TRUE);
}
static void read_lrclib(Json *j, const Song *s, Book *b)
{
    int i;
    if (j->v[1].type != L'[') return;
    for (i = 2; i < j->v[1].next; i = j->v[i].next) {
        const WCHAR *title = val(j, field(j, i, L"trackName"));
        const WCHAR *artist = val(j, field(j, i, L"artistName"));
        int lrc = field(j, i, L"syncedLyrics");
        if (!lrc || j->v[lrc].type != L'"') continue;
        if ((same(title, s->title) && (!*s->artist || same(artist, s->artist))) ||
            (same(title, s->artist) && same(artist, s->title))) {
            parse_lrc(b, j->v[lrc].s, FALSE);
            if (b->n) return;
        }
    }
}

/* Both network backends are worker-only. No window or lock is held across I/O. */
static HANDLE stop_event, wake_event, fetch_event;
static BOOL stopping(void) { return WaitForSingleObject(stop_event, 0) == WAIT_OBJECT_0; }

static BOOL unchunk(char *body, size_t *len)
{
    char *p = body, *out = body, *end = body + *len;
    while (p < end) {
        size_t n = 0;
        int x;
        if (hexdigit((unsigned char)*p) < 0) return FALSE;
        while (p < end && (x = hexdigit((unsigned char)*p)) >= 0) {
            n = n * 16 + (unsigned)x;
            if (n > BODY_LIMIT) return FALSE;
            ++p;
        }
        if (p < end && *p == ';') while (p < end && *p != '\r') ++p;
        if (end - p < 2 || p[0] != '\r' || p[1] != '\n') return FALSE;
        p += 2;
        if (!n) { *len = (size_t)(out - body); return TRUE; }
        if ((size_t)(end - p) < n + 2 || p[n] != '\r' || p[n+1] != '\n') return FALSE;
        memmove(out, p, n);
        out += n;
        p += n + 2;
    }
    return FALSE;
}
static BOOL parse_reply(char *buf, size_t len, Json *j)
{
    char *head, *body, *p;
    size_t size;
    BOOL chunked = FALSE;
    if (len < 13) return FALSE;
    buf[len] = 0;
    head = strstr(buf, "\r\n\r\n");
    if (!head || head - buf > 16384 || strncmp(buf, "HTTP/1.", 7) || strncmp(buf + 8, " 200 ", 5)) return FALSE;
    body = head + 4;
    size = len - (size_t)(body - buf);
    *head = 0;
    for (p = buf; (p = strstr(p, "\r\n")) != NULL;) {
        p += 2;
        if (!_strnicmp(p, "Transfer-Encoding:", 18)) {
            char *v = p + 18;
            while (*v == ' ' || *v == '\t') ++v;
            chunked = !_strnicmp(v, "chunked", 7);
        }
    }
    if (chunked && !unchunk(body, &size)) return FALSE;
    return js_parse(j, body, (int)size);
}
static BOOL local_get(BOOL lyrics, Json *j)
{
    static const char now[] = "GET /api/now-playing HTTP/1.0\r\nHost: 127.0.0.1:14558\r\nConnection: close\r\n\r\n";
    static const char lrc[] = "GET /api/lyrics HTTP/1.0\r\nHost: 127.0.0.1:14558\r\nConnection: close\r\n\r\n";
    const char *request = lyrics ? lrc : now;
    SOCKET sock;
    struct sockaddr_in addr;
    struct timeval timeout;
    fd_set wr, ex;
    u_long nb = 1;
    DWORD ms = 700, began = GetTickCount();
    size_t count = 0, capacity = 8192, remain = strlen(request);
    char *buf = NULL;
    BOOL ok = FALSE;
    if (stopping()) return FALSE;
    sock = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (sock == INVALID_SOCKET) return FALSE;
    memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET;
    addr.sin_port = htons(14558);
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    if (ioctlsocket(sock, FIONBIO, &nb)) goto done;
    if (connect(sock, (struct sockaddr *)&addr, sizeof(addr))) {
        if (WSAGetLastError() != WSAEWOULDBLOCK) goto done;
        FD_ZERO(&wr);
        FD_ZERO(&ex);
        FD_SET(sock, &wr);
        FD_SET(sock, &ex);
        timeout.tv_sec = 0;
        timeout.tv_usec = 250000;
        if (select(0, NULL, &wr, &ex, &timeout) <= 0 || !FD_ISSET(sock, &wr) || FD_ISSET(sock, &ex)) goto done;
    }
    nb = 0;
    if (ioctlsocket(sock, FIONBIO, &nb) ||
        setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, (const char *)&ms, sizeof(ms)) ||
        setsockopt(sock, SOL_SOCKET, SO_SNDTIMEO, (const char *)&ms, sizeof(ms))) goto done;
    while (remain) {
        int n = send(sock, request, (int)remain, 0);
        if (n <= 0) goto done;
        request += n;
        remain -= (size_t)n;
    }
    buf = (char *)malloc(capacity + 1);
    if (!buf) goto done;
    while (!stopping() && GetTickCount() - began < 1800u) {
        int n;
        if (count == capacity) {
            char *larger;
            if (capacity >= BODY_LIMIT) goto done;
            capacity *= 2;
            larger = (char *)realloc(buf, capacity + 1);
            if (!larger) goto done;
            buf = larger;
        }
        n = recv(sock, buf + count, (int)(capacity - count), 0);
        if (n < 0) goto done;
        if (n == 0) { ok = parse_reply(buf, count, j); break; }
        count += (size_t)n;
    }
done:
    free(buf);
    closesocket(sock);
    return ok;
}
static BOOL get_song(Song *s)
{
    Json j;
    BOOL ok;
    if (!local_get(FALSE, &j)) return FALSE;
    ok = parse_now(&j, s);
    js_free(&j);
    return ok;
}
static BOOL online_get(const WCHAR *url, Json *j)
{
    HINTERNET session, file = NULL;
    DWORD ms = 4000, code = 0, size = sizeof(code), bytes, start = GetTickCount();
    size_t len = 0, cap = 16384;
    char *buf = NULL;
    BOOL ok = FALSE;
    if (stopping()) return FALSE;
    session = InternetOpenW(L"WuxianLyricLegacy/1.0", INTERNET_OPEN_TYPE_PRECONFIG, NULL, NULL, 0);
    if (!session) return FALSE;
    InternetSetOptionW(session, INTERNET_OPTION_CONNECT_TIMEOUT, &ms, sizeof(ms));
    InternetSetOptionW(session, INTERNET_OPTION_SEND_TIMEOUT, &ms, sizeof(ms));
    InternetSetOptionW(session, INTERNET_OPTION_RECEIVE_TIMEOUT, &ms, sizeof(ms));
    file = InternetOpenUrlW(session, url, L"Accept: application/json\r\n", (DWORD)26,
        INTERNET_FLAG_RELOAD | INTERNET_FLAG_NO_CACHE_WRITE | INTERNET_FLAG_NO_UI |
        INTERNET_FLAG_NO_COOKIES | INTERNET_FLAG_NO_AUTH | INTERNET_FLAG_NO_AUTO_REDIRECT, 0);
    if (!file || !HttpQueryInfoW(file, HTTP_QUERY_STATUS_CODE | HTTP_QUERY_FLAG_NUMBER,
                                 &code, &size, NULL) || code != 200) goto done;
    buf = (char *)malloc(cap);
    if (!buf) goto done;
    while (!stopping() && GetTickCount() - start < 12000u) {
        if (len == cap) {
            char *more;
            if (cap >= BODY_LIMIT) goto done;
            cap *= 2;
            more = (char *)realloc(buf, cap);
            if (!more) goto done;
            buf = more;
        }
        if (!InternetReadFile(file, buf + len, (DWORD)(cap - len), &bytes)) break;
        if (!bytes) { ok = js_parse(j, buf, (int)len); break; }
        len += bytes;
    }
done:
    free(buf);
    if (file) InternetCloseHandle(file);
    InternetCloseHandle(session);
    return ok;
}
static BOOL music_get(const WCHAR *path, Json *j)
{
    WCHAR url[4096];
    if (FAILED(FMT(url, L"https://music.163.com/api/%ls", path))) return FALSE;
    if (online_get(url, j)) return TRUE;
    if (FAILED(FMT(url, L"http://music.163.com/api/%ls", path))) return FALSE;
    return online_get(url, j);
}
static BOOL encode_query(const Song *s, WCHAR *dst, size_t cap)
{
    static const WCHAR hex[] = L"0123456789ABCDEF";
    WCHAR q[360];
    char utf[1100];
    int n, i;
    size_t at = 0;
    FMT(q, L"%ls%ls%ls", s->title, *s->artist ? L" " : L"", s->artist);
    n = WideCharToMultiByte(CP_UTF8, 0, q, -1, utf, sizeof(utf), NULL, NULL);
    if (!n) return FALSE;
    for (i = 0; i < n - 1; ++i) {
        unsigned c = (unsigned char)utf[i];
        if (at + 3 >= cap) return FALSE;
        if ((c >= '0' && c <= '9') || (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
            c == '-' || c == '.' || c == '_' || c == '~') dst[at++] = (WCHAR)c;
        else {
            dst[at++] = L'%';
            dst[at++] = hex[c >> 4];
            dst[at++] = hex[c & 15];
        }
    }
    dst[at] = 0;
    return TRUE;
}
static void online_book(const Song *s, Book *b)
{
    WCHAR query[3400], path[3900], id[32];
    Json j;
    if (!encode_query(s, query, COUNT(query))) return;
    FMT(path, L"search/get?s=%ls&type=1&limit=10&offset=0", query);
    if (music_get(path, &j)) {
        BOOL found = search_id(&j, s, id, COUNT(id));
        js_free(&j);
        if (found) {
            FMT(path, L"song/lyric?id=%ls&lv=1&tv=1", id);
            if (music_get(path, &j)) {
                read_netease(&j, b);
                js_free(&j);
                merge_rows(b);
            }
        }
    }
    if (b->n) return;
    FMT(path, L"https://lrclib.net/api/search?q=%ls", query);
    if (online_get(path, &j)) {
        read_lrclib(&j, s, b);
        js_free(&j);
        merge_rows(b);
    }
}

/* Only known players can initiate a title search. Do not send arbitrary
   foreground titles, file paths, URLs or open-dialog captions to providers. */
typedef struct { const WCHAR *exe, *label; BOOL artist_first; } Player;
static const Player players[] = {
    {L"cloudmusic.exe", L"网易云音乐", FALSE}, {L"QQMusic.exe", L"QQ音乐", FALSE},
    {L"KuGou.exe", L"酷狗音乐", FALSE}, {L"kwmusic.exe", L"酷我音乐", FALSE},
    {L"foobar2000.exe", L"foobar2000", TRUE}, {L"TTPlayer.exe", L"千千静听", FALSE},
    {L"winamp.exe", L"Winamp", TRUE}, {L"AIMP.exe", L"AIMP", TRUE},
    {L"AIMP2.exe", L"AIMP2", TRUE}, {L"AIMP3.exe", L"AIMP3", TRUE},
    {L"MusicBee.exe", L"MusicBee", TRUE}, {L"PotPlayerMini.exe", L"PotPlayer", FALSE},
    {L"PotPlayer.exe", L"PotPlayer", FALSE}, {L"PotPlayerMini64.exe", L"PotPlayer", FALSE},
    {L"Spotify.exe", L"Spotify", TRUE}
};
static BOOL parse_caption(WCHAR *caption, const Player *player, Song *song)
{
    WCHAR *p = caption, *sep;
    size_t n;
    trim(p);
    if (!*p || wcspbrk(p, L"\\/\r\n") || same(p, player->label)) return FALSE;
    n = wcslen(p);
    if (n && p[n-1] == L']') {
        WCHAR *bracket = wcsrchr(p, L'[');
        if (bracket && (wcsstr(bracket, L"foobar2000") || wcsstr(bracket, L"AIMP"))) *bracket = 0;
    }
    trim(p);
    n = wcslen(p);
    if (n > wcslen(player->label)) {
        WCHAR *suffix = p + n - wcslen(player->label);
        if (same(suffix, player->label)) {
            *suffix = 0;
            while (suffix > p && wcschr(L" -|–—", suffix[-1])) *--suffix = 0;
        }
    }
    if (digit(*p)) {
        WCHAR *q = p;
        while (digit(*q)) ++q;
        if (q[0] == L'.' && q[1] == L' ') p = q + 2;
    }
    trim(p);
    sep = wcsstr(p, L" - ");
    if (!sep) sep = wcsstr(p, L" – ");
    if (!sep) sep = wcsstr(p, L" — ");
    if (!sep && same(player->label, L"PotPlayer")) {
        WCHAR *ext = wcsrchr(p, L'.');
        if (!ext || !(same(ext,L".mp3") || same(ext,L".flac") || same(ext,L".ogg") ||
                      same(ext,L".wav") || same(ext,L".m4a"))) return FALSE;
        *ext = 0;
    } else if (!sep) return FALSE;
    if (sep) {
        *sep = 0;
        sep += 3;
        trim(p);
        trim(sep);
        if (!*sep || !*p || same(p, player->label) || same(sep, player->label)) return FALSE;
    }
    memset(song, 0, sizeof(*song));
    COPY(song->title, sep && player->artist_first ? sep : p);
    if (sep) COPY(song->artist, player->artist_first ? p : sep);
    COPY(song->player, player->label);
    song->playing = TRUE;
    return *song->title != 0;
}
typedef struct { Song best; DWORD prefer, found; int rank; HANDLE processes; } Scan;

/* WOW64 cannot always enumerate a native player's modules through PSAPI.
   Reuse one process snapshot for those windows for the duration of this scan. */
static BOOL process_name(Scan *scan, DWORD pid, WCHAR *exe, DWORD count)
{
    PROCESSENTRY32W entry;
    HANDLE proc = OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, FALSE, pid);
    if (proc) {
        DWORD n = GetModuleBaseNameW(proc, NULL, exe, count);
        CloseHandle(proc);
        if (n && n < count) { exe[n] = 0; return TRUE; }
    }
    if (!scan->processes) scan->processes = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (scan->processes == INVALID_HANDLE_VALUE) return FALSE;
    entry.dwSize = sizeof(entry);
    if (Process32FirstW(scan->processes, &entry)) do {
        if (entry.th32ProcessID == pid) {
            copyw(exe, count, entry.szExeFile);
            return TRUE;
        }
    } while (Process32NextW(scan->processes, &entry));
    return FALSE;
}
static BOOL CALLBACK scan_window(HWND hwnd, LPARAM param)
{
    Scan *scan = (Scan *)param;
    WCHAR title[512], exe[MAX_PATH];
    DWORD pid = 0;
    size_t i;
    if (GetWindow(hwnd, GW_OWNER) || !IsWindowVisible(hwnd)) return TRUE;
    GetWindowThreadProcessId(hwnd, &pid);
    if (!pid || pid == GetCurrentProcessId() || !GetWindowTextW(hwnd, title, (int)COUNT(title))) return TRUE;
    if (!process_name(scan, pid, exe, (DWORD)COUNT(exe))) return TRUE;
    for (i = 0; i < COUNT(players); ++i) {
        Song s;
        int rank;
        if (!same(exe, players[i].exe)) continue;
        if (!parse_caption(title, &players[i], &s)) break;
        rank = hwnd == GetForegroundWindow() ? 3 : pid == scan->prefer ? 2 : 1;
        if (rank > scan->rank) {
            scan->best = s;
            scan->rank = rank;
            scan->found = pid;
        }
        break;
    }
    return scan->rank != 3;
}
static BOOL scan_song(Song *s, DWORD *preferred)
{
    Scan scan;
    memset(&scan, 0, sizeof(scan));
    scan.prefer = *preferred;
    EnumWindows(scan_window, (LPARAM)&scan);
    if (scan.processes && scan.processes != INVALID_HANDLE_VALUE) CloseHandle(scan.processes);
    if (!scan.rank) return FALSE;
    *s = scan.best;
    *preferred = scan.found;
    return TRUE;
}

enum { AUTO_SOURCE, TITLE_SOURCE, LOCAL_SOURCE, DEMO_SOURCE };
typedef struct {
    unsigned generation;
    int source, offset;
    BOOL paused;
    WCHAR file[MAX_PATH];
} Control;
typedef struct {
    WCHAR status[384], main[LYRIC_LEN], sub[LYRIC_LEN];
    DWORD track;
    unsigned generation;
    int line;
} Frame;

/* Stable across pauses, position updates and runs. Keep the source generation
   separate so restarting a song clears history without changing its layout. */
static DWORD track_seed(const Song *song, const Control *c)
{
    const WCHAR *fields[] = {song->player, song->id, song->title, song->artist,
                             c->source == LOCAL_SOURCE ? c->file : L""};
    DWORD hash = 2166136261u;
    size_t i;
    for (i = 0; i < COUNT(fields); ++i) {
        const WCHAR *p = fields[i];
        do { hash = (hash ^ *p) * 16777619u; } while (*p++);
    }
    return hash;
}

static HWND window;
static CRITICAL_SECTION lock;
static Control control;
static Frame pending;
static unsigned pending_generation;
static BOOL posted;
static struct {
    unsigned serial, ready;
    Song song;
    Book result;
} job;

static void publish(const Control *c, const Frame *frame)
{
    EnterCriticalSection(&lock);
    if (c->generation == control.generation &&
        (pending_generation != c->generation || memcmp(&pending, frame, sizeof(*frame)))) {
        pending_generation = c->generation;
        pending = *frame;
        if (!posted) posted = PostMessageW(window, WM_LINE, 0, 0);
    }
    LeaveCriticalSection(&lock);
}
static void request_online(const Song *s)
{
    EnterCriticalSection(&lock);
    ++job.serial;
    job.ready = 0;
    clear_book(&job.result);
    if (s) job.song = *s;
    else memset(&job.song, 0, sizeof(job.song));
    LeaveCriticalSection(&lock);
    if (s) SetEvent(fetch_event);
}
static DWORD WINAPI fetch_worker(void *arg)
{
    HANDLE events[] = {stop_event, fetch_event};
    (void)arg;
    while (WaitForMultipleObjects(2, events, FALSE, INFINITE) == WAIT_OBJECT_0 + 1) {
        Book found = {0};
        Song s;
        unsigned ticket;
        EnterCriticalSection(&lock);
        s = job.song;
        ticket = job.serial;
        LeaveCriticalSection(&lock);
        if (!*s.title) continue;
        online_book(&s, &found);
        EnterCriticalSection(&lock);
        if (ticket == job.serial && !stopping()) {
            clear_book(&job.result);
            job.result = found;
            memset(&found, 0, sizeof(found));
            job.ready = ticket;
            SetEvent(wake_event);
        }
        LeaveCriticalSection(&lock);
        clear_book(&found);
    }
    return 0;
}
static BOOL take_online(Book *book)
{
    BOOL ready = FALSE;
    EnterCriticalSection(&lock);
    if (job.ready && job.ready == job.serial) {
        clear_book(book);
        *book = job.result;
        memset(&job.result, 0, sizeof(job.result));
        job.ready = 0;
        ready = TRUE;
    }
    LeaveCriticalSection(&lock);
    return ready;
}
static void load_local(Book *b, const WCHAR *file)
{
    HANDLE h = CreateFileW(file, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    DWORD high = 0, size, got;
    if (h == INVALID_HANDLE_VALUE) return;
    size = GetFileSize(h, &high);
    if (!high && size && size <= BODY_LIMIT) {
        char *data = (char *)malloc(size);
        if (data && ReadFile(h, data, size, &got, NULL) && got == size) {
            WCHAR *s = decode(data, (int)got, CP_ACP);
            if (s) { parse_lrc(b, s, FALSE); free(s); }
        }
        free(data);
    }
    CloseHandle(h);
    merge_rows(b);
}

enum { IDLE, SPLAYER, CAPTION, LOCAL, DEMO };
typedef struct {
    int mode;
    Song song;
    Book book;
    DWORD anchor, poll, attempt, interval, pid;
    BOOL paused, requested, fetching;
    unsigned misses;
} Playback;
static int position_at(const Playback *p, DWORD now)
{
    DWORD elapsed = p->paused ? 0 : now - p->anchor;
    if (p->mode == DEMO) return (int)((elapsed % 24000u + (DWORD)p->song.pos) % 24000u);
    if (elapsed > MAX_MS) return MAX_MS;
    return bound(p->song.pos + (int)elapsed, 0, MAX_MS);
}
static void reset_playback(Playback *p, const Control *c)
{
    request_online(NULL);
    clear_book(&p->book);
    memset(p, 0, sizeof(*p));
    if (c->source == DEMO_SOURCE) {
        WCHAR demo[COUNT(demo_lrc)];
        COPY(demo, demo_lrc);
        p->mode = DEMO;
        COPY(p->song.title, L"八芒星强兼试音曲");
        COPY(p->song.player, L"离线演示");
        parse_lrc(&p->book, demo, FALSE);
        merge_rows(&p->book);
    } else if (c->source == LOCAL_SOURCE) {
        const WCHAR *base = wcsrchr(c->file, L'\\');
        p->mode = LOCAL;
        COPY(p->song.title, base ? base + 1 : c->file);
        COPY(p->song.player, L"本地 LRC");
        load_local(&p->book, c->file);
    }
    p->anchor = GetTickCount();
}
static void poll_player(Playback *p, const Control *c, BOOL winsock)
{
    Song song;
    BOOL connected = winsock && c->source == AUTO_SOURCE && get_song(&song);
    DWORD now = GetTickCount();
    p->poll = now;
    p->interval = 1400;
    if (connected) {
        BOOL change = p->mode != SPLAYER || !same_song(&song, &p->song);
        BOOL updated = song.line_count > 0 && p->song.line_count != song.line_count;
        if (change) {
            request_online(NULL);
            clear_book(&p->book);
            p->requested = p->fetching = FALSE;
        }
        p->misses = 0;
        p->mode = SPLAYER;
        p->song = song;
        p->anchor = now;
        p->paused = !song.playing;
        p->interval = song.playing ? 480 : 950;
        if (!p->requested || updated || (!p->book.n && now - p->attempt >= 3000u)) {
            Json j;
            p->requested = TRUE;
            p->attempt = now;
            if (local_get(TRUE, &j)) {
                Book next = {0};
                read_splayer_lines(&j, &song, &next);
                js_free(&j);
                merge_rows(&next);
                if (next.n) {
                    Song verify;
                    if (get_song(&verify) && same_song(&song, &verify)) {
                        clear_book(&p->book);
                        p->book = next;
                        memset(&next, 0, sizeof(next));
                        p->song = verify;
                        p->paused = !verify.playing;
                        p->anchor = GetTickCount();
                    } else p->requested = FALSE;
                }
                clear_book(&next);
            }
        }
        return;
    }
    if (p->mode == SPLAYER && ++p->misses < 3) { p->interval = 500; return; }
    if (scan_song(&song, &p->pid)) {
        p->misses = 0;
        if (p->mode != CAPTION || !same_song(&song, &p->song)) {
            clear_book(&p->book);
            p->song = song;
            p->mode = CAPTION;
            p->fetching = TRUE;
            p->paused = FALSE;
            p->anchor = now;
            request_online(&song);
        }
    } else if (p->mode != IDLE) {
        if (p->mode == CAPTION && ++p->misses < 2) return;
        reset_playback(p, c);
        p->poll = now;
        p->interval = 1400;
    }
}
static DWORD render_state(const Playback *p, const Control *c)
{
    DWORD now = GetTickCount(), wait = INFINITE;
    Frame f = {0};
    int pos = position_at(p, now), adjusted = pos + c->offset;
    int i;
    if (p->mode == DEMO) adjusted = (adjusted % 24000 + 24000) % 24000;
    i = line_at(&p->book, adjusted);
    f.track = track_seed(&p->song, c);
    f.generation = c->generation;
    f.line = i;
    if (p->mode == IDLE) {
        COPY(f.status, L"待机 · 等待播放器");
        COPY(f.main, L"无限歌词 · 强兼复古版");
        COPY(f.sub, L"右键托盘或歌词，选择离线试音");
    } else {
        FMT(f.status, L"%ls · %ls%ls%ls%ls", p->song.player, p->song.title,
            *p->song.artist ? L" - " : L"", p->song.artist, p->paused ? L"（暂停）" : L"");
        if (i >= 0) {
            COPY(f.main, p->book.v[i].a);
            COPY(f.sub, p->book.v[i].b);
        } else {
            COPY(f.main, p->song.title);
            if (p->mode == LOCAL && !p->book.n) COPY(f.sub, L"未找到时间轴，请检查编码和文件大小");
            else if (p->fetching) COPY(f.sub, L"正在找词，老伙计稍等一下…");
            else if (p->mode == CAPTION && !p->book.n) COPY(f.sub, L"未匹配到歌词，可从托盘载入 LRC");
            else COPY(f.sub, p->song.artist);
        }
        if (!p->paused) {
            if (i + 1 < p->book.n) wait = (DWORD)(p->book.v[i+1].ms - adjusted);
            else if (p->mode == DEMO) wait = (DWORD)(24000 - adjusted);
        }
    }
    publish(c, &f);
    if (c->source == AUTO_SOURCE || c->source == TITLE_SOURCE) {
        DWORD since = now - p->poll;
        DWORD delay = since < p->interval ? p->interval - since : 1;
        if (delay < wait) wait = delay;
    }
    return wait;
}
static DWORD WINAPI sync_worker(void *arg)
{
    WSADATA data;
    BOOL winsock = WSAStartup(MAKEWORD(2, 2), &data) == 0;
    HANDLE events[] = {stop_event, wake_event};
    Playback p = {0};
    unsigned generation = 0;
    (void)arg;
    while (!stopping()) {
        Control c;
        DWORD wait, now;
        EnterCriticalSection(&lock);
        c = control;
        LeaveCriticalSection(&lock);
        if (generation != c.generation) {
            generation = c.generation;
            reset_playback(&p, &c);
        }
        now = GetTickCount();
        if (c.source == AUTO_SOURCE || c.source == TITLE_SOURCE) {
            if (now - p.poll >= p.interval) poll_player(&p, &c, winsock);
            if (p.mode == CAPTION && take_online(&p.book)) p.fetching = FALSE;
        }
        if (p.mode != SPLAYER && c.paused != p.paused) {
            now = GetTickCount();
            p.song.pos = position_at(&p, now);
            p.anchor = now;
            p.paused = c.paused;
        }
        wait = render_state(&p, &c);
        if (WaitForMultipleObjects(2, events, FALSE, wait) == WAIT_OBJECT_0) break;
    }
    clear_book(&p.book);
    if (winsock) WSACleanup();
    return 0;
}

/* Everything below lives on the UI thread. */
typedef struct { int x, y, font, solid, locked, display, art; } Settings;
typedef struct { Frame lines[3]; int count; } ArtStack;
static Settings cfg;
static WCHAR ini[MAX_PATH];
static ArtStack stage;
static BOOL temporary_art, art_active;
static HICON app_icon;
static UINT taskbar_created;
static BOOL tray_ok;
static const int sizes[] = {22, 30, 40, 52};

static BOOL writable_ini(const WCHAR *dir)
{
    HANDLE h;
    if (FAILED(FMT(ini, L"%ls\\wuxian_legacy.ini", dir))) return FALSE;
    h = CreateFileW(ini, GENERIC_WRITE, FILE_SHARE_READ, NULL, OPEN_ALWAYS,
                    FILE_ATTRIBUTE_NORMAL, NULL);
    if (h == INVALID_HANDLE_VALUE) return FALSE;
    CloseHandle(h);
    return TRUE;
}
static void load_settings(void)
{
    WCHAR dir[MAX_PATH], *slash;
    DWORD n = GetModuleFileNameW(NULL, dir, (DWORD)COUNT(dir));
    BOOL ok = FALSE;
    if (n && n < COUNT(dir) && (slash = wcsrchr(dir, L'\\')) != NULL) {
        *slash = 0;
        ok = writable_ini(dir);
    }
    if (!ok && SUCCEEDED(SHGetFolderPathW(NULL, CSIDL_APPDATA | CSIDL_FLAG_CREATE, NULL, 0, dir)) &&
        SUCCEEDED(CAT(dir, L"\\WuxianLyric"))) {
        CreateDirectoryW(dir, NULL);
        ok = writable_ini(dir);
    }
    cfg.x = cfg.y = INT_MIN;
    cfg.font = 1;
    if (!ok) { ini[0] = 0; return; }
    cfg.x = (int)GetPrivateProfileIntW(L"legacy", L"x", INT_MIN, ini);
    cfg.y = (int)GetPrivateProfileIntW(L"legacy", L"y", INT_MIN, ini);
    cfg.font = bound((int)GetPrivateProfileIntW(L"legacy", L"font", 1, ini), 0, 3);
    cfg.art = !!GetPrivateProfileIntW(L"legacy", L"art", 0, ini);
    cfg.solid = !!GetPrivateProfileIntW(L"legacy", L"solid", 0, ini);
    cfg.locked = !!GetPrivateProfileIntW(L"legacy", L"locked", 0, ini);
    cfg.display = bound((int)GetPrivateProfileIntW(L"legacy", L"display", 0, ini), 0, 2);
}
static void save_int(const WCHAR *key, int value)
{
    WCHAR text[32];
    FMT(text, L"%d", value);
    WritePrivateProfileStringW(L"legacy", key, text, ini);
}
static void save_settings(void)
{
    if (!*ini || temporary_art) return;
    if (cfg.x != INT_MIN && cfg.y != INT_MIN) {
        save_int(L"x", cfg.x);
        save_int(L"y", cfg.y);
    }
    save_int(L"art", cfg.art);
    save_int(L"font", cfg.font);
    save_int(L"solid", cfg.solid);
    save_int(L"locked", cfg.locked);
    save_int(L"display", cfg.display);
}
static RECT work_area(POINT pt)
{
    MONITORINFO info;
    RECT r = {0, 0, 320, 240};
    memset(&info, 0, sizeof(info));
    info.cbSize = sizeof(info);
    if (GetMonitorInfoW(MonitorFromPoint(pt, MONITOR_DEFAULTTONEAREST), &info)) return info.rcWork;
    SystemParametersInfoW(SPI_GETWORKAREA, 0, &r, 0);
    return r;
}
static SIZE bar_size(int w, int h, int font, BOOL dual)
{
    SIZE s;
    int width = bound(w, 1, 32768), height = bound(h, 1, 32768);
    s.cx = bound(width - (width < 800 ? 16 : width / 10), 1, 2560);
    s.cy = bound(font + (dual ? font * 3 / 4 + 5 : 0) + 18, 1, height > 16 ? height - 16 : 1);
    return s;
}
static void position_window(HWND hwnd)
{
    BOOL reset = cfg.x < -65535 || cfg.y < -65535 || cfg.x > 65535 || cfg.y > 65535;
    POINT pt = {reset ? 0 : cfg.x, reset ? 0 : cfg.y};
    RECT r;
    SIZE s;
    if (art_active && reset) {
        RECT previous;
        if (IsWindowVisible(hwnd) && GetWindowRect(hwnd, &previous)) {
            pt.x = (previous.left + previous.right) / 2;
            pt.y = (previous.top + previous.bottom) / 2;
        } else GetCursorPos(&pt);
    }
    r = work_area(pt);
    if (art_active) {
        SetWindowPos(hwnd, HWND_TOPMOST, r.left, r.top, r.right - r.left, r.bottom - r.top, SWP_NOACTIVATE);
        return;
    }
    s = bar_size(r.right - r.left, r.bottom - r.top, sizes[cfg.font], !cfg.display);
    if (reset) {
        cfg.x = r.left + (r.right - r.left - s.cx) / 2;
        cfg.y = r.bottom - s.cy - (r.bottom - r.top) / 10;
    }
    cfg.x = bound(cfg.x, r.left, r.right - s.cx);
    cfg.y = bound(cfg.y, r.top, r.bottom - s.cy);
    SetWindowPos(hwnd, HWND_TOPMOST, cfg.x, cfg.y, s.cx, s.cy, SWP_NOACTIVATE);
}
static void apply_style(HWND hwnd)
{
    LONG ex = WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_NOACTIVATE;
    BOOL art = cfg.art && tray_ok;
    BOOL switching = art != art_active;
    BOOL reshow = switching && IsWindowVisible(hwnd);
    /* Never stretch an opaque bar over the desktop, even during a mode switch. */
    if (reshow) ShowWindow(hwnd, SW_HIDE);
    if (switching) {
        stage.count = stage.count ? 1 : 0;
        SetWindowLongW(hwnd, GWL_EXSTYLE, ex);
    }
    if (art || !cfg.solid || cfg.locked) ex |= WS_EX_LAYERED;
    if (art || cfg.locked) ex |= WS_EX_TRANSPARENT;
    SetWindowLongW(hwnd, GWL_EXSTYLE, ex);
    if (art || !cfg.solid) {
        BOOL keyed = SetLayeredWindowAttributes(hwnd, KEY_RGB, 255, LWA_COLORKEY);
        if (art && (!keyed || !(GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TRANSPARENT))) {
            /* Driver cannot key a layered window. Fall back to a small bar. */
            art = FALSE;
            if (!cfg.locked) SetWindowLongW(hwnd, GWL_EXSTYLE, ex & ~WS_EX_TRANSPARENT);
        }
    } else if (cfg.locked) {
        SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA);
    }
    art_active = art;
    position_window(hwnd);
    InvalidateRect(hwnd, NULL, FALSE);
    if (reshow) ShowWindow(hwnd, SW_SHOWNOACTIVATE);
}
static void text_line(HDC dc, const WCHAR *text, RECT r, int px, COLORREF color)
{
    HFONT font = NULL;
    HGDIOBJ prev = NULL;
    SIZE extent;
    int tries;
    RECT shadow = r;
    const UINT flags = DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX | DT_END_ELLIPSIS;
    if (!text || !*text || r.right <= r.left || r.bottom <= r.top) return;
    px = bound(px, 9, max(9, r.bottom - r.top));
    for (tries = 0; tries < 2; ++tries) {
        font = CreateFontW(-px, 0, 0, 0, FW_BOLD, FALSE, FALSE, FALSE, DEFAULT_CHARSET,
                           OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS,
                           cfg.solid ? ANTIALIASED_QUALITY : NONANTIALIASED_QUALITY,
                           DEFAULT_PITCH | FF_DONTCARE, L"Microsoft YaHei");
        if (!font) break;
        prev = SelectObject(dc, font);
        if (tries || px <= 10 || !GetTextExtentPoint32W(dc, text, (int)wcslen(text), &extent) ||
            extent.cx <= r.right - r.left) break;
        SelectObject(dc, prev);
        DeleteObject(font);
        font = NULL;
        px = max(10, MulDiv(px, r.right - r.left, extent.cx));
    }
    OffsetRect(&shadow, 1, 1);
    SetTextColor(dc, RGB(6, 7, 12));
    DrawTextW(dc, text, -1, &shadow, flags);
    SetTextColor(dc, color);
    DrawTextW(dc, text, -1, &r, flags);
    if (font) {
        SelectObject(dc, prev);
        DeleteObject(font);
    }
}
/* One UI-owned stack. Playback metadata may change without advancing a line. */
static BOOL present_frame(ArtStack *stack, const Frame *next, BOOL art)
{
    Frame *old = stack->lines;
    BOOL new_song = !stack->count || old->track != next->track ||
                    old->generation != next->generation;
    BOOL step = old->line != next->line;
    BOOL changed = wcscmp(old->main, next->main) || wcscmp(old->sub, next->sub);
    /* Never promote a title, loading message or pre-seek line to history. */
    if (!art || new_song || !*next->main || next->line < 0 || old->line < 0 ||
        (step && next->line != old->line + 1)) {
        stack->count = 1;
    } else if (step) {
        if (stack->count < (int)COUNT(stack->lines)) ++stack->count;
        memmove(old + 1, old, (stack->count - 1) * sizeof(*old));
    }
    *old = *next;
    return changed || (art && (new_song || step));
}

/* Clockwise screen Y is down. Positive GDI escapement rotates the baseline
   toward the upper right. The second column of this rotation is its normal. */
static POINT art_rotate(int x, int y, int degrees)
{
    static const int trig[17][2] = {
        {100000,0}, {99985,1745}, {99939,3490}, {99863,5234}, {99756,6976},
        {99619,8716}, {99452,10453}, {99255,12187}, {99027,13917}, {98769,15643},
        {98481,17365}, {98163,19081}, {97815,20791}, {97437,22495}, {97030,24192},
        {96593,25882}, {96126,27564}
    };
    int a = abs(degrees), c = trig[a][0], s = degrees < 0 ? -trig[a][1] : trig[a][1];
    POINT p = {MulDiv(x, c, 100000) + MulDiv(y, s, 100000),
               MulDiv(y, c, 100000) - MulDiv(x, s, 100000)};
    return p;
}

typedef struct {
    WCHAR text[LYRIC_LEN];
    int px, width, height, ascent;
    POINT base;
} ArtRow;

typedef struct {
    ArtRow rows[2];
    int count, degrees;
    RECT box;
} ArtBlock;

static int CALLBACK found_face(const LOGFONTW *lf, const TEXTMETRICW *tm, DWORD type, LPARAM data)
{
    (void)lf;
    (void)tm;
    if (!(type & TRUETYPE_FONTTYPE)) return 1;
    *(BOOL *)data = TRUE;
    return 0;
}

static const WCHAR *art_face(HDC dc)
{
    static const WCHAR *const faces[] = {
        L"KaiTi", L"楷体", L"KaiTi_GB2312", L"STKaiti", L"华文楷体",
        L"FangSong", L"仿宋", L"Microsoft YaHei", L"微软雅黑", L"SimHei", L"黑体", L"SimSun", L"宋体"
    };
    static const WCHAR *chosen;
    LOGFONTW lf = {0};
    size_t i;
    if (chosen) return chosen;
    lf.lfCharSet = DEFAULT_CHARSET;
    for (i = 0; i < COUNT(faces); ++i) {
        BOOL found = FALSE;
        COPY(lf.lfFaceName, faces[i]);
        EnumFontFamiliesExW(dc, &lf, found_face, (LPARAM)&found, 0);
        if (found) return chosen = faces[i];
    }
    return chosen = L"SimSun";
}

static HFONT art_font(HDC dc, int px, int degrees)
{
    return CreateFontW(-px, 0, degrees * 10, degrees * 10, FW_BOLD, FALSE, FALSE, FALSE,
                       DEFAULT_CHARSET, OUT_TT_ONLY_PRECIS, CLIP_DEFAULT_PRECIS,
                       NONANTIALIASED_QUALITY, DEFAULT_PITCH | FF_DONTCARE, art_face(dc));
}

/* Measure along the unrotated baseline. Only elide after reaching the minimum
   legible size, and never leave half a UTF-16 surrogate in the visible prefix. */
static BOOL measure_art_row(HDC dc, ArtRow *row, const WCHAR *text, int px, int limit)
{
    HFONT font = art_font(dc, px, 0);
    HGDIOBJ old;
    TEXTMETRICW tm;
    SIZE extent, dots;
    int len;
    BOOL ok = FALSE;
    if (!font) return FALSE;
    old = SelectObject(dc, font);
    if (!old) { DeleteObject(font); return FALSE; }
    COPY(row->text, text);
    len = (int)wcslen(row->text);
    if (!GetTextMetricsW(dc, &tm) || !GetTextExtentPoint32W(dc, row->text, len, &extent)) goto done;
    if (limit && extent.cx > limit) {
        int fit = 0;
        if (!GetTextExtentPoint32W(dc, L"…", 1, &dots) ||
            !GetTextExtentExPointW(dc, row->text, len, max(0, limit - dots.cx), &fit, NULL, &extent))
            goto done;
        fit = bound(fit, 0, LYRIC_LEN - 2);
        if (fit && row->text[fit-1] >= 0xd800 && row->text[fit-1] <= 0xdbff) --fit;
        row->text[fit] = L'…';
        row->text[fit+1] = 0;
        if (!GetTextExtentPoint32W(dc, row->text, fit + 1, &extent)) goto done;
    }
    row->px = px;
    row->width = extent.cx;
    row->height = max(tm.tmHeight, extent.cy);
    row->ascent = tm.tmAscent;
    ok = TRUE;
done:
    SelectObject(dc, old);
    DeleteObject(font);
    return ok;
}

static POINT art_corner(const ArtRow *row, int degrees, int corner)
{
    POINT p = art_rotate((corner & 1) ? row->width : 0,
                         ((corner & 2) ? row->height : 0) - row->ascent, degrees);
    p.x += row->base.x;
    p.y += row->base.y;
    return p;
}

/* Center both baselines on a common normal. Union all eight corners rather
   than reserving a diagonal for the longest line twice. */
static void art_bounds(ArtBlock *block)
{
    int r, corner, top = 0, pad = 6 + block->rows[0].px / 8;
    RECT *box = &block->box;
    for (r = 0; r < block->count; ++r) {
        ArtRow *row = &block->rows[r];
        row->base = art_rotate(-row->width / 2, top + row->ascent, block->degrees);
        for (corner = 0; corner < 4; ++corner) {
            POINT p = art_corner(row, block->degrees, corner);
            if (!r && !corner) SetRect(box, p.x, p.y, p.x, p.y);
            box->left = min(box->left, p.x);
            box->right = max(box->right, p.x);
            box->top = min(box->top, p.y);
            box->bottom = max(box->bottom, p.y);
        }
        top += row->height + max(2, row->px / 9);
    }
    InflateRect(box, pad, pad);
}

static BOOL art_layout(HDC dc, ArtBlock *block, const Frame *frame, int depth,
                       int display, int font_px, int w, int h)
{
    static const int scale[] = {100, 78, 62};
    const WCHAR *primary = display == 2 && *frame->sub ? frame->sub : frame->main;
    DWORD index = (DWORD)max(0, frame->line);
    DWORD seed = frame->track ^ ((index + 1u) * 2654435761u);
    int lane, y0, y1, angle, sign, px, bw, bh, dx, dy, r;
    int min_px = 12 - depth;
    if (!*primary || w < 64 || h < 96) return FALSE;
    seed ^= seed >> 16;
    seed *= 2246822519u;
    seed ^= seed >> 13;
    /* Each group of three consecutive lines occupies three different bands.
       A line keeps its band when it recedes, including repeated lyrics. */
    lane = (int)((index + frame->track % 3u) % 3u);
    y0 = h * lane / 3;
    y1 = h * (lane + 1) / 3;
    angle = w < 520 ? 3 + (int)(seed % 6u) : 6 + (int)(seed % 11u);
    sign = (index ^ frame->track) & 1u ? -1 : 1;
    px = MulDiv(font_px, w < 520 ? 100 : 140, 100);
    px = max(min_px, MulDiv(px, scale[depth], 100));
    block->count = !display && *frame->sub ? 2 : 1;
    for (;;) {
        int limit = px == min_px ? min(w - 20, (y1 - y0) * 14) : 0;
        if (!measure_art_row(dc, &block->rows[0], primary, px, limit)) return FALSE;
        if (block->count == 2 && !measure_art_row(dc, &block->rows[1], frame->sub,
                                                  max(9, px * 7 / 10), limit)) return FALSE;
        block->degrees = sign * angle;
        art_bounds(block);
        bw = block->box.right - block->box.left;
        bh = block->box.bottom - block->box.top;
        if (bw <= w && bh <= y1 - y0) break;
        if (px > min_px) {
            int fit = min(MulDiv(px, w, bw), MulDiv(px, y1 - y0, bh));
            px = max(min_px, min(px - 1, fit));
        } else if (angle > 1) {
            --angle;
        } else return FALSE;
    }
    dx = MulDiv(w - bw, 10 + (int)((seed >> 8) % 81u), 100) - block->box.left;
    dy = y0 + MulDiv(y1 - y0 - bh, 20 + (int)((seed >> 17) % 61u), 100) - block->box.top;
    OffsetRect(&block->box, dx, dy);
    for (r = 0; r < block->count; ++r) {
        block->rows[r].base.x += dx;
        block->rows[r].base.y += dy;
    }
    return TRUE;
}

static void draw_art_block(HDC dc, const ArtBlock *block, int depth, int top)
{
    static const COLORREF inks[3][2] = {
        {RGB(255,249,224), RGB(255,211,138)},
        {RGB(201,180,216), RGB(182,160,199)},
        {RGB(149,124,169), RGB(133,110,156)}
    };
    static const int outline[][2] = {{-1,0}, {1,0}, {0,-1}, {0,1}};
    int r;
    for (r = 0; r < block->count; ++r) {
        const ArtRow *row = &block->rows[r];
        HFONT font = art_font(dc, row->px, block->degrees);
        HGDIOBJ old;
        int x = row->base.x, y = row->base.y - top, n = (int)wcslen(row->text);
        size_t i;
        if (!font) continue;
        old = SelectObject(dc, font);
        if (!old) { DeleteObject(font); continue; }
        SetTextColor(dc, RGB(33,19,49));
        TextOutW(dc, x + 2, y + 3, row->text, n);
        for (i = 0; i < COUNT(outline); ++i) {
            if (!depth && i == 3) SetTextColor(dc, RGB(153,92,44));
            TextOutW(dc, x + outline[i][0], y + outline[i][1], row->text, n);
        }
        SetTextColor(dc, inks[depth][r]);
        TextOutW(dc, x, y, row->text, n);
        SelectObject(dc, old);
        DeleteObject(font);
    }
}

/* Double-buffer one horizontal strip at a time. Even a 3840-wide 32-bit
   desktop uses less than 2 MiB of scratch bitmap, released after this paint. */
static void paint_art(HDC screen, const RECT *client, const RECT *dirty)
{
    ArtBlock blocks[3];
    BOOL placed[3] = {FALSE};
    int w = client->right, h = client->bottom, depth, y, rows = min(h, 128);
    HDC mem;
    HBITMAP bmp;
    HGDIOBJ old;
    if (w <= 0 || h <= 0) return;
    mem = CreateCompatibleDC(screen);
    bmp = mem ? CreateCompatibleBitmap(screen, w, rows) : NULL;
    old = bmp ? SelectObject(mem, bmp) : NULL;
    if (!old) {
        if (mem) DeleteDC(mem);
        if (bmp) DeleteObject(bmp);
        mem = screen;
        rows = h;
    }
    SetTextAlign(mem, TA_LEFT | TA_BASELINE | TA_NOUPDATECP);
    SetBkMode(mem, TRANSPARENT);
    SetDCBrushColor(mem, KEY_RGB);
    for (depth = 0; depth < stage.count; ++depth)
        placed[depth] = art_layout(mem, &blocks[depth], &stage.lines[depth], depth, cfg.display,
                                   sizes[cfg.font], w, h);
    for (y = old ? dirty->top : 0; y < dirty->bottom; y += rows) {
        RECT strip = {0, 0, w, min(rows, h - y)};
        FillRect(mem, &strip, (HBRUSH)GetStockObject(DC_BRUSH));
        for (depth = stage.count - 1; depth >= 0; --depth)
            if (placed[depth] && blocks[depth].box.bottom > y && blocks[depth].box.top < y + strip.bottom)
                draw_art_block(mem, &blocks[depth], depth, y);
        if (old) BitBlt(screen, 0, y, w, strip.bottom, mem, 0, 0, SRCCOPY);
    }
    if (old) {
        SelectObject(mem, old);
        DeleteObject(bmp);
        DeleteDC(mem);
    }
}

static void paint(HWND hwnd)
{
    PAINTSTRUCT ps;
    RECT r, top, bottom;
    HDC screen = BeginPaint(hwnd, &ps), mem;
    HBITMAP bmp;
    HGDIOBJ old = NULL;
    HBRUSH brush = (HBRUSH)GetStockObject(DC_BRUSH);
    const Frame *current = &stage.lines[0];
    BOOL dual = !cfg.display && current->sub[0];
    const WCHAR *main_text = cfg.display == 2 && current->sub[0] ? current->sub : current->main;
    int px = sizes[cfg.font];
    GetClientRect(hwnd, &r);
    if (art_active) {
        paint_art(screen, &r, &ps.rcPaint);
        EndPaint(hwnd, &ps);
        return;
    }
    mem = CreateCompatibleDC(screen);
    bmp = mem ? CreateCompatibleBitmap(screen, r.right, r.bottom) : NULL;
    if (bmp) old = SelectObject(mem, bmp);
    if (!old) {
        if (mem) DeleteDC(mem);
        if (bmp) DeleteObject(bmp);
        bmp = NULL;
        mem = screen;
    }
    SetDCBrushColor(mem, cfg.solid ? RGB(16,17,24) : KEY_RGB);
    FillRect(mem, &r, brush);
    if (cfg.solid) {
        SetDCBrushColor(mem, RGB(230,169,204));
        FrameRect(mem, &r, brush);
    }
    SetBkMode(mem, TRANSPARENT);
    top = r;
    InflateRect(&top, -6, -4);
    bottom = top;
    if (dual) {
        top.bottom = top.top + (top.bottom - top.top) * 56 / 100;
        bottom.top = top.bottom;
    }
    text_line(mem, main_text, top, px, RGB(255,248,224));
    if (dual) text_line(mem, current->sub, bottom, px * 3 / 4, RGB(255,192,224));
    if (bmp) {
        BitBlt(screen, 0, 0, r.right, r.bottom, mem, 0, 0, SRCCOPY);
        SelectObject(mem, old);
        DeleteObject(bmp);
        DeleteDC(mem);
    }
    EndPaint(hwnd, &ps);
}

static void health(HWND hwnd)
{
    typedef BOOL (WINAPI *WowFn)(HANDLE, PBOOL);
    typedef LONG (WINAPI *VersionFn)(OSVERSIONINFOW *);
    union { FARPROC proc; WowFn fn; } wow;
    union { FARPROC proc; VersionFn fn; } version;
    OSVERSIONINFOW os;
    MEMORYSTATUSEX ram;
    PROCESS_MEMORY_COUNTERS pm;
    WCHAR report[1024], ver[128] = L"未知", physical[96] = L"未知", working[64] = L"未知";
    const WCHAR *opinion = L"机器有年头，歌词没代沟。";
    const WCHAR *arch = L"系统位数未知";
    BOOL emulated = FALSE;
    memset(&os, 0, sizeof(os));
    os.dwOSVersionInfoSize = sizeof(os);
    version.proc = GetProcAddress(GetModuleHandleW(L"ntdll.dll"), "RtlGetVersion");
    if (version.proc && version.fn(&os) == 0)
        FMT(ver, L"Windows %lu.%lu.%lu %ls", os.dwMajorVersion, os.dwMinorVersion, os.dwBuildNumber, os.szCSDVersion);
    wow.proc = GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "IsWow64Process");
    if (wow.proc && wow.fn(GetCurrentProcess(), &emulated))
        arch = emulated ? L"64 位系统 · WOW64" : L"32 位系统";
    memset(&ram, 0, sizeof(ram));
    ram.dwLength = sizeof(ram);
    if (GlobalMemoryStatusEx(&ram)) {
        FMT(physical, L"%lu MiB，可用 %lu MiB", (DWORD)(ram.ullTotalPhys >> 20), (DWORD)(ram.ullAvailPhys >> 20));
        if (ram.ullTotalPhys <= 600ULL * 1024 * 1024) opinion = L"半个 G 也要追星，八芒星申请轻装上阵！";
        else if (ram.ullTotalPhys > 4ULL * 1024 * 1024 * 1024) opinion = L"这台机器来强兼区，多少有点满级回新手村。";
    }
    if (GetProcessMemoryInfo(GetCurrentProcess(), &pm, sizeof(pm)))
        FMT(working, L"%lu KiB（当前工作集）", (DWORD)(pm.WorkingSetSize / 1024));
    FMT(report, L"%ls · %ls\n物理内存  %ls\n本进程  %ls\n主屏幕  %d × %d\n"
        L"绘制  GDI · %ls\n应用自建 GPU 纹理 / FBO  0 MB\n系统显示缓冲另计\n\n强兼评价  %ls",
        ver, arch, physical, working, GetSystemMetrics(SM_CXSCREEN), GetSystemMetrics(SM_CYSCREEN),
        art_active ? L"艺术提词 · 全屏斜排" : cfg.solid ? L"深色实体条" : L"色键透明纯字", opinion);
    MessageBoxW(hwnd, report, TITLE L" · 体检单", MB_OK | MB_ICONINFORMATION | MB_TOPMOST);
}
static BOOL tray(HWND hwnd, DWORD op)
{
    NOTIFYICONDATAW ni;
    memset(&ni, 0, sizeof(ni));
    ni.cbSize = NOTIFYICONDATAW_V2_SIZE;
    ni.hWnd = hwnd;
    ni.uID = 1;
    ni.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP;
    ni.uCallbackMessage = WM_TRAY;
    ni.hIcon = app_icon;
    COPY(ni.szTip, TITLE L" · 双击锁定/解锁，右键打开菜单");
    return Shell_NotifyIconW(op, &ni);
}
enum {
    LOCK_BAR = 100, STYLE_TEXT, STYLE_SOLID, CHOOSE, DEMO_CMD, AUTO_CMD, TITLE_CMD,
    OFFSET_EARLY, OFFSET_LATE, OFFSET_ZERO, CHECK_PC, QUIT_CMD, RESTART, PAUSE_CMD, ART_CMD,
    SIZE_BASE = 200, MODE_BASE = 210
};
static void choose_file(HWND hwnd)
{
    OPENFILENAMEW of;
    WCHAR name[MAX_PATH] = L"";
    memset(&of, 0, sizeof(of));
    of.lStructSize = sizeof(of);
    of.hwndOwner = hwnd;
    of.lpstrFile = name;
    of.nMaxFile = (DWORD)COUNT(name);
    of.lpstrFilter = L"LRC 同步歌词 (*.lrc)\0*.lrc\0所有文件\0*.*\0";
    of.Flags = OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR | OFN_HIDEREADONLY;
    if (!GetOpenFileNameW(&of)) return;
    EnterCriticalSection(&lock);
    COPY(control.file, name);
    control.source = LOCAL_SOURCE;
    control.paused = FALSE;
    ++control.generation;
    LeaveCriticalSection(&lock);
    SetEvent(wake_event);
}
static void command(HWND hwnd, UINT cmd)
{
    if (cmd == QUIT_CMD) { DestroyWindow(hwnd); return; }
    if (cmd == CHECK_PC) { health(hwnd); return; }
    if (cmd == CHOOSE) { choose_file(hwnd); return; }
    if (cmd == ART_CMD) {
        if (!tray_ok) return;
        temporary_art = FALSE;
        cfg.art = !cfg.art;
    } else if (cmd == LOCK_BAR) {
        if (art_active) return;
        cfg.locked = tray_ok && !cfg.locked;
    }
    else if (cmd == STYLE_TEXT || cmd == STYLE_SOLID) cfg.solid = cmd == STYLE_SOLID;
    else if (cmd >= SIZE_BASE && cmd < SIZE_BASE + 4) cfg.font = (int)cmd - SIZE_BASE;
    else if (cmd >= MODE_BASE && cmd < MODE_BASE + 3) cfg.display = (int)cmd - MODE_BASE;
    else {
        EnterCriticalSection(&lock);
        switch (cmd) {
        case AUTO_CMD: case TITLE_CMD: case DEMO_CMD: case RESTART:
            if (cmd != RESTART) control.source = cmd == AUTO_CMD ? AUTO_SOURCE :
                cmd == TITLE_CMD ? TITLE_SOURCE : DEMO_SOURCE;
            control.paused = FALSE;
            ++control.generation;
            break;
        case PAUSE_CMD: control.paused = !control.paused; break;
        case OFFSET_EARLY: control.offset = min(60000, control.offset + 500); break;
        case OFFSET_LATE: control.offset = max(-60000, control.offset - 500); break;
        case OFFSET_ZERO: control.offset = 0; break;
        default: break;
        }
        LeaveCriticalSection(&lock);
        SetEvent(wake_event);
        return;
    }
    apply_style(hwnd);
    save_settings();
}
static void item(HMENU menu, UINT id, const WCHAR *s, BOOL checked)
{
    AppendMenuW(menu, MF_STRING | (checked ? MF_CHECKED : MF_UNCHECKED), id, s);
}
static void menu_at(HWND hwnd, POINT pt)
{
    static const WCHAR *const font_names[] = {L"小 (22)", L"中 (30)", L"大 (40)", L"特大 (52)"};
    static const WCHAR *const modes[] = {L"双语", L"仅原文", L"仅译文"};
    HMENU menu = CreatePopupMenu(), fonts = CreatePopupMenu(), display = CreatePopupMenu();
    HMENU offsets = CreatePopupMenu(), styles = CreatePopupMenu(), source = CreatePopupMenu();
    Control c;
    WCHAR label[96];
    int i;
    UINT cmd;
    EnterCriticalSection(&lock);
    c = control;
    LeaveCriticalSection(&lock);
    COPY(label, stage.lines[0].status[0] ? stage.lines[0].status : L"正在连接…");
    for (i = 0; label[i]; ++i) if (label[i] == L'&' || label[i] < 32) label[i] = L' ';
    AppendMenuW(menu, MF_GRAYED | MF_STRING, 0, label);
    item(menu, ART_CMD, L"✨ 艺术提词模式（全屏斜排）", cfg.art);
    if (art_active)
        AppendMenuW(menu, MF_GRAYED | MF_STRING, 0, L"艺术模式始终点击穿透");
    else
        item(menu, LOCK_BAR, cfg.locked ? L"🔓 解锁拖动位置" : L"🔒 锁定点击穿透", FALSE);
    item(styles, STYLE_TEXT, L"透明纯字", !cfg.solid);
    item(styles, STYLE_SOLID, L"深色实体条（免 Aero）", cfg.solid);
    AppendMenuW(menu, MF_POPUP, (UINT_PTR)styles, art_active ? L"🎨 经典条样式" : L"🎨 样式");
    for (i = 0; i < 4; ++i) item(fonts, SIZE_BASE + i, font_names[i], cfg.font == i);
    AppendMenuW(menu, MF_POPUP, (UINT_PTR)fonts, L"🔤 字号");
    for (i = 0; i < 3; ++i) item(display, MODE_BASE + i, modes[i], cfg.display == i);
    AppendMenuW(menu, MF_POPUP, (UINT_PTR)display, L"🌐 显示");
    item(offsets, OFFSET_EARLY, L"提前 0.5 秒", FALSE);
    item(offsets, OFFSET_LATE, L"延后 0.5 秒", FALSE);
    item(offsets, OFFSET_ZERO, L"重置偏移", !c.offset);
    FMT(label, L"⏱ 歌词偏移（%+d ms）", c.offset);
    AppendMenuW(menu, MF_POPUP, (UINT_PTR)offsets, label);
    item(source, AUTO_CMD, L"自动 · SPlayer 优先，其次窗口标题", c.source == AUTO_SOURCE);
    item(source, TITLE_CMD, L"仅识别经典播放器窗口标题", c.source == TITLE_SOURCE);
    item(source, RESTART, L"重新同步 / 从头计时", FALSE);
    if (c.source != AUTO_SOURCE) item(source, PAUSE_CMD, c.paused ? L"恢复计时" : L"暂停计时", c.paused);
    AppendMenuW(menu, MF_POPUP, (UINT_PTR)source, L"同步来源与计时");
    item(menu, CHOOSE, L"📂 载入本地 .lrc 歌词…", c.source == LOCAL_SOURCE);
    item(menu, DEMO_CMD, L"🎵 强兼试音演示（离线可用）", c.source == DEMO_SOURCE);
    item(menu, CHECK_PC, L"🩺 本机强兼体检", FALSE);
    item(menu, QUIT_CMD, L"❌ 退出无限歌词（强兼版）", FALSE);
    SetForegroundWindow(hwnd);
    cmd = (UINT)TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY,
                              pt.x, pt.y, 0, hwnd, NULL);
    DestroyMenu(menu);
    PostMessageW(hwnd, WM_NULL, 0, 0);
    if (cmd) command(hwnd, cmd);
}

static void install_tray(HWND hwnd)
{
    tray_ok = tray(hwnd, NIM_ADD);
    if (tray_ok) {
        KillTimer(hwnd, 1);
        if (cfg.art && !art_active && IsWindowVisible(hwnd)) apply_style(hwnd);
    }
    else {
        /* A missing shell must not leave the user with an unclickable bar. */
        if (cfg.locked || art_active) {
            cfg.locked = FALSE;
            apply_style(hwnd);
        }
        SetTimer(hwnd, 1, 4000, NULL);
    }
}
static LRESULT CALLBACK window_proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp)
{
    POINT pt;
    RECT r;
    if (taskbar_created && msg == taskbar_created) {
        install_tray(hwnd);
        return 0;
    }
    switch (msg) {
    case WM_TIMER:
        if (wp == 1 && !tray_ok) install_tray(hwnd);
        return 0;
    case WM_LINE: {
        BOOL changed = FALSE;
        EnterCriticalSection(&lock);
        posted = FALSE;
        if (pending_generation == control.generation) {
            changed = present_frame(&stage, &pending, art_active);
        }
        LeaveCriticalSection(&lock);
        if (changed) InvalidateRect(hwnd, NULL, FALSE);
        return 0;
    }
    case WM_TRAY:
        if (lp == WM_LBUTTONDBLCLK) command(hwnd, LOCK_BAR);
        else if (lp == WM_RBUTTONUP && GetCursorPos(&pt)) menu_at(hwnd, pt);
        return 0;
    case WM_RBUTTONUP:
        if (!art_active && !cfg.locked && GetCursorPos(&pt)) menu_at(hwnd, pt);
        return 0;
    case WM_NCHITTEST:
        return (art_active || cfg.locked) ? HTTRANSPARENT : HTCLIENT;
    case WM_LBUTTONDOWN:
        if (!art_active && !cfg.locked && GetCursorPos(&pt)) {
            ReleaseCapture();
            SendMessageW(hwnd, WM_NCLBUTTONDOWN, HTCAPTION, MAKELPARAM(pt.x, pt.y));
        }
        return 0;
    case WM_MOVING: {
        RECT *box = (RECT *)lp;
        if (art_active) return FALSE;
        int w = box->right - box->left, h = box->bottom - box->top;
        if (!GetCursorPos(&pt)) return FALSE;
        r = work_area(pt);
        box->left = bound(box->left, r.left, max(r.left, r.right - w));
        box->top = bound(box->top, r.top, max(r.top, r.bottom - h));
        box->right = box->left + w;
        box->bottom = box->top + h;
        return TRUE;
    }
    case WM_EXITSIZEMOVE:
        if (!art_active && GetWindowRect(hwnd, &r)) {
            cfg.x = r.left;
            cfg.y = r.top;
            position_window(hwnd);
            save_settings();
        }
        return 0;
    case WM_DISPLAYCHANGE:
    case WM_SETTINGCHANGE:
        position_window(hwnd);
        InvalidateRect(hwnd, NULL, FALSE);
        return 0;
    case WM_ERASEBKGND: return 1;
    case WM_PAINT: paint(hwnd); return 0;
    case WM_CLOSE: DestroyWindow(hwnd); return 0;
    case WM_DESTROY:
        SetEvent(stop_event);
        if (tray_ok) tray(hwnd, NIM_DELETE);
        save_settings();
        PostQuitMessage(0);
        return 0;
    }
    return DefWindowProcW(hwnd, msg, wp, lp);
}

/* This path never creates a window, starts a network stack or touches the INI. */
static void log_test(const char *line)
{
    DWORD n;
    HANDLE out = GetStdHandle(STD_OUTPUT_HANDLE);
    if (!out || out == INVALID_HANDLE_VALUE || !WriteFile(out, line, (DWORD)strlen(line), &n, NULL))
        OutputDebugStringA(line);
}
#define CHECK(expr, label) do { if (!(expr)) { ++failed; log_test("FAIL " label "\r\n"); } } while (0)
static BOOL test_art_stack(void)
{
    ArtStack stack = {0};
    Frame f = {0};
    int i;
    COPY(f.main, L"同一句，也要有自己的位置");
    for (i = 0; i < 4; ++i) {
        f.line = i;
        if (!present_frame(&stack, &f, TRUE)) return FALSE;
    }
    if (stack.count != 3 || stack.lines[0].line != 3 ||
        stack.lines[1].line != 2 || stack.lines[2].line != 1) return FALSE;
    COPY(f.sub, L"Late translation");
    present_frame(&stack, &f, TRUE);
    if (stack.count != 3 || stack.lines[1].line != 2) return FALSE;
    ++f.track;
    ++f.line;
    present_frame(&stack, &f, TRUE);
    if (stack.count != 1) return FALSE;
    ++f.line;
    present_frame(&stack, &f, TRUE);
    present_frame(&stack, &f, FALSE);
    if (stack.count != 1) return FALSE;
    ++f.line;
    present_frame(&stack, &f, TRUE);
    f.line = -1;
    present_frame(&stack, &f, TRUE);
    return stack.count == 1;
}

static BOOL test_art_layout(int w, int h)
{
    HDC dc = CreateCompatibleDC(NULL);
    ArtBlock block;
    Frame f = {0};
    RECT boxes[3], intersection;
    int i, j, mode, r, corner, previous = 0;
    BOOL ok = FALSE;
    if (!dc) return FALSE;
    f.track = 321;
    COPY(f.main, L"八芒星亮了，老朋友！");
    COPY(f.sub, L"Hello, old friend!");
    for (i = 0; i < 3; ++i) {
        f.line = 5 - i;
        for (mode = 0; mode < 3; ++mode) {
            if (!art_layout(dc, &block, &f, i, mode, 52, w, h)) goto done;
            if (block.count != (mode ? 1 : 2) || !block.degrees ||
                abs(block.degrees) > (w < 520 ? 8 : 16)) goto done;
            if (mode == 2 && wcscmp(block.rows[0].text, f.sub)) goto done;
            if (!mode) {
                if (i && previous * block.degrees >= 0) goto done;
                previous = block.degrees;
                boxes[i] = block.box;
                for (j = 0; j < i; ++j)
                    if (IntersectRect(&intersection, &boxes[j], &boxes[i])) goto done;
                if (block.rows[1].base.y <= block.rows[0].base.y) goto done;
            }
            if (block.box.left < 0 || block.box.top < 0 ||
                block.box.right > w || block.box.bottom > h) goto done;
            for (r = 0; r < block.count; ++r) for (corner = 0; corner < 4; ++corner) {
                POINT p = art_corner(&block.rows[r], block.degrees, corner);
                if (p.x < 1 || p.y < 1 || p.x + 3 >= w || p.y + 4 >= h) goto done;
            }
        }
    }
    for (i = 0; i < LYRIC_LEN - 1; ++i) f.main[i] = L'星';
    f.main[i] = 0;
    ok = art_layout(dc, &block, &f, 0, 0, 52, w, h) && block.box.left >= 0 &&
         block.box.top >= 0 && block.box.right <= w && block.box.bottom <= h;
done:
    DeleteDC(dc);
    return ok;
}

static int self_test(void)
{
    static const char now[] =
        "{\"track\":{\"id\":77,\"title\":\"Night\",\"artists\":[{\"name\":\"Lyra\"}]},"
        "\"position\":1250,\"state\":\"playing\"}";
    static const char lyric[] =
        "{\"trackId\":77,\"lines\":[{\"startTime\":1250,\"words\":[{\"word\":\"A\"},"
        "{\"word\":\"B\"}],\"translatedLyric\":\"\\u4e2d\\u6587\"}]}";
    static const char search[] =
        "{\"result\":{\"songs\":[{\"id\":3,\"name\":\"Night\",\"artists\":[{\"name\":\"Other\"}]},"
        "{\"id\":77,\"name\":\"Night\",\"artists\":[{\"name\":\"Lyra\"}]}]}}";
    static const char response[] =
        "{\"lrc\":{\"lyric\":\"[00:01.25]A\\n[00:04.20]B\"},"
        "\"tlyric\":{\"lyric\":\"[00:01.250]C\\n[00:05.00]D\"}}";
    WCHAR lines[] = L"[00:04.20][00:09.00]Second\r\n[00:01.25]First\n[00:01.250]第一句";
    WCHAR id[32] = L"", *str;
    Book b = {0};
    Song song = {0};
    Json j;
    SIZE size;
    int failed = 0;
    AttachConsole(ATTACH_PARENT_PROCESS);
    parse_lrc(&b, lines, FALSE);
    merge_rows(&b);
    CHECK(b.n == 3 && b.v[0].ms == 1250 && !wcscmp(b.v[0].a, L"First") &&
          b.v[0].b && !wcscmp(b.v[0].b, L"第一句"), "LRC bilingual merge");
    CHECK(line_at(&b, 1249) == -1 && line_at(&b, 1250) == 0 && line_at(&b, 4199) == 0 &&
          line_at(&b, 4200) == 1 && line_at(&b, 9001) == 2, "binary search");
    clear_book(&b);
    str = decode("\xef\xbb\xbf\xe4\xb8\xad\xe6\x96\x87", 9, CP_ACP);
    CHECK(str && !wcscmp(str, L"中文"), "UTF-8 BOM");
    free(str);
    str = decode("\xe4\xb8\xad\xe6\x96\x87", 6, CP_UTF8);
    CHECK(str && !wcscmp(str, L"中文"), "UTF-8");
    free(str);
    str = decode("\xd6\xd0\xce\xc4", 4, 936);
    CHECK(str && !wcscmp(str, L"中文"), "GBK");
    free(str);
    CHECK(js_parse(&j, now, sizeof(now)-1) && parse_now(&j, &song) && song.playing &&
          song.pos == 1250 && same(song.title, L"Night") && same(song.artist, L"Lyra"), "SPlayer metadata");
    js_free(&j);
    if (js_parse(&j, lyric, sizeof(lyric)-1)) read_splayer_lines(&j, &song, &b);
    js_free(&j);
    merge_rows(&b);
    CHECK(b.n == 1 && b.v[0].ms == 1250 && same(b.v[0].a, L"AB") &&
          b.v[0].b && same(b.v[0].b, L"中文"), "SPlayer word array");
    clear_book(&b);
    CHECK(js_parse(&j, search, sizeof(search)-1) && search_id(&j, &song, id, COUNT(id)) &&
          same(id, L"77"), "NetEase song and artist");
    js_free(&j);
    if (js_parse(&j, response, sizeof(response)-1)) read_netease(&j, &b);
    js_free(&j);
    merge_rows(&b);
    CHECK(b.n == 2 && b.v[0].b && same(b.v[0].b, L"C") && !b.v[1].b, "NetEase translation timestamps");
    clear_book(&b);
    size = bar_size(480, 320, 52, TRUE);
    CHECK(size.cx == 464 && size.cy > 0 && size.cy <= 304, "480x320 bounds");
    CHECK(test_art_stack(), "three-layer art history and resets");
    CHECK(test_art_layout(480, 320), "480x320 rotated bilingual bounds");
    CHECK(test_art_layout(1920, 1080), "art layout and alternating angles");
    log_test(failed ? "Wuxian Legacy self-test FAILED\r\n" : "Wuxian Legacy self-test OK\r\n");
    return failed ? 1 : 0;
}

int WINAPI WinMain(HINSTANCE inst, HINSTANCE prev, LPSTR raw, int show)
{
    int argc = 0, i, rc = 1;
    WCHAR **argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    BOOL demo = FALSE, test = FALSE;
    HANDLE mutex, workers[2] = {NULL, NULL};
    WNDCLASSW wc;
    MSG m;
    (void)prev;
    (void)raw;
    (void)show;
    if (!argv) return 1;
    for (i = 1; i < argc; ++i) {
        if (same(argv[i], L"--self-test")) test = TRUE;
        if (same(argv[i], L"--demo")) demo = TRUE;
        if (same(argv[i], L"--art")) temporary_art = TRUE;
    }
    LocalFree(argv);
    if (test) return self_test();
    mutex = CreateMutexW(NULL, TRUE, MUTEX_NAME);
    if (!mutex) return 1;
    if (GetLastError() == ERROR_ALREADY_EXISTS) { CloseHandle(mutex); return 0; }
    InitializeCriticalSection(&lock);
    stop_event = CreateEventW(NULL, TRUE, FALSE, NULL);
    wake_event = CreateEventW(NULL, FALSE, FALSE, NULL);
    fetch_event = CreateEventW(NULL, FALSE, FALSE, NULL);
    if (!stop_event || !wake_event || !fetch_event) goto done;
    control.generation = 1;
    control.source = demo ? DEMO_SOURCE : AUTO_SOURCE;
    load_settings();
    if (temporary_art) cfg.art = 1;
    app_icon = LoadIconW(inst, MAKEINTRESOURCEW(IDI_APP_ICON));
    if (!app_icon) app_icon = LoadIconW(NULL, IDI_APPLICATION);
    taskbar_created = RegisterWindowMessageW(L"TaskbarCreated");
    memset(&wc, 0, sizeof(wc));
    wc.hInstance = inst;
    wc.lpfnWndProc = window_proc;
    wc.hCursor = LoadCursorW(NULL, IDC_ARROW);
    wc.hIcon = app_icon;
    wc.lpszClassName = L"WuxianLyricLegacyWindow";
    wc.style = CS_HREDRAW | CS_VREDRAW;
    if (!RegisterClassW(&wc)) goto done;
    window = CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
        wc.lpszClassName, TITLE, WS_POPUP, 0, 0, 1, 1, NULL, NULL, inst, NULL);
    if (!window) goto done;
    install_tray(window);
    apply_style(window);
    ShowWindow(window, SW_SHOWNOACTIVATE);
    workers[0] = CreateThread(NULL, 0, fetch_worker, NULL, 0, NULL);
    workers[1] = CreateThread(NULL, 0, sync_worker, NULL, 0, NULL);
    if (!workers[0] || !workers[1]) {
        MessageBoxW(window, L"后台线程创建失败，请检查可用内存。", TITLE, MB_ICONERROR);
        DestroyWindow(window);
    } else {
        int result;
        while ((result = GetMessageW(&m, NULL, 0, 0)) > 0) {
            TranslateMessage(&m);
            DispatchMessageW(&m);
        }
        rc = result == 0 ? 0 : 1;
        if (IsWindow(window)) DestroyWindow(window);
    }
done:
    if (stop_event) SetEvent(stop_event);
    /* A stuck legacy network provider must not keep a hidden instance alive.
       Do not destroy shared state while a worker might still reference it. */
    for (i = 0; i < 2; ++i) if (workers[i]) {
        if (WaitForSingleObject(workers[i], 1500) != WAIT_OBJECT_0) ExitProcess((UINT)rc);
        CloseHandle(workers[i]);
    }
    clear_book(&job.result);
    if (fetch_event) CloseHandle(fetch_event);
    if (wake_event) CloseHandle(wake_event);
    if (stop_event) CloseHandle(stop_event);
    DeleteCriticalSection(&lock);
    ReleaseMutex(mutex);
    CloseHandle(mutex);
    return rc;
}

"""Compact PyQt5 lyric surfaces. All playback state is supplied by the host."""
import math
import random
import time

from PyQt5.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (QBrush, QColor, QCursor, QFont, QFontMetricsF, QLinearGradient,
                         QPainter, QPainterPath, QPen, QPixmap, QRadialGradient)
from PyQt5.QtWidgets import (QAbstractSpinBox, QApplication, QButtonGroup, QCheckBox, QComboBox,
                             QFrame, QHBoxLayout, QLabel, QPushButton, QSpinBox, QToolButton,
                             QVBoxLayout, QWidget)


MODES = ('teleprompter', 'desktop_bar', 'dynamic_island')
MOTIONS = ('glide', 'typewriter', 'bounce', 'slide', 'fade', 'random')
BACKDROPS = ('glass', 'glow', 'transparent')
HOVER_MODES = ('auto_hide', 'expand', 'none')
ISLAND_MOTIONS = ('fluid', 'dissolve', 'slide', 'spring')


def _clamp01(value):
    return 0. if value <= 0. else (1. if value >= 1. else float(value))


def _ease_out_quart(t):
    x = _clamp01(t)
    return 1. - (1. - x) ** 4


def _ease_out_cubic(t):
    x = _clamp01(t)
    return 1. - (1. - x) ** 3


def _ease_in_out_sine(t):
    x = _clamp01(t)
    return .5 * (1. - math.cos(x * math.pi))


def _ease_out_back(t, overshoot=1.15):
    x = _clamp01(t) - 1.
    return 1. + (overshoot + 1.) * (x ** 3) + overshoot * (x ** 2)


def _island_motion_duration(motion):
    return {'fluid': .36, 'dissolve': .32, 'slide': .36, 'spring': .42}.get(motion, .36)


def _sample_island_motion(motion, t, travel):
    t = _clamp01(t)
    m = motion if motion in ISLAND_MOTIONS else 'fluid'
    if t >= 1.:
        return {
            'out_alpha': 0., 'out_x': 0., 'out_y': 0., 'out_scale': 1., 'out_blur_halo': 0.,
            'in_alpha': 1., 'in_x': 0., 'in_y': 0., 'in_scale': 1.,
            'in_sub_alpha': 1., 'in_sub_x': 0., 'in_sub_y': 0., 'in_sub_scale': 1.,
        }
    if m == 'dissolve':
        out_p = _clamp01(t / .55)
        out_e = _ease_in_out_sine(out_p)
        in_p = _clamp01((t - .10) / .90)
        in_e = _ease_in_out_sine(in_p)
        sub_p = _clamp01((t - .14) / .86)
        sub_e = _ease_in_out_sine(sub_p)
        return {
            'out_alpha': 1. - out_e, 'out_x': 0., 'out_y': 0.,
            'out_scale': 1. - .04 * out_e, 'out_blur_halo': math.sin(math.pi * out_p) * .10,
            'in_alpha': in_e, 'in_x': 0., 'in_y': 0., 'in_scale': .97 + .03 * in_e,
            'in_sub_alpha': sub_e, 'in_sub_x': 0., 'in_sub_y': 0., 'in_sub_scale': .97 + .03 * sub_e,
        }
    if m == 'slide':
        out_p = _clamp01(t / .52)
        out_move = _ease_out_cubic(out_p)
        in_p = _clamp01((t - .08) / .92)
        in_move = _ease_out_quart(in_p)
        sub_p = _clamp01((t - .14) / .86)
        sub_move = _ease_out_quart(sub_p)
        return {
            'out_alpha': 1. - _ease_in_out_sine(out_p), 'out_x': -36. * out_move, 'out_y': 0.,
            'out_scale': 1. - .04 * out_move, 'out_blur_halo': math.sin(math.pi * out_p) * .10,
            'in_alpha': _ease_out_cubic(in_p), 'in_x': 36. * (1. - in_move), 'in_y': 0.,
            'in_scale': .96 + .04 * in_move,
            'in_sub_alpha': _ease_out_cubic(sub_p), 'in_sub_x': 30. * (1. - sub_move), 'in_sub_y': 0.,
            'in_sub_scale': .96 + .04 * sub_move,
        }
    if m == 'spring':
        out_p = _clamp01(t / .50)
        out_move = _ease_out_cubic(out_p)
        in_p = _clamp01((t - .06) / .94)
        in_spring = _ease_out_back(in_p, 1.12)
        sub_p = _clamp01((t - .14) / .86)
        sub_spring = _ease_out_back(sub_p, 1.05)
        return {
            'out_alpha': 1. - _ease_in_out_sine(out_p), 'out_x': 0., 'out_y': -travel * out_move,
            'out_scale': 1. - .08 * out_move, 'out_blur_halo': math.sin(math.pi * out_p) * .14,
            'in_alpha': _ease_out_cubic(in_p), 'in_x': 0., 'in_y': travel * (1. - in_spring),
            'in_scale': max(.85, .91 + .09 * in_spring),
            'in_sub_alpha': _ease_out_cubic(sub_p), 'in_sub_x': 0.,
            'in_sub_y': travel * .78 * (1. - sub_spring),
            'in_sub_scale': max(.85, .93 + .07 * sub_spring),
        }
    # Default: fluid (Apple-grade upward handoff + subtle halo + staggered sub)
    out_p = _clamp01(t / .52)
    out_move = _ease_out_cubic(out_p)
    in_p = _clamp01((t - .08) / .92)
    in_move = _ease_out_quart(in_p)
    sub_p = _clamp01((t - .14) / .86)
    sub_move = _ease_out_quart(sub_p)
    return {
        'out_alpha': 1. - _ease_in_out_sine(out_p), 'out_x': 0., 'out_y': -travel * out_move,
        'out_scale': 1. - .08 * out_move, 'out_blur_halo': math.sin(math.pi * out_p) * .14,
        'in_alpha': _ease_out_cubic(in_p), 'in_x': 0., 'in_y': travel * (1. - in_move),
        'in_scale': .93 + .07 * in_move,
        'in_sub_alpha': _ease_out_cubic(sub_p), 'in_sub_x': 0.,
        'in_sub_y': travel * .78 * (1. - sub_move),
        'in_sub_scale': .95 + .05 * sub_move,
    }


def _blend_color(c1, c2, frac):
    f = _clamp01(frac)
    return QColor(
        round(c1.red() + (c2.red() - c1.red()) * f),
        round(c1.green() + (c2.green() - c1.green()) * f),
        round(c1.blue() + (c2.blue() - c1.blue()) * f),
        round(c1.alpha() + (c2.alpha() - c1.alpha()) * f),
    )


def _lighten_color(color, amount=.22):
    return _blend_color(color, QColor(255, 255, 255, color.alpha()), amount)


_WRAP_BREAK_PUNCT = set(',.!?;:—–-、，。！？；：·…')


def _wrap_desktop_lines(text, available, measure, max_lines=2):
    """Balanced multi-line wrapper that eliminates ellipsis truncation and avoids orphan tails."""
    cleaned = ' '.join(str(text or '').split())
    if not cleaned:
        return []
    room = max(1., float(available))
    total_w = float(measure(cleaned))
    if total_w <= room or max_lines <= 1:
        return [cleaned]

    def split_candidates(s):
        # Collect candidate split indices: spaces first, then trailing punctuation, finally CJK/char boundaries.
        space_pts = [i for i, ch in enumerate(s) if ch == ' ' and 0 < i < len(s) - 1]
        punct_pts = [i + 1 for i, ch in enumerate(s)
                     if ch in _WRAP_BREAK_PUNCT and 0 < i + 1 < len(s) and s[i + 1] != ' ']
        if space_pts or punct_pts:
            # Prefer clean word/punctuation boundaries.
            pts = sorted(set(space_pts + punct_pts))
            pairs = []
            for idx in pts:
                if s[idx] == ' ':
                    left, right = s[:idx].rstrip(), s[idx + 1:].lstrip()
                else:
                    left, right = s[:idx].rstrip(), s[idx:].lstrip()
                if left and right:
                    pairs.append((left, right, s[idx - 1] in _WRAP_BREAK_PUNCT if idx > 0 else False))
            if pairs:
                return pairs
        # Pure CJK or unbroken token: split between characters cleanly.
        return [(s[:i], s[i:], s[i - 1] in _WRAP_BREAK_PUNCT) for i in range(1, len(s))]

    def best_two_split(s):
        cands = split_candidates(s)
        if not cands:
            return [s]
        measured = [(left, right, after_punct, float(measure(left)), float(measure(right)))
                    for left, right, after_punct in cands]
        # Baseline: minimum achievable max-line-width across all split points.
        best_balanced_w = min(max(lw, rw) for _, _, _, lw, rw in measured)

        def trailing_short_word_penalty(left):
            parts = left.split()
            if len(parts) < 2:
                return 0.
            last = parts[-1]
            if len(last) <= 2 and last.isalpha() and last[-1] not in _WRAP_BREAK_PUNCT:
                return room * .28
            return 0.

        # M2: Prefer clean punctuation clause breaks whenever max_w <= best_balanced_w * 1.25.
        punct_best = None
        for left, right, after_punct, lw, rw in measured:
            if not after_punct:
                continue
            max_w = max(lw, rw)
            if max_w > best_balanced_w * 1.25:
                continue
            orphan = room * .18 if (len(right.split()) == 1 and len(right) <= 3 and len(left) > 8) else 0.
            score = max_w + abs(lw - rw) * .06 + orphan
            if punct_best is None or score < punct_best[0]:
                punct_best = (score, [left, right])
        if punct_best is not None:
            return punct_best[1]

        best = None
        for left, right, after_punct, lw, rw in measured:
            max_w = max(lw, rw)
            imbalance = abs(lw - rw) * .06
            orphan = room * .18 if (len(right.split()) == 1 and len(right) <= 3 and len(left) > 8) else 0.
            short_end = trailing_short_word_penalty(left)
            punct_bonus = -room * .05 if after_punct else 0.
            score = max_w + imbalance + orphan + short_end + punct_bonus
            if best is None or score < best[0]:
                best = (score, [left, right])
        return best[1] if best is not None else [s]

    lines = best_two_split(cleaned)
    if max_lines >= 3 and max(float(measure(ln)) for ln in lines) > room * 1.14:
        # Optional 3rd line for extreme rap/monologue lines when max_lines >= 3.
        idx = max(range(len(lines)), key=lambda i: float(measure(lines[i])))
        sub = best_two_split(lines[idx])
        if len(sub) == 2:
            lines = lines[:idx] + sub + lines[idx + 1:]
    return lines


def _classify_bar_transition(old_title, old_main, old_sub, new_title, new_main, new_sub):
    if not new_main and not new_sub:
        return 'none'
    if old_main == new_main and old_sub == new_sub:
        return 'none'
    if not old_main and not old_sub:
        return 'reveal'
    if old_title == new_title and old_sub and new_main == old_sub and new_main != old_main:
        return 'promote'
    return 'cross_slide'


def _bar_transition_duration(kind, motion='glide', main_len=12):
    if kind == 'none':
        return 0.
    if motion == 'typewriter':
        return max(.32, min(.90, .16 + max(4, min(24, main_len)) * .032))
    if motion == 'bounce':
        return .44
    if motion == 'slide':
        return .40
    if motion == 'fade':
        return .34
    return {'reveal': .30, 'promote': .44, 'cross_slide': .40}.get(kind, .40)


def _sample_bar_motion(kind, motion, raw_t, travel_px, slide_px=None):
    t = _clamp01(raw_t)
    slide = travel_px * 1.55 if slide_px is None else slide_px
    state = {
        'out_main_alpha': 0., 'out_main_y': 0., 'out_main_x': 0., 'out_main_scale': 1.,
        'out_sub_alpha': 0., 'out_sub_y': 0., 'out_sub_x': 0., 'out_sub_scale': 1.,
        'in_main_alpha': 1., 'in_main_promo': 1., 'in_main_y': 0., 'in_main_x': 0.,
        'in_main_scale': 1., 'in_main_reveal': 1.,
        'in_sub_alpha': 1., 'in_sub_y': 0., 'in_sub_x': 0., 'in_sub_scale': 1.,
    }
    if kind == 'none':
        return state
    if motion == 'typewriter':
        has_out = kind != 'reveal'
        out_p = _clamp01(t / .26)
        out_a = (1. - _ease_in_out_sine(out_p)) if has_out else 0.
        type_start = .10 if has_out else 0.
        reveal = _clamp01((t - type_start) / (1. - type_start))
        in_a = 1. if not has_out else _ease_out_cubic((t - .06) / .14)
        sec_e = _ease_out_cubic((t - .26) / .68)
        state.update(
            out_main_alpha=out_a,
            out_main_y=-_ease_out_cubic(out_p) * travel_px * .16 if has_out else 0.,
            out_sub_alpha=out_a * .85 if has_out else 0.,
            in_main_alpha=in_a,
            in_main_reveal=reveal,
            in_sub_alpha=sec_e,
            in_sub_y=(1. - sec_e) * travel_px * .22,
            in_sub_scale=.97 + .03 * sec_e,
        )
        return state
    if motion == 'fade':
        if kind == 'reveal':
            m_e = _ease_in_out_sine(t)
            s_e = _ease_in_out_sine((t - .10) / .90)
            state.update(
                in_main_alpha=m_e, in_main_scale=.985 + .015 * m_e,
                in_sub_alpha=s_e, in_sub_scale=.985 + .015 * s_e,
            )
            return state
        out_e = _ease_in_out_sine(t / .56)
        m_e = _ease_in_out_sine((t - .14) / .86)
        s_e = _ease_in_out_sine((t - .22) / .78)
        state.update(
            out_main_alpha=1. - out_e, out_main_scale=1. - .015 * out_e,
            out_sub_alpha=(1. - out_e) * .92, out_sub_scale=1. - .015 * out_e,
            in_main_alpha=m_e, in_main_scale=.985 + .015 * m_e,
            in_sub_alpha=s_e, in_sub_scale=.985 + .015 * s_e,
        )
        return state
    if motion == 'slide':
        if kind == 'reveal':
            m_e = _ease_out_quart(t)
            s_p = _clamp01((t - .12) / .88)
            s_e = _ease_out_quart(s_p)
            state.update(
                in_main_alpha=_ease_out_cubic(t), in_main_x=(1. - m_e) * slide,
                in_main_scale=.975 + .025 * m_e,
                in_sub_alpha=_ease_out_cubic(s_p), in_sub_x=(1. - s_e) * slide * .85,
                in_sub_scale=.975 + .025 * s_e,
            )
            return state
        out_p = _clamp01(t / .56)
        out_e = _ease_out_cubic(out_p)
        out_a = 1. - _ease_in_out_sine(out_p)
        m_p = _clamp01((t - .08) / .86)
        m_e = _ease_out_quart(m_p)
        s_p = _clamp01((t - .16) / .84)
        s_e = _ease_out_quart(s_p)
        state.update(
            out_main_alpha=out_a, out_main_x=-out_e * slide, out_main_scale=1. - .03 * out_e,
            out_sub_alpha=out_a * .90, out_sub_x=-out_e * slide * .85, out_sub_scale=1. - .03 * out_e,
            in_main_alpha=_ease_out_cubic(m_p), in_main_x=(1. - m_e) * slide,
            in_main_scale=.975 + .025 * m_e,
            in_sub_alpha=_ease_out_cubic(s_p), in_sub_x=(1. - s_e) * slide * .85,
            in_sub_scale=.975 + .025 * s_e,
        )
        return state
    if motion == 'bounce':
        if kind == 'reveal':
            m_b = _ease_out_back(t, 1.15)
            s_p = _clamp01((t - .12) / .88)
            s_b = _ease_out_back(s_p, 1.10)
            state.update(
                in_main_alpha=_ease_out_cubic(t), in_main_y=(1. - m_b) * travel_px * .44,
                in_main_scale=max(.88, .95 + .05 * m_b),
                in_sub_alpha=_ease_out_cubic(s_p), in_sub_y=(1. - s_b) * travel_px * .48,
                in_sub_scale=max(.88, .95 + .05 * s_b),
            )
            return state
        if kind == 'promote':
            out_p = _clamp01(t / .56)
            out_m = _ease_out_cubic(out_p)
            promo = _ease_out_back(t, 1.15)
            s_p = _clamp01((t - .16) / .84)
            s_b = _ease_out_back(s_p, 1.10)
            state.update(
                out_main_alpha=1. - _ease_in_out_sine(out_p),
                out_main_y=-out_m * travel_px * .70, out_main_scale=1. - .06 * out_m,
                in_main_alpha=1., in_main_promo=promo,
                in_sub_alpha=_ease_out_cubic(s_p), in_sub_y=(1. - s_b) * travel_px * .55,
                in_sub_scale=max(.88, .95 + .05 * s_b),
            )
            return state
        out_p = _clamp01(t / .56)
        out_m = _ease_out_cubic(out_p)
        out_a = 1. - _ease_in_out_sine(out_p)
        m_p = _clamp01((t - .08) / .86)
        m_b = _ease_out_back(m_p, 1.15)
        s_p = _clamp01((t - .18) / .82)
        s_b = _ease_out_back(s_p, 1.10)
        state.update(
            out_main_alpha=out_a, out_main_y=-out_m * travel_px * .58, out_main_scale=1. - .05 * out_m,
            out_sub_alpha=out_a * .90, out_sub_y=-out_m * travel_px * .52, out_sub_scale=1. - .04 * out_m,
            in_main_alpha=_ease_out_cubic(m_p), in_main_y=(1. - m_b) * travel_px * .56,
            in_main_scale=max(.88, .95 + .05 * m_b),
            in_sub_alpha=_ease_out_cubic(s_p), in_sub_y=(1. - s_b) * travel_px * .60,
            in_sub_scale=max(.88, .95 + .05 * s_b),
        )
        return state
    # Default: glide
    if kind == 'reveal':
        m_e = _ease_out_cubic(t)
        s_e = _ease_out_cubic((t - .12) / .88)
        state.update(
            in_main_alpha=m_e, in_main_y=(1. - m_e) * travel_px * .42,
            in_main_scale=.965 + .035 * m_e,
            in_sub_alpha=s_e, in_sub_y=(1. - s_e) * travel_px * .48,
            in_sub_scale=.97 + .03 * s_e,
        )
        return state
    if kind == 'promote':
        out_p = _clamp01(t / .58)
        out_m = _ease_out_cubic(out_p)
        promo = _ease_out_quart(t)
        s_e = _ease_out_cubic((t - .16) / .84)
        state.update(
            out_main_alpha=1. - _ease_in_out_sine(out_p),
            out_main_y=-out_m * travel_px * .70, out_main_scale=1. - .06 * out_m,
            in_main_alpha=1., in_main_promo=promo,
            in_sub_alpha=s_e, in_sub_y=(1. - s_e) * travel_px * .55,
            in_sub_scale=.95 + .05 * s_e,
        )
        return state
    out_p = _clamp01(t / .56)
    out_m = _ease_out_cubic(out_p)
    out_a = 1. - _ease_in_out_sine(out_p)
    m_p = _clamp01((t - .08) / .84)
    m_e = _ease_out_quart(m_p)
    s_p = _clamp01((t - .18) / .82)
    s_e = _ease_out_quart(s_p)
    state.update(
        out_main_alpha=out_a, out_main_y=-out_m * travel_px * .58, out_main_scale=1. - .05 * out_m,
        out_sub_alpha=out_a * .90, out_sub_y=-out_m * travel_px * .50, out_sub_scale=1. - .04 * out_m,
        in_main_alpha=_ease_out_cubic(m_p), in_main_y=(1. - m_e) * travel_px * .56,
        in_main_scale=.96 + .04 * m_e,
        in_sub_alpha=_ease_out_cubic(s_p), in_sub_y=(1. - s_e) * travel_px * .60,
        in_sub_scale=.96 + .04 * s_e,
    )
    return state


def _font(base, size, bold=False):
    font = QFont(base) if isinstance(base, QFont) else QFont('Microsoft YaHei UI')
    font.setPixelSize(size)
    font.setBold(bold)
    return font


def _bounds(point=None):
    screen = QApplication.screenAt(point) if point is not None else None
    return (screen or QApplication.primaryScreen()).availableGeometry()


def _clamp(point, size, bounds):
    return QPoint(max(bounds.left(), min(point.x(), bounds.right() + 1 - size.width())),
                  max(bounds.top(), min(point.y(), bounds.bottom() + 1 - size.height())))


class _VectorToolButton(QToolButton):
    """Crisp antialiased vector icon button shared by DesktopBar and DynamicIsland."""

    def __init__(self, kind, tip, parent=None):
        super().__init__(parent)
        self.kind = kind
        self.playing = True
        self.accent = QColor('#EF6B6B')
        self._hovered = False
        self._pressed = False
        self._opacity = 1.
        self.setFocusPolicy(Qt.NoFocus)
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_TranslucentBackground)

    def set_playing(self, playing):
        playing = bool(playing)
        if self.playing != playing:
            self.playing = playing
            self.update()

    def set_accent(self, color):
        c = QColor(color)
        if c.isValid() and c != self.accent:
            self.accent = c
            self.update()

    def set_opacity(self, opacity):
        opacity = _clamp01(opacity)
        if abs(self._opacity - opacity) > .01:
            self._opacity = opacity
            self.update()

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self._pressed = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._pressed = True
            self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self._pressed = False
        self.update()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
            p.setOpacity(self._opacity)
            rect = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
            radius = min(rect.width(), rect.height()) * .5
            if self.kind == 'playpause':
                alpha = 158 if self._pressed else (122 if self._hovered else 78)
                fill = QColor(self.accent.red(), self.accent.green(), self.accent.blue(), alpha)
                p.setBrush(fill)
                p.setPen(QPen(QColor(255, 255, 255, 76 if self._hovered else 48), 1.))
            else:
                alpha = 74 if self._pressed else (50 if self._hovered else 18)
                p.setBrush(QColor(255, 255, 255, alpha))
                p.setPen(QPen(QColor(255, 255, 255, 42 if self._hovered else 18), 1.))
            p.drawRoundedRect(rect, radius, radius)

            cx, cy = rect.center().x(), rect.center().y()
            fg = QColor('#FFFFFF' if (self._hovered or self.kind == 'playpause') else '#EEF0F8')
            p.setPen(Qt.NoPen)
            p.setBrush(fg)
            if self.kind == 'prev':
                p.drawRoundedRect(QRectF(cx - 5.4, cy - 4.4, 2.0, 8.8), 1.0, 1.0)
                tri = QPainterPath()
                tri.moveTo(cx - 2.6, cy)
                tri.lineTo(cx + 4.4, cy - 4.4)
                tri.lineTo(cx + 4.4, cy + 4.4)
                tri.closeSubpath()
                p.fillPath(tri, fg)
            elif self.kind == 'next':
                p.drawRoundedRect(QRectF(cx + 3.4, cy - 4.4, 2.0, 8.8), 1.0, 1.0)
                tri = QPainterPath()
                tri.moveTo(cx + 2.6, cy)
                tri.lineTo(cx - 4.4, cy - 4.4)
                tri.lineTo(cx - 4.4, cy + 4.4)
                tri.closeSubpath()
                p.fillPath(tri, fg)
            elif self.kind == 'playpause':
                if self.playing:
                    p.drawRoundedRect(QRectF(cx - 3.7, cy - 4.6, 2.5, 9.2), 1.2, 1.2)
                    p.drawRoundedRect(QRectF(cx + 1.2, cy - 4.6, 2.5, 9.2), 1.2, 1.2)
                else:
                    tri = QPainterPath()
                    tri.moveTo(cx - 2.6, cy - 4.7)
                    tri.lineTo(cx + 4.5, cy)
                    tri.lineTo(cx - 2.6, cy + 4.7)
                    tri.closeSubpath()
                    p.fillPath(tri, fg)
            elif self.kind == 'lock':
                pen = QPen(fg, 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
                p.setPen(pen)
                p.setBrush(Qt.NoBrush)
                shackle = QPainterPath()
                shackle.moveTo(cx - 2.6, cy - .6)
                shackle.lineTo(cx - 2.6, cy - 2.6)
                shackle.arcTo(QRectF(cx - 2.6, cy - 5.2, 5.2, 5.2), 180, -180)
                shackle.lineTo(cx + 2.6, cy - .6)
                p.drawPath(shackle)
                p.setPen(Qt.NoPen)
                p.setBrush(fg)
                p.drawRoundedRect(QRectF(cx - 4.4, cy - .8, 8.8, 6.2), 1.8, 1.8)
                p.setBrush(QColor(24, 26, 36, 210))
                p.drawEllipse(QPointF(cx, cy + 2.2), 1.1, 1.1)
            elif self.kind == 'stop':
                p.drawRoundedRect(QRectF(cx - 3.9, cy - 3.9, 7.8, 7.8), 2.1, 2.1)
        finally:
            p.end()


class _CompactWindow(QWidget):
    command = pyqtSignal(str)
    moved = pyqtSignal(int, int)

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint |
                         Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setFocusPolicy(Qt.NoFocus)
        self.locked = self.hover = False
        self.data = {}
        self.cfg = {}
        self.animation = QTimer(self)
        self.animation.setTimerType(Qt.PreciseTimer)
        self.animation.setInterval(16)
        self.animation.timeout.connect(self._tick)
        self.changed_at = 0.
        self.fade = 1.
        self.buttons = []
        for key, symbol, tip in [('prev', '◀◀', '上一首'), ('playpause', 'Ⅱ', '播放 / 暂停'),
                                 ('next', '▶▶', '下一首'), ('lock', '锁', '锁定穿透，去控制面板或托盘解锁'),
                                 ('stop', '■', '停止提词')]:
            btn = _VectorToolButton(key, tip, self)
            btn.setText(symbol)
            btn.clicked.connect(lambda checked=False, cmd=key: self.command.emit(cmd))
            btn.hide()
            self.buttons.append(btn)

    def _controls(self, visible, y):
        for i, btn in enumerate(self.buttons):
            btn.setGeometry(self.width() // 2 - 93 + i * 38, y, 34, 24)
            btn.setVisible(visible and not self.locked)

    def _set_input_transparent(self, value):
        value = bool(value)
        if bool(self.windowFlags() & Qt.WindowTransparentForInput) != value:
            self.setWindowFlag(Qt.WindowTransparentForInput, value)
            self.setAttribute(Qt.WA_ShowWithoutActivating)

    def _lock(self, value):
        if self.locked != value:
            self.locked = value
            self.hover = False
            self._set_input_transparent(value)

    def set_snapshot(self, data):
        old = self.data
        self.data = data
        if data['playing'] != old.get('playing'):
            playing = bool(data['playing'])
            self.buttons[1].setText('Ⅱ' if playing else '▶')
            self.buttons[1].set_playing(playing)
        if data['line_key'] != old.get('line_key'):
            self.changed_at = time.monotonic()
            self._new_line()
        if self.isVisible():
            self._tick()

    def _new_line(self):
        pass

    def set_fade(self, opacity):
        opacity = max(0., min(1., opacity))
        if self.fade != opacity:
            self.fade = opacity
            self.update()

    def _schedule(self, animate):
        if animate and self.isVisible():
            if not self.animation.isActive():
                self.animation.start()
        else:
            self.animation.stop()
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        self._tick()

    def hideEvent(self, event):
        self.animation.stop()
        self.hover = False
        self._controls(False, 0)
        super().hideEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing |
                             QPainter.SmoothPixmapTransform)
            p.setOpacity(self.fade)
            self._paint(p)
        finally:
            p.end()


class DesktopBarWindow(_CompactWindow):
    def __init__(self):
        super().__init__()
        self.drag = None
        self.motion = 'glide'
        self.prev_main = ''
        self.prev_sub = ''
        self.prev_progress = 0.
        self.prev_is_translation = False
        self.transition = 'none'
        self.trans_dur = 0.
        self.display_progress = 0.
        self.target_progress = 0.
        self.char_edges = {}
        self.hover_alpha = 0.
        self.hover_target = 0.
        self.pill_width = self.pill_from = self.pill_width_goal = 360.
        self.pill_started = 0.
        self.pill_top = self.pill_top_from = self.pill_top_goal = 30.
        self.pill_bottom = self.pill_bottom_from = self.pill_bottom_goal = 128.
        self.pill_v_started = 0.
        self._pill_v_init = False
        self.prev_upper_cy = 63.
        self.prev_lower_cy = 109.
        self.prev_window_h = 0
        self._pending_shrink_after_trans = False
        self.last_frame = time.monotonic()
        self.upper_y = 44.
        self.lower_y = 86.
        self.main_h = 38
        self.sub_h = 26
        self.main_block_h = 38
        self.sub_block_h = 26
        self.line_gap = 10
        self.content_bottom = 112.
        self._main_sublines = 1
        self._sub_sublines = 1
        self._main_wrap_block = None
        self._sub_wrap_block = None
        self.primary = self._make_font(24, True)
        self.secondary = self._make_font(17, False)

    def _make_font(self, pt, primary=True):
        base = self.data.get('font') if self.cfg.get('bar_follow_font', False) else None
        font = QFont(base) if isinstance(base, QFont) else QFont('Microsoft YaHei UI')
        font.setPointSizeF(max(7.5, float(pt)))
        font.setBold(bool(primary))
        if not primary:
            font.setWeight(QFont.Normal)
        font.setStyleStrategy(QFont.PreferAntialias | QFont.PreferQuality)
        return font

    def _effective_dual(self):
        return bool(self.cfg.get('bar_dual_line', True))

    def _sub_text(self, data=None):
        data = self.data if data is None else data
        if not self._effective_dual():
            return ''
        return str(data.get('translation') or data.get('next') or '')

    def _resolve_motion(self):
        motion = self.cfg.get('bar_motion', 'glide')
        if motion == 'random':
            return random.choice(MOTIONS[:-1])
        return motion if motion in MOTIONS[:-1] else 'glide'

    def _new_line(self):
        self.motion = self._resolve_motion()

    def configure(self, cfg, screen_point=None):
        self.cfg = cfg
        self._lock(cfg['bar_locked'])
        if self.locked:
            self.hover = False
            self.hover_alpha = self.hover_target = 0.
        self.motion = self._resolve_motion()
        self.buttons[1].set_accent(QColor(cfg.get('bar_highlight_color', '#EF6B6B')))
        self._place()
        self._update_pill_goal(snap=not self.isVisible() or not self.data, snap_width=True)
        self._place_controls()
        if self.isVisible():
            self._tick()
        else:
            self.update()

    def _can_wrap_bar_lines(self, dual):
        custom_h = int(self.cfg.get('bar_height') or 0)
        if custom_h <= 0:
            return True
        # Allow 2-line wrap in custom height only when vertical space can hold it comfortably.
        min_needed = 132 if dual else 92
        return custom_h >= min_needed

    def _fit_bar_block(self, text, font, max_lines=2):
        """Fit a lyric line into 1..max_lines balanced lines (or horizontal pan if tightly locked). Never adds '…'."""
        cleaned = ' '.join(str(text or '').split())
        fm = QFontMetricsF(font)
        if not cleaned:
            return {'lines': [], 'font': font, 'fm': fm, 'widths': [], 'max_w': 0.,
                    'line_h': math.ceil(fm.height()), 'sub_gap': 0, 'block_h': math.ceil(fm.height()),
                    'pan': False}
        room = max(60., float(self.width()) - 56.)
        raw_w = fm.horizontalAdvance(cleaned)
        if raw_w <= room:
            lh = math.ceil(fm.height())
            return {'lines': [cleaned], 'font': font, 'fm': fm, 'widths': [raw_w], 'max_w': raw_w,
                    'line_h': lh, 'sub_gap': 0, 'block_h': lh, 'pan': False}
        # Slight overflow (<= room / 0.88): keep 1 line with proportional font shrink (no horizontal squashing!).
        if raw_w <= room / .88:
            scale = max(.88, room / raw_w)
            f2 = self._make_font(font.pointSizeF() * scale, font.bold())
            fm2 = QFontMetricsF(f2)
            w2 = fm2.horizontalAdvance(cleaned)
            lh2 = math.ceil(fm2.height())
            return {'lines': [cleaned], 'font': f2, 'fm': fm2, 'widths': [w2], 'max_w': w2,
                    'line_h': lh2, 'sub_gap': 0, 'block_h': lh2, 'pan': False}
        # Wide overflow: wrap cleanly into balanced lines when height allows.
        if max_lines > 1 and self._can_wrap_bar_lines(self._effective_dual()):
            lines = _wrap_desktop_lines(cleaned, room, fm.horizontalAdvance, max_lines=max_lines)
            widths = [fm.horizontalAdvance(ln) for ln in lines]
            max_w = max(widths) if widths else 0.
            used_font, used_fm = font, fm
            if max_w > room:
                scale = max(.76, room / max_w)
                used_font = self._make_font(font.pointSizeF() * scale, font.bold())
                used_fm = QFontMetricsF(used_font)
                lines = _wrap_desktop_lines(cleaned, room, used_fm.horizontalAdvance, max_lines=max_lines)
                widths = [used_fm.horizontalAdvance(ln) for ln in lines]
                max_w = max(widths) if widths else 0.
                # If still marginally wider than room at 0.76x, scale gently down to fit cleanly without ellipsis.
                if max_w > room:
                    extra_scale = max(.62, room / max_w)
                    used_font = self._make_font(used_font.pointSizeF() * extra_scale, font.bold())
                    used_fm = QFontMetricsF(used_font)
                    widths = [used_fm.horizontalAdvance(ln) for ln in lines]
                    max_w = max(widths) if widths else 0.
            lh = math.ceil(used_fm.height())
            sub_gap = max(2, round(lh * .10)) if len(lines) > 1 else 0
            block_h = lh * len(lines) + sub_gap * max(0, len(lines) - 1)
            return {'lines': lines, 'font': used_font, 'fm': used_fm, 'widths': widths, 'max_w': max_w,
                    'line_h': lh, 'sub_gap': sub_gap, 'block_h': block_h, 'pan': False}
        # Locked ultra-tight custom height: single line with smooth karaoke-following horizontal pan (no '…').
        lh = math.ceil(fm.height())
        return {'lines': [cleaned], 'font': font, 'fm': fm, 'widths': [raw_w], 'max_w': raw_w,
                'line_h': lh, 'sub_gap': 0, 'block_h': lh, 'pan': True}

    def _place(self):
        cfg = self.cfg
        x, y = cfg['bar_x'], cfg['bar_y']
        saved = x is not None and y is not None
        area = _bounds(QPoint(x, y) if saved else None)
        dual = self._effective_dual()
        win_w = min(area.width(), cfg['bar_width'])
        if self.width() != win_w:
            self.resize(win_w, max(56, self.height()))
        main_pt = float(cfg['bar_font_pt'])
        sub_pt = max(9., round(main_pt * .70))
        self.primary = self._make_font(main_pt, True)
        self.secondary = self._make_font(sub_pt, False)
        self.char_edges = {}
        self.main_h = math.ceil(QFontMetricsF(self.primary).height())
        self.sub_h = math.ceil(QFontMetricsF(self.secondary).height())
        self.line_gap = max(10, round(self.main_h * .26))
        custom_h = int(cfg.get('bar_height') or 0)
        cur_main = str(self.data.get('text') or '')
        cur_sub = self._sub_text(self.data)
        if custom_h <= 0:
            mb = self._fit_bar_block(cur_main, self.primary, max_lines=2) if cur_main else None
            sb = self._fit_bar_block(cur_sub, self.secondary, max_lines=2) if (dual and cur_sub) else None
            self.main_block_h = max(self.main_h, mb['block_h'] if mb else self.main_h)
            self.sub_block_h = max(self.sub_h, sb['block_h'] if sb else self.sub_h)
            self._main_sublines = len(mb['lines']) if (mb and mb['lines']) else 1
            self._sub_sublines = len(sb['lines']) if (sb and sb['lines']) else 1
        else:
            self.main_block_h = self.main_h
            self.sub_block_h = self.sub_h
            self._main_sublines = 1
            self._sub_sublines = 1
        auto_block = (self.main_block_h + self.line_gap + self.sub_block_h) if dual else self.main_block_h
        auto_height = math.ceil(44. + auto_block + 18.)
        # M1: During an active line transition, never shrink the window vertically and clip a taller outgoing block.
        in_trans = self.transition != 'none' and self.trans_dur > 0. and (time.monotonic() - self.changed_at) < self.trans_dur
        if custom_h <= 0 and in_trans and self.prev_window_h > auto_height:
            target_h = min(area.height(), self.prev_window_h)
            self._pending_shrink_after_trans = True
        else:
            target_h = min(area.height(), custom_h) if custom_h > 0 else min(area.height(), auto_height)
            self._pending_shrink_after_trans = False
        self._custom_bar_h = custom_h > 0
        self._toolbar_top = 6.
        self._toolbar_btn_y = 10
        self._hover_dims_lyric = False
        if custom_h > 0:
            # Smoothly interpolate safe_top across 56..112px so font scale is strictly monotonic with height.
            s = _clamp01((target_h - 56.) / (112. - 56.))
            safe_top = 6. + 32. * s
            bottom_pad = 6. + 6. * s
            avail_h = max(24., target_h - safe_top - bottom_pad)
            if auto_block > avail_h:
                # Solve monotonically without artificial floor so pt48 at H56..H90 never overflows.
                ratio = avail_h / max(1., auto_block)
                for _ in range(3):
                    self.primary = self._make_font(max(7.5, main_pt * ratio), True)
                    self.secondary = self._make_font(max(7.5, sub_pt * ratio), False)
                    self.main_h = math.ceil(QFontMetricsF(self.primary).height())
                    self.sub_h = math.ceil(QFontMetricsF(self.secondary).height())
                    self.line_gap = max(3, round(self.main_h * (.16 + .08 * s)))
                    block_h = (self.main_h + self.line_gap + self.sub_h) if dual else self.main_h
                    if block_h <= avail_h or ratio <= .18:
                        break
                    ratio *= max(.5, (avail_h - 1.) / max(1., block_h))
            else:
                block_h = auto_block
            self.main_block_h = self.main_h
            self.sub_block_h = self.sub_h
            if cur_main and self._can_wrap_bar_lines(dual):
                mb = self._fit_bar_block(cur_main, self.primary, max_lines=2)
                sb = self._fit_bar_block(cur_sub, self.secondary, max_lines=2) if (dual and cur_sub) else None
                cand_m = max(self.main_h, mb['block_h']) if mb else self.main_h
                cand_s = max(self.sub_h, sb['block_h']) if sb else self.sub_h
                cand_total = (cand_m + self.line_gap + cand_s) if dual else cand_m
                if cand_total <= avail_h:
                    self.main_block_h = cand_m
                    self.sub_block_h = cand_s
                    block_h = cand_total
                    self._main_sublines = len(mb['lines']) if (mb and mb['lines']) else 1
                    self._sub_sublines = len(sb['lines']) if (sb and sb['lines']) else 1
            extra = max(0., avail_h - block_h)
            self.upper_y = safe_top + extra * .5
            self.lower_y = self.upper_y + self.main_block_h + self.line_gap
            self.content_bottom = min(float(target_h - 2.),
                                      (self.lower_y + self.sub_block_h) if dual else (self.upper_y + self.main_block_h))
            self._toolbar_top = 4. if target_h < 82 else 6.
            self._toolbar_btn_y = 6 if target_h < 82 else 10
            # When custom height is low enough that hover controls would collide with the upper lyric,
            # softly fade out the lyric while hovered instead of overlapping buttons onto text.
            self._hover_dims_lyric = (self._toolbar_btn_y + 26.) > self.upper_y
        else:
            # Anchor content to the bottom margin so expanding/shrinking auto-height keeps the bottom edge stable.
            extra_top = max(0., float(target_h - auto_height))
            self.upper_y = 44. + extra_top
            self.lower_y = self.upper_y + self.main_block_h + self.line_gap
            self.content_bottom = (self.lower_y + self.sub_block_h) if dual else (self.upper_y + self.main_block_h)
        old_win_y = self.y()
        old_win_h = self.height()
        old_win_w = self.width()
        self.resize(win_w, target_h)
        point = QPoint(x, y) if saved else QPoint(area.x() + (area.width() - self.width()) // 2,
                                                 area.bottom() - self.height() - 42)
        placed = _clamp(point, self.size(), area)
        self.move(placed)
        # Compensate stored outgoing screen Y and pill vertical spring coords when window top Y moved!
        dy_win = float(placed.y() - old_win_y)
        if old_win_h > 0 and dy_win != 0.:
            if in_trans:
                self.prev_upper_cy -= dy_win
                self.prev_lower_cy -= dy_win
            if self._pill_v_init:
                self.pill_top -= dy_win
                self.pill_top_from -= dy_win
                self.pill_bottom -= dy_win
                self.pill_bottom_from -= dy_win
        self._update_pill_goal(snap=not self.isVisible(), snap_width=(win_w != old_win_w))
        self._place_controls()
        self.update()

    def _optical_ink_bounds(self):
        fm_m = QFontMetricsF(self.primary)
        top_ink = self.upper_y + max(0., fm_m.ascent() - fm_m.capHeight()) * .45
        if self._effective_dual():
            fm_s = QFontMetricsF(self.secondary)
            bot_ink = self.lower_y + self.sub_block_h - max(0., fm_s.descent() * .55)
        else:
            bot_ink = self.upper_y + self.main_block_h - max(0., fm_m.descent() * .55)
        return top_ink, bot_ink

    def _pill_target_bounds(self):
        ink_top, ink_bot = self._optical_ink_bounds()
        top_hover = getattr(self, '_toolbar_top', 6.)
        if getattr(self, '_custom_bar_h', False):
            avail_pad = min(ink_top - top_hover, (self.height() - 4.) - ink_bot)
            sym_pad = max(6., min(22., avail_pad))
            top_rest = max(top_hover, ink_top - sym_pad)
            bottom = min(float(self.height() - 4.), max(ink_bot + sym_pad, top_rest + 34.))
            return top_rest, bottom
        sym_pad = max(12., min(18., (self.height() - 4.) - ink_bot))
        top_rest = max(14., ink_top - sym_pad)
        bottom = min(float(self.height() - 3.), ink_bot + sym_pad)
        return top_rest, bottom

    def _update_pill_goal(self, snap=False, snap_width=False):
        if not self.cfg:
            return
        goal = max(260., float(self.width()) - 8.)
        now = time.monotonic()
        if snap or snap_width or abs(goal - self.pill_width_goal) < .5:
            if snap or snap_width:
                self.pill_width = self.pill_from = self.pill_width_goal = goal
            else:
                self.pill_width_goal = goal
        else:
            self.pill_from = self.pill_width
            self.pill_width_goal = goal
            self.pill_started = now
        top_goal, bot_goal = self._pill_target_bounds()
        if snap or not self._pill_v_init:
            self.pill_top = self.pill_top_from = self.pill_top_goal = top_goal
            self.pill_bottom = self.pill_bottom_from = self.pill_bottom_goal = bot_goal
            self._pill_v_init = True
        elif abs(top_goal - self.pill_top_goal) >= .5 or abs(bot_goal - self.pill_bottom_goal) >= .5:
            self.pill_top_from = self.pill_top
            self.pill_bottom_from = self.pill_bottom
            self.pill_top_goal = top_goal
            self.pill_bottom_goal = bot_goal
            self.pill_v_started = now

    def _pill_rect(self):
        pw = max(240., min(float(self.width() - 8), self.pill_width))
        px = (self.width() - pw) * .5
        top_hover = getattr(self, '_toolbar_top', 6.)
        if self._pill_v_init:
            top_rest, bottom = self.pill_top, self.pill_bottom
        else:
            top_rest, bottom = self._pill_target_bounds()
        top = top_rest + (top_hover - top_rest) * self.hover_alpha
        bottom = min(float(self.height() - 3.), max(bottom, top + 32.))
        return QRectF(px, top, pw, max(32., bottom - top))

    def _has_meta(self):
        return bool(self.data.get('title') or self.data.get('artist'))

    def _place_controls(self):
        visible = self.hover and not self.locked
        rect = self._pill_rect()
        btn_w, btn_h, gap = 30, 24, 5
        total = len(self.buttons) * btn_w + (len(self.buttons) - 1) * gap
        show_meta = rect.width() >= 400. and self._has_meta()
        start_x = round(rect.right() - 12. - total) if show_meta else round(rect.center().x() - total * .5)
        y = getattr(self, '_toolbar_btn_y', 10)
        opacity = max(.25, self.hover_alpha) * self.fade if visible else 0.
        for i, btn in enumerate(self.buttons):
            btn.setGeometry(start_x + i * (btn_w + gap), y, btn_w, btn_h)
            btn.set_opacity(opacity)
            btn.setVisible(visible)

    def _controls(self, visible, y):
        self._place_controls()

    def set_snapshot(self, data):
        old = self.data
        old_main = str(old.get('text') or '')
        old_sub = self._sub_text(old)
        old_title = str(old.get('title') or '')
        old_is_trans = bool(old.get('translation'))
        new_main = str(data.get('text') or '')
        new_sub = self._sub_text(data)
        new_title = str(data.get('title') or '')
        font_changed = self.cfg.get('bar_follow_font', False) and data.get('font') != old.get('font')
        kind = _classify_bar_transition(old_title, old_main, old_sub, new_title, new_main, new_sub)
        target_prog = _clamp01(data.get('progress', 0.))
        self.data = data
        if data.get('playing') != old.get('playing'):
            playing = bool(data.get('playing'))
            self.buttons[1].setText('Ⅱ' if playing else '▶')
            self.buttons[1].set_playing(playing)
        if font_changed:
            self._place()
        self.target_progress = target_prog
        if kind != 'none':
            # M1: Snapshot outgoing centerlines & window height BEFORE re-layout so outgoing text never jumps.
            self.prev_upper_cy = self.upper_y + self.main_block_h * .5
            self.prev_lower_cy = self.lower_y + self.sub_block_h * .5
            self.prev_window_h = self.height()
            self.prev_main = old_main
            self.prev_sub = old_sub
            self.prev_progress = self.display_progress
            self.prev_is_translation = old_is_trans
            self.transition = kind
            self.motion = self._resolve_motion()
            self.trans_dur = _bar_transition_duration(kind, self.motion, len(new_main))
            self.changed_at = time.monotonic()
            self.display_progress = target_prog
            self.char_edges = {}
            if not font_changed and self.cfg:
                # Re-check window height if wrapped line count changed in auto-height mode.
                dual = self._effective_dual()
                mb = self._fit_bar_block(new_main, self.primary, max_lines=2) if new_main else None
                sb = self._fit_bar_block(new_sub, self.secondary, max_lines=2) if (dual and new_sub) else None
                m_cnt = len(mb['lines']) if (mb and mb['lines']) else 1
                s_cnt = len(sb['lines']) if (sb and sb['lines']) else 1
                if m_cnt != self._main_sublines or s_cnt != self._sub_sublines:
                    self._place()
            self._update_pill_goal(snap=not self.isVisible())
        elif not old or target_prog < self.display_progress or data.get('line_key') != old.get('line_key'):
            self.display_progress = target_prog
            self.char_edges = {}
            self._update_pill_goal(snap=not self.isVisible())
        if self.hover and not self.locked:
            self._place_controls()
        if self.isVisible():
            self._tick()

    def enterEvent(self, event):
        if not self.locked:
            self.hover = True
            self.hover_target = 1.
            self.last_frame = time.monotonic()
            self._update_pill_goal(snap=False)
            self._place_controls()
            self._tick()

    def leaveEvent(self, event):
        if self.drag is None:
            self.hover = False
            self.hover_target = 0.
            self.last_frame = time.monotonic()
            self._update_pill_goal(snap=False)
            self._place_controls()
            self._tick()

    def mousePressEvent(self, event):
        if not self.locked and event.button() == Qt.LeftButton:
            self.drag = event.globalPos() - self.pos()

    def mouseMoveEvent(self, event):
        if self.drag is not None:
            self.move(_clamp(event.globalPos() - self.drag, self.size(), _bounds(event.globalPos())))

    def mouseReleaseEvent(self, event):
        if self.drag is not None:
            self.drag = None
            self.moved.emit(self.x(), self.y())

    def hideEvent(self, event):
        self.drag = None
        self.hover_alpha = self.hover_target = 0.
        super().hideEvent(event)

    def _tick(self):
        now = time.monotonic()
        dt = min(.1, max(0., now - self.last_frame))
        self.last_frame = now
        if abs(self.display_progress - self.target_progress) > .002:
            self.display_progress += (self.target_progress - self.display_progress) * (1. - math.exp(-22. * dt))
            if abs(self.display_progress - self.target_progress) <= .002:
                self.display_progress = self.target_progress
        else:
            self.display_progress = self.target_progress
        if abs(self.hover_alpha - self.hover_target) > .005:
            step = (dt / .16) if dt > 0 else 1.
            if self.hover_alpha < self.hover_target:
                self.hover_alpha = min(self.hover_target, self.hover_alpha + step)
            else:
                self.hover_alpha = max(self.hover_target, self.hover_alpha - step)
        else:
            self.hover_alpha = self.hover_target
        if abs(self.pill_width - self.pill_width_goal) > .5:
            u = max(0., now - self.pill_started) * 20.
            if u >= 8.:
                self.pill_width = self.pill_width_goal
            else:
                self.pill_width = self.pill_width_goal + (self.pill_from - self.pill_width_goal) * (1. + u) * math.exp(-u)
        else:
            self.pill_width = self.pill_width_goal
        if (abs(self.pill_top - self.pill_top_goal) > .5
                or abs(self.pill_bottom - self.pill_bottom_goal) > .5):
            uv = max(0., now - self.pill_v_started) * 20.
            if uv >= 8.:
                self.pill_top = self.pill_top_goal
                self.pill_bottom = self.pill_bottom_goal
            else:
                decay = (1. + uv) * math.exp(-uv)
                self.pill_top = self.pill_top_goal + (self.pill_top_from - self.pill_top_goal) * decay
                self.pill_bottom = self.pill_bottom_goal + (self.pill_bottom_from - self.pill_bottom_goal) * decay
        else:
            self.pill_top = self.pill_top_goal
            self.pill_bottom = self.pill_bottom_goal
        if self.hover and not self.locked:
            self._place_controls()
        in_trans = self.transition != 'none' and self.trans_dur > 0. and (now - self.changed_at) < self.trans_dur
        if not in_trans and self.transition != 'none':
            self.transition = 'none'
            self.prev_main = self.prev_sub = ''
            if self._pending_shrink_after_trans:
                self._pending_shrink_after_trans = False
                self._place()
        need_anim = (in_trans
                     or abs(self.display_progress - self.target_progress) > .002
                     or abs(self.hover_alpha - self.hover_target) > .005
                     or abs(self.pill_width - self.pill_width_goal) > .5
                     or abs(self.pill_top - self.pill_top_goal) > .5
                     or abs(self.pill_bottom - self.pill_bottom_goal) > .5)
        self._schedule(need_anim)

    def _draw_glass_card(self, p, rect, alpha_scale=1.):
        if alpha_scale <= .005:
            return
        hi = QColor(self.cfg.get('bar_highlight_color', '#EF6B6B'))
        p.save()
        p.setOpacity(self.fade * alpha_scale)
        path = QPainterPath()
        path.addRoundedRect(rect, 20., 20.)
        bg = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.bottom())
        bg.setColorAt(0., QColor(14, 15, 22, round(212 + 20 * self.hover_alpha)))
        bg.setColorAt(1., QColor(10, 11, 18, round(228 + 16 * self.hover_alpha)))
        p.fillPath(path, bg)
        # Soft accent radial glow clipped inside the glass capsule
        p.save()
        p.setClipPath(path)
        glow_r = max(rect.width() * .56, 160.)
        glow = QRadialGradient(rect.center().x(), rect.top() + rect.height() * .35, glow_r)
        glow.setColorAt(0., QColor(hi.red(), hi.green(), hi.blue(), 28))
        glow.setColorAt(.65, QColor(hi.red(), hi.green(), hi.blue(), 8))
        glow.setColorAt(1., QColor(hi.red(), hi.green(), hi.blue(), 0))
        p.fillRect(rect, glow)
        # Subtle top rim highlight
        p.setPen(QPen(QColor(255, 255, 255, round(20 + 18 * self.hover_alpha)), 1.))
        p.drawLine(QPointF(rect.left() + 20., rect.top() + 1.),
                   QPointF(rect.right() - 20., rect.top() + 1.))
        if self.hover_alpha > .05 and not self.locked and not getattr(self, '_hover_dims_lyric', False):
            div_y = getattr(self, '_toolbar_btn_y', 10) + 29.
            if div_y < self.upper_y - 2.:
                p.setPen(QPen(QColor(255, 255, 255, round(20 * self.hover_alpha)), 1.))
                p.drawLine(QPointF(rect.left() + 14., div_y), QPointF(rect.right() - 14., div_y))
        p.restore()
        # 1px inner frosted border
        p.setPen(QPen(QColor(255, 255, 255, round(36 + 24 * self.hover_alpha)), 1.))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(rect.adjusted(.5, .5, -.5, -.5), 19.5, 19.5)
        p.restore()

    def _draw_backdrop(self, p, rect):
        mode = self.cfg.get('bar_backdrop', 'glass')
        if mode == 'glass':
            self._draw_glass_card(p, rect, 1.)
            return
        if mode == 'glow':
            p.save()
            cx = self.width() * .5
            cy = (self.upper_y + self.content_bottom) * .5
            rx = min(self.width() * .5 - 2., max(rect.width() * .58, 210.))
            ry = min(cy - 2., self.height() - cy - 2.,
                     max((self.content_bottom - self.upper_y) * .68 + 16., 42.))
            p.translate(cx, cy)
            p.scale(1., max(.1, ry) / max(1., rx))
            grad = QRadialGradient(0., 0., rx)
            grad.setColorAt(0., QColor(10, 11, 16, 152))
            grad.setColorAt(.46, QColor(10, 11, 16, 112))
            grad.setColorAt(.78, QColor(10, 11, 16, 32))
            grad.setColorAt(1., QColor(10, 11, 16, 0))
            p.setPen(Qt.NoPen)
            p.setBrush(grad)
            p.drawEllipse(QPointF(0., 0.), rx, rx)
            p.restore()
        if self.hover_alpha > .01 and not self.locked:
            self._draw_glass_card(p, rect, self.hover_alpha)

    def _draw_hover_meta(self, p, rect):
        if self.hover_alpha <= .02 or self.locked or rect.width() < 400. or not self._has_meta():
            return
        meta = ' · '.join(filter(None, (self.data.get('title'), self.data.get('artist'))))
        if not meta:
            return
        btn_total = len(self.buttons) * 30 + (len(self.buttons) - 1) * 5
        left = rect.left() + 14.
        max_right = rect.right() - 12. - btn_total - 10.
        if max_right - left < 60.:
            return
        p.save()
        p.setOpacity(self.fade * self.hover_alpha)
        meta_y = getattr(self, '_toolbar_btn_y', 10) + 3.
        box = QRectF(left, meta_y, 18., 18.)
        shape = QPainterPath()
        shape.addRoundedRect(box, 4., 4.)
        pix = self.data.get('cover')
        hi = QColor(self.cfg.get('bar_highlight_color', '#EF6B6B'))
        if isinstance(pix, QPixmap) and not pix.isNull():
            side = min(pix.width(), pix.height())
            p.save()
            p.setClipPath(shape)
            p.drawPixmap(box, pix, QRectF((pix.width() - side) * .5, (pix.height() - side) * .5, side, side))
            p.restore()
        else:
            p.fillPath(shape, QColor(34, 36, 48, 220))
            p.setPen(Qt.NoPen)
            p.setBrush(hi)
            p.drawEllipse(box.center(), 4.2, 4.2)
            p.setBrush(QColor('#111219'))
            p.drawEllipse(box.center(), 1.5, 1.5)
        font = QFont('Microsoft YaHei UI')
        font.setPixelSize(12)
        font.setStyleStrategy(QFont.PreferAntialias | QFont.PreferQuality)
        fm = QFontMetricsF(font)
        text_x = left + 24.
        room = max(1., max_right - text_x)
        elided = fm.elidedText(meta, Qt.ElideRight, room)
        p.setFont(font)
        p.setPen(QColor(232, 236, 248, 215))
        p.drawText(QPointF(text_x, meta_y + 9. + (fm.ascent() - fm.descent()) * .5), elided)
        p.restore()

    def _draw_styled_path(self, p, path, stroke_w, fill_brush):
        # Soft dual-layer drop shadow + refined dark ink outline (no harsh 2005 solid shadow)
        wide_col = QColor(8, 9, 14, 34)
        near_col = QColor(8, 9, 14, 72)
        wide_path = path.translated(0., 2.2)
        p.strokePath(wide_path, QPen(wide_col, stroke_w + 3.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.fillPath(wide_path, wide_col)
        near_path = path.translated(0., 1.4)
        p.strokePath(near_path, QPen(near_col, stroke_w + 1.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.fillPath(near_path, near_col)
        p.strokePath(path, QPen(QColor(10, 11, 16, 175), stroke_w, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.fillPath(path, fill_brush)

    def _main_fill_brush(self, text, fm, advance, progress, base_color, precise=False):
        hi = QColor(self.cfg.get('bar_highlight_color', '#EF6B6B'))
        prog = _clamp01(progress)
        if prog <= .001:
            return QBrush(base_color)
        if prog >= .999:
            grad = QLinearGradient(0., 0., 0., fm.height())
            grad.setColorAt(0., _lighten_color(hi, .24))
            grad.setColorAt(1., hi)
            return QBrush(grad)
        boundary = advance * prog
        if precise and text and 0. < prog < 1.:
            cursor = prog * len(text)
            i = int(cursor)
            cache = self.char_edges if text == self.data.get('text') else {}
            for j in (i, i + 1):
                if j not in cache:
                    cache[j] = fm.horizontalAdvance(text[:j])
            boundary = cache[i] + (cursor - i) * (cache[i + 1] - cache[i])
        w = 9.
        edge = -w + (advance + 2. * w) * (boundary / max(1., advance))
        grad = QLinearGradient(edge - w, 0., edge + w, 0.)
        grad.setColorAt(0., _lighten_color(hi, .14))
        grad.setColorAt(.32, _lighten_color(hi, .24))
        grad.setColorAt(1., base_color)
        return QBrush(grad)

    def _draw_line(self, p, text, font, cy, alpha=1., offset_x=0., offset_y=0., scale=1.,
                   main=False, progress=0., base_color=None, reveal=1., precise=False):
        if not text or alpha <= .005:
            return
        block = self._fit_bar_block(text, font, max_lines=2)
        lines = block['lines']
        if not lines:
            return
        used_font = block['font']
        fm = block['fm']
        widths = block['widths']
        line_h = block['line_h']
        sub_gap = block['sub_gap']
        block_h = block['block_h']
        backdrop = self.cfg.get('bar_backdrop', 'glass')
        stroke_w = (1.3 if backdrop == 'glass' else 2.0) * (1. if main else .84)
        base_col = base_color if base_color is not None else QColor('#F4F5FA' if main else '#EBEFF8')
        room = max(60., float(self.width()) - 56.)
        inset = (self.width() - room) * .5
        prog = _clamp01(progress)

        p.save()
        p.setOpacity(self.fade * _clamp01(alpha))
        if block['pan'] and len(lines) == 1:
            # Ultra-tight custom height: single-line karaoke-following horizontal pan (no '…')
            shown = lines[0]
            advance = widths[0]
            overflow = max(0., advance - room)
            boundary = advance * prog
            shift = min(overflow, max(0., boundary - room * .5))
            p.setClipRect(QRectF(inset, 0., room, self.height()))
            p.translate(inset - shift + offset_x, cy + offset_y)
            if scale != 1.:
                p.scale(scale, scale)
            p.translate(0., -fm.height() * .5)
            path = QPainterPath()
            path.addText(0., fm.ascent(), used_font, shown)
            fill_brush = (self._main_fill_brush(shown, fm, advance, prog, base_col, precise)
                          if main else QBrush(base_col))
            self._draw_styled_path(p, path, stroke_w, fill_brush)
            p.restore()
            # Soft left/right fade masks inside glass backdrop when panning
            if overflow > 0. and backdrop == 'glass':
                mask_w = min(18., room * .12)
                pill = self._pill_rect()
                bg_col = QColor(12, 13, 20, round(220 * _clamp01(alpha)))
                p.save()
                if shift > .5:
                    lg = QLinearGradient(inset, 0., inset + mask_w, 0.)
                    lg.setColorAt(0., bg_col)
                    lg.setColorAt(1., QColor(12, 13, 20, 0))
                    p.fillRect(QRectF(inset, max(pill.top() + 2., cy - line_h * .65), mask_w, line_h * 1.3), lg)
                if overflow - shift > .5:
                    rx = inset + room - mask_w
                    rg = QLinearGradient(rx, 0., rx + mask_w, 0.)
                    rg.setColorAt(0., QColor(12, 13, 20, 0))
                    rg.setColorAt(1., bg_col)
                    p.fillRect(QRectF(rx, max(pill.top() + 2., cy - line_h * .65), mask_w, line_h * 1.3), rg)
                p.restore()
            return

        p.translate(self.width() * .5 + offset_x, cy + offset_y)
        if scale != 1.:
            p.scale(scale, scale)
        total_w = max(1., sum(widths))
        total_chars = max(1, sum(len(ln) for ln in lines))
        cursor_chars = _clamp01(reveal) * total_chars if (main and reveal < .999) else float(total_chars)
        acc_w = 0.
        acc_chars = 0
        top_y = -block_h * .5

        for idx, (ln, lw) in enumerate(zip(lines, widths)):
            sub_y = top_y + idx * (line_h + sub_gap)
            sub_prog = _clamp01((prog * total_w - acc_w) / max(1., lw)) if main else 0.
            ln_len = len(ln)
            sub_precise = precise and len(lines) == 1

            p.save()
            p.translate(-lw * .5, sub_y)
            if main and reveal < .999:
                rem = cursor_chars - acc_chars
                if rem <= 0.:
                    p.restore()
                    acc_w += lw
                    acc_chars += ln_len
                    continue
                fill_brush = self._main_fill_brush(ln, fm, lw, sub_prog, base_col, sub_precise)
                if rem >= ln_len:
                    path = QPainterPath()
                    path.addText(0., fm.ascent(), used_font, ln)
                    self._draw_styled_path(p, path, stroke_w, fill_brush)
                else:
                    full_count = min(ln_len, int(math.floor(rem)))
                    head_t = rem - full_count
                    if full_count > 0:
                        prefix_path = QPainterPath()
                        prefix_path.addText(0., fm.ascent(), used_font, ln[:full_count])
                        self._draw_styled_path(p, prefix_path, stroke_w, fill_brush)
                    prefix_w = fm.horizontalAdvance(ln[:full_count]) if full_count > 0 else 0.
                    caret_x = prefix_w
                    if full_count < ln_len and head_t > .01:
                        ch = ln[full_count]
                        head_a = _ease_out_cubic(head_t)
                        caret_x = prefix_w + fm.horizontalAdvance(ch) * head_a
                        p.save()
                        p.setOpacity(self.fade * _clamp01(alpha) * head_a)
                        ch_path = QPainterPath()
                        ch_path.addText(prefix_w, fm.ascent(), used_font, ch)
                        self._draw_styled_path(p, ch_path, stroke_w, fill_brush)
                        p.restore()
                    caret_alpha = _clamp01((1. - reveal) / .10) if reveal > .90 else 1.
                    if caret_alpha > .02:
                        hi = QColor(self.cfg.get('bar_highlight_color', '#EF6B6B'))
                        hi.setAlpha(round(235 * caret_alpha))
                        caret_h = fm.height() * .74
                        caret_y = (fm.height() - caret_h) * .5
                        p.setPen(Qt.NoPen)
                        p.setBrush(hi)
                        p.drawRoundedRect(QRectF(caret_x + 1.5, caret_y, 2.5, caret_h), 1.25, 1.25)
            else:
                path = QPainterPath()
                path.addText(0., fm.ascent(), used_font, ln)
                fill_brush = (self._main_fill_brush(ln, fm, lw, sub_prog, base_col, sub_precise)
                              if main else QBrush(base_col))
                self._draw_styled_path(p, path, stroke_w, fill_brush)
            p.restore()
            acc_w += lw
            acc_chars += ln_len
        p.restore()

    def _paint(self, p):
        rect = self._pill_rect()
        self._draw_backdrop(p, rect)
        self._draw_hover_meta(p, rect)
        data = self.data
        cur_main = str(data.get('text') or '')
        cur_sub = self._sub_text(data)
        dual = self._effective_dual()
        lyric_vis = (1. - .88 * self.hover_alpha) if (getattr(self, '_hover_dims_lyric', False) and not self.locked) else 1.
        upper_cy = self.upper_y + self.main_block_h * .5
        lower_cy = self.lower_y + self.sub_block_h * .5
        travel = (lower_cy - upper_cy) if dual else max(28., self.main_block_h * .90)
        slide_px = min(72., max(36., travel * 1.4))

        now = time.monotonic()
        if self.transition != 'none' and self.trans_dur > 0.:
            t = self.phase = _clamp01((now - self.changed_at) / self.trans_dur)
        else:
            t = self.phase = 1.
        kind = self.transition if t < 1. else 'none'
        sample = _sample_bar_motion(kind, self.motion, t, travel, slide_px)

        trans_col = QColor(235, 238, 248, 215)
        preview_col = QColor(205, 210, 224, 175)
        cur_sub_col = trans_col if data.get('translation') else preview_col
        prev_sub_col = trans_col if self.prev_is_translation else preview_col
        main_base = QColor('#F4F5FA')

        # Outgoing lines use pre-switch centerlines so wrapped <-> single changes never cause a screen-space jump.
        out_upper_cy = self.prev_upper_cy if kind != 'none' else upper_cy
        out_lower_cy = self.prev_lower_cy if kind != 'none' else lower_cy
        if sample['out_main_alpha'] > .005 and self.prev_main:
            self._draw_line(
                p, self.prev_main, self.primary, out_upper_cy,
                alpha=sample['out_main_alpha'] * lyric_vis, offset_x=sample['out_main_x'],
                offset_y=sample['out_main_y'], scale=sample['out_main_scale'],
                main=True, progress=self.prev_progress, base_color=main_base,
            )
        if dual and sample['out_sub_alpha'] > .005 and self.prev_sub:
            self._draw_line(
                p, self.prev_sub, self.secondary, out_lower_cy,
                alpha=sample['out_sub_alpha'] * lyric_vis, offset_x=sample['out_sub_x'],
                offset_y=sample['out_sub_y'], scale=sample['out_sub_scale'],
                main=False, base_color=prev_sub_col,
            )

        # Incoming main line (handles smooth PROMOTE glide from previous lower_cy -> new upper_cy)
        if kind == 'promote' and dual:
            promo = sample['in_main_promo']
            sub_ratio = self.secondary.pointSizeF() / max(1., self.primary.pointSizeF())
            cy = out_lower_cy + (upper_cy - out_lower_cy) * promo
            scale = max(.5, sub_ratio + (1. - sub_ratio) * promo)
            color = _blend_color(preview_col, main_base, _clamp01(promo))
            self._draw_line(
                p, cur_main, self.primary, cy,
                alpha=sample['in_main_alpha'] * lyric_vis, offset_x=sample['in_main_x'],
                offset_y=sample['in_main_y'], scale=scale * sample['in_main_scale'],
                main=True, progress=self.display_progress, base_color=color,
                reveal=sample['in_main_reveal'], precise=bool(data.get('precise')),
            )
        else:
            self._draw_line(
                p, cur_main, self.primary, upper_cy,
                alpha=sample['in_main_alpha'] * lyric_vis, offset_x=sample['in_main_x'],
                offset_y=sample['in_main_y'], scale=sample['in_main_scale'],
                main=True, progress=self.display_progress, base_color=main_base,
                reveal=sample['in_main_reveal'], precise=bool(data.get('precise')),
            )

        # Incoming secondary line
        if dual and cur_sub:
            self._draw_line(
                p, cur_sub, self.secondary, lower_cy,
                alpha=sample['in_sub_alpha'] * lyric_vis, offset_x=sample['in_sub_x'],
                offset_y=sample['in_sub_y'], scale=sample['in_sub_scale'],
                main=False, base_color=cur_sub_col,
            )


class DynamicIslandWindow(_CompactWindow):
    DODGE_SEC = .14
    COVER_FADE_SEC = .32

    def __init__(self):
        super().__init__()
        self.screen_point = None
        self.hover_mode = 'auto_hide'
        self.hover_hidden = False
        self._hover_hiding = False
        self.dodge = self.dodge_from = self.dodge_target = 0.
        self.dodge_started = 0.
        self.anchor_rect = QRect()
        self.can_restore = None
        self.on_restore = None
        self.hover_watch = QTimer(self)
        self.hover_watch.setInterval(50)
        self.hover_watch.timeout.connect(self._poll_hover)
        self.buttons[1].set_accent(QColor('#1DA1F2'))
        self.amount = self.origin = self.target = 0.
        self.started = 0.
        self.delay = QTimer(self)
        self.delay.setSingleShot(True)
        self.delay.timeout.connect(self._expand)
        self.font_pt = 22
        self.sub_pt = 14
        self.eff_font_pt = 22
        self.eff_sub_pt = 14
        self.cover_size = 28
        self.wing_pad = 13
        self.inset = 76
        self.notch = True
        self.translation = ''
        self.primary = self._make_font(None, 22, True)
        self.secondary = self._make_font(None, 14, False)
        self.char_edges = {}
        self.compact_width = self.width_from = self.width_goal = 560.
        self.width_started = 0.
        self.compact_height = self.height_from = self.height_goal = 44.
        self.height_started = 0.
        self.dual_mix = self.dual_from = self.dual_goal = 0.
        self.dual_started = 0.
        self._snap_next_measure = False
        self.last_frame = time.monotonic()
        self.wave = self.age = 0.
        self.timed = False
        # Dual-track transition + 60fps progress + cover crossfade state
        self.island_motion = 'fluid'
        self.trans_active = False
        self.trans_dur = 0.
        self.trans_started = 0.
        self.prev_text = ''
        self.prev_translation = ''
        self.prev_progress = 1.
        self.prev_precise = False
        self.prev_font = None
        self.prev_sub_font = None
        self.prev_char_edges = {}
        self.prev_out_alpha_scale = 1.
        self.prev_out_x0 = 0.
        self.prev_out_y0 = 0.
        self.display_progress = 1.
        self.target_progress = 1.
        self.prev_cover = None
        self.cover_fade = 1.
        self.cover_fade_started = 0.

    def _make_font(self, host_font, px, bold=False):
        base = host_font if self.cfg.get('island_follow_font', False) else None
        font = QFont(base) if isinstance(base, QFont) else QFont('Microsoft YaHei UI')
        font.setPixelSize(max(10, int(round(px))))
        font.setBold(bool(bold))
        if not bold:
            font.setWeight(QFont.Normal)
        font.setStyleStrategy(QFont.PreferAntialias | QFont.PreferQuality)
        # Unify PreferNoHinting across measurement and painting so transition end never snaps glyph widths.
        font.setHintingPreference(QFont.PreferNoHinting)
        return font

    def _screen_area(self):
        screen = QApplication.screenAt(self.screen_point) if self.screen_point is not None else None
        return (screen or QApplication.primaryScreen()).geometry()

    def _cursor_pos(self):
        return QCursor.pos()

    def _can_expand(self):
        return self.hover_mode == 'expand' and not self.locked

    def _sync_hover_watch(self):
        if self.hover_mode == 'auto_hide' and (self.isVisible() or self.hover_hidden):
            if not self.hover_watch.isActive():
                self.hover_watch.start()
        else:
            self.hover_watch.stop()

    def suspend_auto_hide(self):
        self.hover_watch.stop()
        self.hover_hidden = False
        self.dodge = self.dodge_from = self.dodge_target = 0.

    def configure(self, cfg, screen_point=None):
        old_cfg = self.cfg
        self.cfg = cfg
        self.screen_point = screen_point
        self.locked = bool(cfg['island_locked'])
        if self.locked:
            self.hover = False
        self.hover_mode = cfg.get('island_hover_mode', 'auto_hide')
        self.island_motion = cfg.get('island_motion', 'fluid')
        if self.island_motion not in ISLAND_MOTIONS:
            self.island_motion = 'fluid'
        if (old_cfg.get('island_lyric_mode') != cfg.get('island_lyric_mode')
                or old_cfg.get('island_dual_line') != cfg.get('island_dual_line')
                or old_cfg.get('island_font_pt') != cfg.get('island_font_pt')
                or old_cfg.get('island_height') != cfg.get('island_height')):
            self._snap_next_measure = True
        self._set_input_transparent(self.locked or self.hover_mode == 'auto_hide')
        if not self._can_expand():
            self._collapse()
        if self.hover_mode != 'auto_hide':
            self.suspend_auto_hide()
        self._measure(snap_height=True)
        self._place()
        self._sync_hover_watch()
        if self.isVisible():
            self._tick()
        else:
            self.update()

    def _cover_key(self, pix):
        return pix.cacheKey() if isinstance(pix, QPixmap) and not pix.isNull() else 0

    def _effective_translation(self, data=None):
        data = self.data if data is None else data
        if self.cfg.get('island_lyric_mode', 'bilingual') != 'bilingual':
            return ''
        if not self.cfg.get('island_dual_line', True):
            return ''
        custom_h = int(self.cfg.get('island_height') or 0)
        # Ultra-slim custom heights (<48px) auto-collapse to single line to preserve legible main text.
        if 0 < custom_h < 48:
            return ''
        return (data.get('translation') or '').strip()

    def set_snapshot(self, data):
        old = self.data
        old_text = str(old.get('text') or '')
        old_trans = self.translation
        old_cover = old.get('cover')
        old_cover_key = self._cover_key(old_cover)
        new_cover_key = self._cover_key(data.get('cover'))
        new_text = str(data.get('text') or '')
        new_trans = self._effective_translation(data)
        line_changed = bool(old) and (data.get('line_key') != old.get('line_key')
                                      or new_text != old_text or new_trans != old_trans)
        now = time.monotonic()
        if old_cover_key != new_cover_key and (old_cover_key or new_cover_key):
            self.prev_cover = old_cover if old_cover_key else None
            self.cover_fade = 0. if self.isVisible() else 1.
            self.cover_fade_started = now
        if line_changed and (old_text or old_trans):
            # Rapid back-to-back cuts inherit the currently fading-in pose so there is no alpha/position snap.
            if self.trans_active and self.trans_dur > 0.:
                cur_t = _clamp01((now - self.trans_started) / self.trans_dur)
                cur_travel = min(16., max(32., float(self.compact_height)) * .34)
                cur_m = _sample_island_motion(self.island_motion, cur_t, cur_travel)
                self.prev_out_alpha_scale = max(.15, cur_m['in_alpha'])
                self.prev_out_x0 = cur_m['in_x']
                self.prev_out_y0 = cur_m['in_y']
            else:
                self.prev_out_alpha_scale = 1.
                self.prev_out_x0 = 0.
                self.prev_out_y0 = 0.
            self.prev_text = old_text
            self.prev_translation = old_trans
            # Freeze accurately so natural line completions never leave the last character half-gray.
            frozen = 1. if self.target_progress >= .92 else max(self.display_progress, self.target_progress)
            self.prev_progress = _clamp01(frozen)
            self.prev_precise = bool(old.get('precise'))
            self.prev_font = QFont(self.primary)
            self.prev_sub_font = QFont(self.secondary)
            self.prev_char_edges = dict(self.char_edges)
            self.trans_active = self.isVisible()
            self.trans_dur = _island_motion_duration(self.island_motion)
            self.trans_started = now
        target_prog = _clamp01(data.get('progress', 1.))
        if line_changed or not old:
            self.target_progress = target_prog
            self.display_progress = target_prog
        else:
            # Anti-jitter filter during active playback on the same line:
            # absorb tiny MediaSession clock backward hiccups (<4%) so the karaoke sweep stays monotonic.
            back_delta = self.display_progress - target_prog
            if data.get('playing') and 0. < back_delta < .04:
                self.target_progress = max(self.target_progress, self.display_progress)
            else:
                self.target_progress = target_prog
                if target_prog < self.display_progress:
                    self.display_progress = target_prog
        need_measure = any(data.get(k) != old.get(k) for k in ('text', 'translation', 'font'))
        self.data = data
        if data.get('playing') != old.get('playing'):
            playing = bool(data.get('playing'))
            self.buttons[1].setText('Ⅱ' if playing else '▶')
            self.buttons[1].set_playing(playing)
        if data.get('line_key') != old.get('line_key'):
            self.changed_at = now
            self._new_line()
        if need_measure:
            snap_h = (not self.isVisible()) or self._snap_next_measure
            self._snap_next_measure = False
            self._measure(data, snap_height=snap_h)
            self._place()
        else:
            self._snap_next_measure = False
        if self.isVisible():
            self._tick()

    def _new_line(self):
        self.age = 0.
        self.timed = False

    def _auto_compact_height(self):
        if self.translation:
            return max(68, self.font_pt + self.sub_pt + 32)
        return max(44, self.font_pt + 22)

    def _compact_height_goal(self):
        custom = int(self.cfg.get('island_height') or 0)
        return float(custom) if custom > 0 else float(self._auto_compact_height())

    def _sync_wing_geometry(self, compact_h, dual_mix=None):
        h = max(32., float(compact_h))
        dm = self.dual_mix if dual_mix is None else _clamp01(dual_mix)
        cover_ratio = .64 + (.54 - .64) * dm
        self.cover_size = max(20, min(58, round(h * cover_ratio)))
        self.wing_pad = max(12, round(self.cover_size * .45))
        self.inset = round(self.cover_size + self.wing_pad + 18) + (16 if self.notch else 0)

    def _sync_metrics_for_height(self, height_goal, data=None):
        # Always fit typography against height_goal (never per-frame spring compact_height)
        # so single <-> dual elastic breathing never causes integer font-size jitter.
        data = self.data if data is None else data
        h = max(32., float(height_goal))
        self._sync_wing_geometry(self.compact_height, self.dual_mix)
        avail = max(20., h - 10.)
        if self.translation:
            sub_ratio = .68 if h >= 82. else .64
            sub_target = max(12, round(self.font_pt * sub_ratio))
            gap = max(5, round(self.font_pt * (.34 if h >= 82. else .26)))
            needed = self.font_pt + sub_target + gap + 12.
            scale = min(1., avail / max(1., needed))
            eff_main = max(12, round(self.font_pt * scale))
            eff_sub = max(10, round(sub_target * scale))
        else:
            needed = self.font_pt + 8.
            scale = min(1., avail / max(1., needed))
            eff_main = max(14, round(self.font_pt * scale))
            eff_sub = self.sub_pt
        host_font = data.get('font')
        self.eff_font_pt = eff_main
        self.eff_sub_pt = eff_sub
        self.primary = self._make_font(host_font, eff_main, True)
        self.secondary = self._make_font(host_font, eff_sub, False)
        self.char_edges = {}

    def _measure(self, data=None, snap_height=False):
        data = self.data if data is None else data
        self.notch = self.cfg['island_style'] == 'notch'
        self.translation = self._effective_translation(data)
        self.font_pt = self.cfg.get('island_font_pt', 22)
        self.sub_pt = max(12, round(self.font_pt * 0.64))
        h_goal = self._compact_height_goal()
        d_goal = 1. if self.translation else 0.
        now = time.monotonic()
        if snap_height or not self.isVisible():
            self.compact_height = self.height_from = self.height_goal = h_goal
            self.dual_mix = self.dual_from = self.dual_goal = d_goal
        else:
            if h_goal != self.height_goal:
                self.height_from = self.compact_height
                self.height_goal = h_goal
                self.height_started = now
            if d_goal != self.dual_goal:
                self.dual_from = self.dual_mix
                self.dual_goal = d_goal
                self.dual_started = now
        self._sync_metrics_for_height(self.height_goal, data)
        area = self._screen_area()
        screen_limit = max(360, area.width() - 80)
        main = QFontMetricsF(self.primary).horizontalAdvance(data.get('text', ''))
        sub = QFontMetricsF(self.secondary).horizontalAdvance(self.translation)
        goal_cover = max(20, min(58, round(self.height_goal * (.54 if self.translation else .64))))
        goal_inset = round(goal_cover + max(12, round(goal_cover * .45)) + 18) + (16 if self.notch else 0)
        goal = min(screen_limit, max(self.cfg['island_width'], math.ceil(max(main, sub)) + goal_inset * 2))
        if goal != self.width_goal or not self.isVisible():
            self.width_from = self.compact_width if self.isVisible() else goal
            self.width_goal = goal
            self.width_started = now
            self.compact_width = self.width_from

    def _place(self):
        if not self.cfg:
            return
        area = self._screen_area()
        screen_limit = max(360, area.width() - 80)
        limit = min(area.width(), screen_limit)
        base = min(limit, self.compact_width)
        wide = min(limit, max(480, base))
        width = round(base + (wide - base) * self.amount)
        compact_h = max(32., float(self.compact_height))
        expanded_h = max(142, round(compact_h) + 74)
        height = round(compact_h + (expanded_h - compact_h) * self.amount)
        top = self.cfg['island_offset_y'] + (0 if self.notch else 8)
        point = QPoint(area.x() + (area.width() - width) // 2 + self.cfg['island_offset_x'],
                       area.y() + top)
        self.resize(width, height)
        placed = _clamp(point, self.size(), area)
        self.move(placed)
        self.anchor_rect = QRect(placed, self.size())
        self._controls(self.amount >= .97, height - 36)

    def enterEvent(self, event):
        if self._can_expand():
            self.hover = True
            self.delay.start(160)

    def leaveEvent(self, event):
        self.hover = False
        if self._can_expand():
            self.delay.start(240)

    def _expand(self):
        self.origin = self.amount
        self.target = float(self.hover and self._can_expand())
        self.started = time.monotonic()
        self._tick()

    def _collapse(self):
        self.delay.stop()
        self.amount = self.origin = self.target = 0.
        self.hover = False

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_hover_watch()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._collapse()
        self.trans_active = False
        self.prev_text = self.prev_translation = ''
        self.prev_cover = None
        self.cover_fade = 1.
        if not self._hover_hiding:
            self.suspend_auto_hide()
        self._place()

    def _poll_hover(self):
        if self.hover_mode != 'auto_hide':
            self.suspend_auto_hide()
            return
        if not self.isVisible() and not self.hover_hidden:
            self.hover_watch.stop()
            return
        rect = self.anchor_rect
        if not rect.isValid():
            return
        pos = self._cursor_pos()
        if self.hover_hidden or self.dodge_target >= 1.:
            inside = rect.adjusted(-8, -8, 8, 8).contains(pos)
        else:
            inside = rect.contains(pos)
        if inside:
            if not self.hover_hidden and self.dodge_target < 1.:
                self.dodge_from = self.dodge
                self.dodge_target = 1.
                self.dodge_started = time.monotonic()
                self._tick()
        else:
            if self.hover_hidden:
                if callable(self.can_restore) and not self.can_restore():
                    self.suspend_auto_hide()
                    return
                self.hover_hidden = False
                self.dodge_from = 1.
                self.dodge = 1.
                self.dodge_target = 0.
                self.dodge_started = time.monotonic()
                if callable(self.on_restore):
                    self.on_restore()
                else:
                    self.setAttribute(Qt.WA_ShowWithoutActivating, True)
                    self.show()
                self._tick()
            elif self.dodge_target > 0.:
                self.dodge_from = self.dodge
                self.dodge_target = 0.
                self.dodge_started = time.monotonic()
                self._tick()

    def _tick(self):
        now = time.monotonic()
        dt = min(.1, max(0., now - self.last_frame))
        self.last_frame = now
        playing = bool(self.data.get('playing'))
        if self.data.get('progress', 1.) < 1.:
            self.timed = True
        if playing:
            self.age += dt
        self.wave += (float(playing) - self.wave) * (1. - math.exp(-14 * dt))
        if abs(self.display_progress - self.target_progress) > .002:
            self.display_progress += (self.target_progress - self.display_progress) * (1. - math.exp(-20. * dt))
            if abs(self.display_progress - self.target_progress) <= .002:
                self.display_progress = self.target_progress
        else:
            self.display_progress = self.target_progress
        if self.trans_active and self.trans_dur > 0.:
            if (now - self.trans_started) >= self.trans_dur:
                self.trans_active = False
                self.prev_text = self.prev_translation = ''
        if self.cover_fade < 1.:
            self.cover_fade = _clamp01((now - self.cover_fade_started) / self.COVER_FADE_SEC)
            if self.cover_fade >= 1.:
                self.prev_cover = None
        if self.dodge != self.dodge_target:
            t = min(1., max(0., now - self.dodge_started) / self.DODGE_SEC)
            eased = 1. - (1. - t) ** 3
            self.dodge = (self.dodge_target if t >= 1.
                          else self.dodge_from + (self.dodge_target - self.dodge_from) * eased)
            if self.dodge >= 1. and self.dodge_target >= 1. and self.isVisible():
                self.hover_hidden = True
                self._hover_hiding = True
                try:
                    self.hide()
                finally:
                    self._hover_hiding = False
                return
        if (self.amount != self.target or self.compact_width != self.width_goal
                or self.compact_height != self.height_goal or self.dual_mix != self.dual_goal):
            # Critically damped response. Retarget from the current size on rapid cuts.
            for name, start, origin, target in (
                    ('amount', self.started, self.origin, self.target),
                    ('compact_width', self.width_started, self.width_from, self.width_goal),
                    ('compact_height', self.height_started, self.height_from, self.height_goal),
                    ('dual_mix', self.dual_started, self.dual_from, self.dual_goal)):
                u = max(0., now - start) * 22
                value = target if u >= 8 else target + (origin - target) * (1 + u) * math.exp(-u)
                setattr(self, name, value)
            # Only animate capsule wings/cover/inset smoothly; typography stays locked to height_goal.
            self._sync_wing_geometry(self.compact_height, self.dual_mix)
            self._place()
        self._schedule(self.trans_active or self.cover_fade < 1.
                       or self.amount != self.target
                       or self.compact_width != self.width_goal
                       or self.compact_height != self.height_goal
                       or self.dual_mix != self.dual_goal
                       or self.dodge != self.dodge_target
                       or abs(self.display_progress - self.target_progress) > .002
                       or playing or self.wave > .005)

    def _outline(self):
        w, h = float(self.width()), float(self.height())
        path = QPainterPath()
        if not self.notch:
            radius = min(h * .5, 44.)
            path.addRoundedRect(QRectF(self.rect()), radius, radius)
            return path
        ear = min(16., max(8., h * .36))
        max_r = min(44., max(16., h * .36))
        r = min(max_r, max(10., h - ear), max(10., (w - 2. * ear) * .5))
        path.moveTo(0., 0.)
        path.lineTo(w, 0.)
        path.arcTo(QRectF(w - ear, 0., 2. * ear, 2. * ear), 90., 90.)
        path.lineTo(w - ear, h - r)
        path.arcTo(QRectF(w - ear - 2. * r, h - 2. * r, 2. * r, 2. * r), 0., -90.)
        path.lineTo(ear + r, h)
        path.arcTo(QRectF(ear, h - 2. * r, 2. * r, 2. * r), -90., -90.)
        path.lineTo(ear, ear)
        path.arcTo(QRectF(-ear, 0., 2. * ear, 2. * ear), 0., 90.)
        path.closeSubpath()
        return path

    def _waveform(self, p, x, y, accent, scale=1.):
        p.save()
        p.translate(x, y)
        if scale != 1.:
            p.scale(scale, scale)
        p.setPen(Qt.NoPen)
        p.setBrush(accent)
        now = time.monotonic()
        slim = scale < .78
        bar_step = 7.8 if slim else 7.0
        bar_w = 3.4 if slim else 4.0
        for i in range(5):
            amp = (3.6 if slim else 4.0) + self.wave * (
                (12.5 if slim else 15.0) + (7.5 if slim else 10.0) * math.sin(now * (6 + i * .7) + i * 1.8))
            p.drawRoundedRect(QRectF((i - 2) * bar_step - bar_w * .5, -amp / 2, bar_w, amp), bar_w * .5, bar_w * .5)
        note = QPainterPath()
        note.moveTo(-2, 6)
        note.lineTo(-2, -9)
        note.lineTo(8, -12)
        note.lineTo(8, -7)
        note.lineTo(1, -5)
        note.lineTo(1, 6)
        note.closeSubpath()
        note.setFillRule(Qt.WindingFill)
        note.addEllipse(QRectF(-9, 3, 10, 8))
        # Dark knock-out outline keeps the white note crisp over blue bars even at 0.62x slim scale.
        p.strokePath(note, QPen(QColor('#000000'), 3.2 if slim else 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.fillPath(note, QColor(Qt.white))
        p.restore()

    def _draw_cover_pix(self, p, box, shape, pix, accent, opacity=1.):
        if opacity <= .005:
            return
        size = box.width()
        p.save()
        p.setOpacity(p.opacity() * opacity)
        if isinstance(pix, QPixmap) and not pix.isNull():
            side = min(pix.width(), pix.height())
            p.setClipPath(shape)
            p.drawPixmap(box, pix, QRectF((pix.width() - side) / 2, (pix.height() - side) / 2, side, side))
        else:
            p.setPen(QColor(255, 255, 255, 45))
            p.setBrush(QColor('#211f28'))
            p.drawEllipse(box)
            p.setBrush(Qt.NoBrush)
            for r in (.34, .42):
                p.drawEllipse(box.center(), size * r, size * r)
            p.setPen(Qt.NoPen)
            p.setBrush(accent)
            p.drawEllipse(box.center(), size * .19, size * .19)
            p.setBrush(Qt.black)
            p.drawEllipse(box.center(), 1.6, 1.6)
        p.restore()

    def _cover(self, p, box, accent, radius=7):
        shape = QPainterPath()
        shape.addRoundedRect(box, radius, radius)
        cur = self.data.get('cover')
        if self.cover_fade < 1. and self.prev_cover is not None:
            eased = _ease_in_out_sine(self.cover_fade)
            self._draw_cover_pix(p, box, shape, self.prev_cover, accent, 1. - eased)
            self._draw_cover_pix(p, box, shape, cur, accent, eased)
        else:
            self._draw_cover_pix(p, box, shape, cur, accent, 1.)

    def _text(self, p, value, font, cy, color, lyric=False, progress=None, precise=None,
              alpha=1., offset_x=0., offset_y=0., scale=1., halo=0., char_edges=None,
              clip_top=0., clip_bottom=None):
        room = self.width() - 2 * self.inset
        if not value or room <= 0 or alpha <= .005:
            return
        fm = QFontMetricsF(font)
        advance = fm.horizontalAdvance(value)
        prog = self.display_progress if progress is None else _clamp01(progress)
        is_precise = bool(self.data.get('precise')) if precise is None else bool(precise)
        edges = self.char_edges if char_edges is None else char_edges
        boundary = advance * prog
        if lyric and is_precise and 0. < prog < 1.:
            # Align provider character indices with proportional and mixed-script glyphs.
            cursor = prog * len(value)
            i = int(cursor)
            for j in (i, i + 1):
                if j not in edges:
                    edges[j] = fm.horizontalAdvance(value[:j])
            boundary = edges[i] + (cursor - i) * (edges[i + 1] - edges[i])
        overflow = max(0., advance - room)
        shift = 0.
        if overflow > 0.:
            if prog < 1. or self.timed:
                shift = min(overflow, max(0., boundary - room * .5))
            else:
                # Untimed titles pan back and forth, with a short rest at each end.
                phase = max(0., self.age - .6) * 36 / max(50., overflow)
                shift = overflow * (.5 - .5 * math.cos(phase * math.pi / 2))
            x = self.inset - shift
        else:
            x = (self.width() - advance) * .5
        c_bottom = self.height() if clip_bottom is None else clip_bottom
        clip_rect = QRectF(self.inset, clip_top, room, max(1., c_bottom - clip_top))
        p.save()
        p.setClipRect(clip_rect)
        base_op = p.opacity()
        p.setOpacity(base_op * _clamp01(alpha))
        moving = abs(offset_x) > .01 or abs(offset_y) > .01 or abs(scale - 1.) > .001 or overflow > 0.
        if moving:
            p.translate(self.width() * .5 + offset_x, cy + offset_y)
            if scale != 1.:
                p.scale(scale, scale)
            p.translate(-self.width() * .5, -cy)
            draw_x = x
            baseline_y = cy + (fm.ascent() - fm.descent()) * .5
        else:
            # Lock stationary glyph coordinates to integer pixels so sweeping the gradient never shimmers.
            draw_x = float(round(x))
            baseline_y = float(round(cy + (fm.ascent() - fm.descent()) * .5))
        p.setFont(font)
        # Soft dissolve halo is strictly attenuated by alpha and tinted subtly so unsung gray never flashes white.
        if halo > .005 and alpha > .05:
            p.save()
            p.setOpacity(base_op * _clamp01(halo * alpha * .65))
            p.setPen(QColor(210, 214, 224, 140))
            for dx, dy in ((-.7, 0.), (.7, 0.)):
                p.drawText(QPointF(draw_x + dx, baseline_y + dy), value)
            p.restore()
        if lyric and prog < 1.:
            # Map sweep across [-14, advance + 14] so progress=0 keeps first glyph fully unsung
            # and progress->1 finishes the final glyph smoothly without a jump.
            w_grad = 14.
            frac = boundary / max(1., advance)
            edge = draw_x - w_grad + (advance + 2. * w_grad) * frac
            gradient = QLinearGradient(edge - w_grad, 0., edge + w_grad, 0.)
            gradient.setColorAt(0., QColor('#FFFFFF'))
            gradient.setColorAt(.35, QColor('#E8E9F0'))
            gradient.setColorAt(1., QColor('#6E6E78'))
            p.setPen(QPen(QBrush(gradient), 1.))
        else:
            p.setPen(color)
        p.drawText(QPointF(draw_x, baseline_y), value)
        p.restore()
        sliding = abs(offset_x) > .5
        return (overflow > 0. or sliding), (shift > .5 or offset_x < -.5), ((overflow - shift) > .5 or offset_x > .5)

    def _paint(self, p):
        data, w, h = self.data, self.width(), self.height()
        if self.dodge > 0.:
            p.translate(0., -h * self.dodge)
            p.setOpacity(self.fade * max(0., 1. - self.dodge))
        accent = data.get('accent', QColor('#1DA1F2'))
        outline = self._outline()
        p.fillPath(outline, QColor('#000000'))
        # Keep both wings symmetrical as the card extends downwards.
        t = self.amount
        expanded_cy = (h - 30) * .5
        cy = h * .5 + t * (expanded_cy - h * .5)
        cover_size = self.cover_size
        half = cover_size * .5
        wing_x = self.inset - (half + self.wing_pad)
        wave_scale = max(.62, min(1.45, cover_size / 36.))
        self._waveform(p, wing_x, cy, accent, wave_scale)
        cover_r = max(4.5, min(10., round(cover_size * .20, 1)))
        self._cover(p, QRectF(w - wing_x - half, cy - half, cover_size, cover_size), accent, cover_r)

        compact_h = max(32., float(self.compact_height))
        travel = min(16., compact_h * .34)
        if self.trans_active and self.trans_dur > 0.:
            trans_t = _clamp01((time.monotonic() - self.trans_started) / self.trans_dur)
        else:
            trans_t = 1.
        motion = _sample_island_motion(self.island_motion, trans_t, travel)
        clip_top = max(2., (h - compact_h) * .5 - 2.) if t > .01 else 2.
        clip_bottom = min(h - 2., (h - 54.) if t > .5 else (h - 2.))

        def line_centers(has_sub, main_px, sub_px):
            if has_sub:
                gap = max(5, min(12, round(main_px * (.34 if compact_h >= 82. else .26))))
                return cy - (sub_px + gap) * .5, cy + (main_px + gap) * .5
            return cy, cy

        def ink_split(main_font, sub_font, m_cy, s_cy):
            fm_m = QFontMetricsF(main_font)
            fm_s = QFontMetricsF(sub_font)
            main_ink_bot = m_cy + (fm_m.ascent() - fm_m.descent()) * .5 + fm_m.descent()
            sub_ink_top = s_cy + (fm_s.ascent() - fm_s.descent()) * .5 - fm_s.ascent()
            return (main_ink_bot + sub_ink_top) * .5

        dual_out = bool(self.prev_translation)
        dual_in = bool(self.translation)
        m_cy, s_cy = line_centers(dual_in, self.eff_font_pt, self.eff_sub_pt)
        in_split = ink_split(self.primary, self.secondary, m_cy, s_cy) if dual_in else clip_bottom
        fade_left = fade_right = False
        # Outgoing previous lyric & translation (frozen progress — never flashes white!)
        if motion['out_alpha'] > .005 and (self.prev_text or self.prev_translation):
            pf = self.prev_font or self.primary
            psf = self.prev_sub_font or self.secondary
            om_cy, os_cy = line_centers(dual_out, pf.pixelSize(), psf.pixelSize())
            out_split = ink_split(pf, psf, om_cy, os_cy) if dual_out else clip_bottom
            out_main_clip_bot = out_split if dual_out else clip_bottom
            out_sub_clip_top = out_split if dual_out else clip_top
            out_a = motion['out_alpha'] * self.prev_out_alpha_scale
            out_x = motion['out_x'] + self.prev_out_x0 * motion['out_alpha']
            out_y = motion['out_y'] + self.prev_out_y0 * motion['out_alpha']
            if self.prev_text:
                res = self._text(
                    p, self.prev_text, pf, om_cy, QColor('#FFFFFF'), lyric=True,
                    progress=self.prev_progress, precise=self.prev_precise,
                    alpha=out_a, offset_x=out_x, offset_y=out_y,
                    scale=motion['out_scale'], halo=motion['out_blur_halo'],
                    char_edges=self.prev_char_edges, clip_top=clip_top, clip_bottom=out_main_clip_bot,
                )
                if res and res[0]:
                    fade_left = fade_left or res[1]
                    fade_right = fade_right or res[2]
            if self.prev_translation:
                res = self._text(
                    p, self.prev_translation, psf, os_cy, QColor('#A8A8B2'), lyric=False,
                    alpha=out_a * out_a, offset_x=out_x * .85,
                    offset_y=out_y * .65, scale=motion['out_scale'],
                    clip_top=out_sub_clip_top, clip_bottom=clip_bottom,
                )
                if res and res[0]:
                    fade_left = fade_left or res[1]
                    fade_right = fade_right or res[2]

        # Incoming current lyric & translation (clip only while actively translating so settled descenders never clip)
        in_main_clip_bot = (in_split + 2.) if (dual_in and trans_t < 1.) else clip_bottom
        in_sub_clip_top = (in_split - 1.) if (dual_in and trans_t < 1.) else clip_top
        res = self._text(
            p, data.get('text', ''), self.primary, m_cy, QColor('#FFFFFF'), lyric=True,
            alpha=motion['in_alpha'], offset_x=motion['in_x'], offset_y=motion['in_y'],
            scale=motion['in_scale'], clip_top=clip_top, clip_bottom=in_main_clip_bot,
        )
        if res and res[0]:
            fade_left = fade_left or res[1]
            fade_right = fade_right or res[2]
        if self.translation:
            res = self._text(
                p, self.translation, self.secondary, s_cy, QColor('#A8A8B2'), lyric=False,
                alpha=motion['in_sub_alpha'], offset_x=motion['in_sub_x'], offset_y=motion['in_sub_y'],
                scale=motion['in_sub_scale'], clip_top=in_sub_clip_top, clip_bottom=clip_bottom,
            )
            if res and res[0]:
                fade_left = fade_left or res[1]
                fade_right = fade_right or res[2]

        # Soft vertical feather fade enveloped by sin(pi * t) so opacity smoothly returns to 0 at t=0 and t=1.
        room = w - 2 * self.inset
        env = math.sin(math.pi * trans_t) if trans_t < 1. else 0.
        if env > .01 and room > 0 and self.island_motion in ('fluid', 'spring'):
            v_fade = min(8., compact_h * .14)
            p.save()
            p.setClipRect(QRectF(self.inset, clip_top, room, max(1., clip_bottom - clip_top)))
            tg = QLinearGradient(0., clip_top, 0., clip_top + v_fade)
            tg.setColorAt(0., QColor(0, 0, 0, round(255 * env)))
            tg.setColorAt(1., QColor(0, 0, 0, 0))
            p.fillRect(QRectF(self.inset, clip_top, room, v_fade), tg)
            bg = QLinearGradient(0., clip_bottom - v_fade, 0., clip_bottom)
            bg.setColorAt(0., QColor(0, 0, 0, 0))
            bg.setColorAt(1., QColor(0, 0, 0, round(255 * env)))
            p.fillRect(QRectF(self.inset, clip_bottom - v_fade, room, v_fade), bg)
            if dual_out or dual_in:
                mid_fade = 4.
                sg = QLinearGradient(0., in_split, 0., in_split + mid_fade)
                sg.setColorAt(0., QColor(0, 0, 0, round(180 * env)))
                sg.setColorAt(1., QColor(0, 0, 0, 0))
                p.fillRect(QRectF(self.inset, in_split, room, mid_fade), sg)
            p.restore()
        if (fade_left or fade_right) and room > 0:
            mask_w = min(14., room * .22)
            band_h = max(1., clip_bottom - clip_top)
            p.save()
            p.setClipRect(QRectF(self.inset, clip_top, room, band_h))
            if fade_left:
                lg = QLinearGradient(self.inset, 0., self.inset + mask_w, 0.)
                lg.setColorAt(0., QColor(0, 0, 0, 255))
                lg.setColorAt(1., QColor(0, 0, 0, 0))
                p.fillRect(QRectF(self.inset, clip_top, mask_w, band_h), lg)
            if fade_right:
                rx = self.inset + room - mask_w
                rg = QLinearGradient(rx, 0., rx + mask_w, 0.)
                rg.setColorAt(0., QColor(0, 0, 0, 0))
                rg.setColorAt(1., QColor(0, 0, 0, 255))
                p.fillRect(QRectF(rx, clip_top, mask_w, band_h), rg)
            p.restore()

        if t > .84:
            p.setOpacity(self.fade * max(0., 1. - self.dodge) * (t - .84) / .16)
            meta = ' · '.join(filter(None, (data.get('title'), data.get('artist'))))
            font = _font(None, 13)
            meta = QFontMetricsF(font).elidedText(meta, Qt.ElideRight, max(1, w - 2 * self.inset))
            self._text(p, meta, font, 16, accent, progress=1., alpha=1.)
            duration = data.get('duration_ms', 0)
            ratio = min(1., data.get('position_ms', 0) / duration) if duration > 0 else 0.
            margin = 40 if self.notch else 38
            p.fillRect(QRectF(margin, h - 51, w - margin * 2, 3), QColor(255, 255, 255, 44))
            p.fillRect(QRectF(margin, h - 51, (w - margin * 2) * ratio, 3), accent)


class _AutoHeightSpinBox(QSpinBox):
    """Smart height spinbox: 0 means '自动'; +/- from 0 steps around the current auto height."""

    def __init__(self, lo, hi, auto_height_fn, step=4, parent=None):
        super().__init__(parent)
        self._lo = int(lo)
        self._hi = int(hi)
        self._step = max(1, int(step))
        self._auto_height_fn = auto_height_fn
        self.setRange(0, self._hi)
        self.setSingleStep(self._step)
        self.setSpecialValueText('自动')
        self.setSuffix(' px')
        self.setKeyboardTracking(False)
        self.editingFinished.connect(self._clamp_manual_input)

    def _round_to_step(self, value):
        return int(round(value / self._step) * self._step)

    def _clamp_manual_input(self):
        v = self.value()
        if 0 < v < self._lo:
            self.setValue(self._lo)

    def valueFromText(self, text):
        raw = str(text or '').strip()
        if not raw or raw == self.specialValueText():
            return 0
        val = super().valueFromText(text)
        if 0 < val < self._lo:
            return self._lo
        return val

    def stepEnabled(self):
        # Allow stepping both up AND down from 0 ('自动') so UI '-' button, Down key and wheel work!
        if self.value() == 0:
            return QAbstractSpinBox.StepUpEnabled | QAbstractSpinBox.StepDownEnabled
        flags = QAbstractSpinBox.StepDownEnabled
        if self.value() < self._hi:
            flags |= QAbstractSpinBox.StepUpEnabled
        return flags

    def stepBy(self, steps):
        if steps == 0:
            return
        cur = self.value()
        if cur == 0:
            auto_h = float(self._auto_height_fn()) if callable(self._auto_height_fn) else float(self._lo)
            if steps > 0:
                target = min(self._hi, max(self._lo, self._round_to_step(auto_h + self._step * steps)))
            else:
                target = max(self._lo, min(self._hi, self._round_to_step(auto_h + self._step * steps)))
            self.setValue(target)
            return
        nxt = cur + steps * self._step
        if steps < 0 and (cur <= self._lo or nxt < self._lo):
            self.setValue(0)
        else:
            self.setValue(max(self._lo, min(self._hi, nxt)))


class ModeCard(QFrame):
    changed = pyqtSignal(dict)
    art_lyric_changed = pyqtSignal(str)

    def __init__(self, cfg, height_provider=None, art_mode_getter=None):
        super().__init__()
        self.setObjectName('settingsCard')
        self.setProperty('extOverlayModes', True)
        self.fields = {}
        self.pages = {}
        self.page_headers = {}
        self._cfg = dict(cfg)
        self._height_provider = height_provider
        self._art_mode_getter = art_mode_getter
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(12, 9, 12, 9)
        self.box.setSpacing(6)
        header = QHBoxLayout()
        header.setSpacing(8)
        title = QLabel('歌词呈现形态')
        title.setObjectName('cardTitle')
        hint = QLabel('可同时开启多项 · 托盘右键可随时开关')
        hint.setStyleSheet('color:rgba(218,220,235,165);font-size:11px;background:transparent;border:none;')
        header.addWidget(title)
        header.addWidget(hint)
        header.addStretch()
        self.box.addLayout(header)
        switches = QHBoxLayout()
        self.box.addLayout(switches)
        self.group = QButtonGroup(self)
        self.group.setExclusive(False)
        self.mode_buttons = {}
        for i, label in enumerate(('✦ 艺术悬浮提词', '▤ 传统桌面歌词', '● 灵动岛歌词')):
            mode_key = MODES[i]
            button = QPushButton(label)
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.setCursor(Qt.PointingHandCursor)
            button.setObjectName('extOverlayModeBtn')
            button.setStyleSheet('QPushButton:checked{background:rgba(181,125,149,85);'
                                 'border:1px solid #dc98b6;border-radius:8px;font-weight:700}')
            button.clicked.connect(lambda checked, m=mode_key: self._on_mode_toggled(m, checked))
            self.group.addButton(button, i)
            self.mode_buttons[mode_key] = button
            switches.addWidget(button, 1)

        art = self._page('teleprompter', '✦ 艺术悬浮提词设置')
        row = self._row(art)
        self.art_lyric_combo = QComboBox()
        for label, value in (('仅正文', 'original'), ('双语', 'bilingual')):
            self.art_lyric_combo.addItem(label, value)
        self.art_lyric_combo.activated[int].connect(
            lambda i: self.art_lyric_changed.emit(self.art_lyric_combo.itemData(i)))
        row.addWidget(QLabel('词显'))
        row.addWidget(self.art_lyric_combo)
        art_tip = QLabel('独立控制艺术提词，不影响桌面歌词与灵动岛')
        art_tip.setStyleSheet('color:rgba(218,220,235,155);font-size:11px;background:transparent;border:none;')
        row.addWidget(art_tip)
        row.addStretch()

        bar = self._page('desktop_bar', '▤ 传统桌面歌词设置')
        row = self._row(bar)
        self._check(row, 'bar_locked', '锁定穿透')
        self._check(row, 'bar_dual_line', '双行显示')
        self._combo(row, 'bar_lyric_mode', '词显',
                    [('双语', 'bilingual'), ('仅正文', 'original'), ('仅译文', 'translation')])
        self._check(row, 'bar_follow_font', '跟随艺术字体')
        self._reset(row, '重置位置', dict(bar_x=None, bar_y=None))
        row.addStretch()
        row = self._row(bar)
        self._combo(row, 'bar_backdrop', '背景',
                    [('毛玻璃胶囊', 'glass'), ('柔和暗晕', 'glow'), ('极简透明', 'transparent')])
        self._combo(row, 'bar_motion', '转场',
                    zip(('柔滑上推', '逐字打字', '轻盈回弹', '清风侧滑', '水墨淡融', '随机灵动'), MOTIONS))
        self._combo(row, 'bar_highlight_color', '高亮色',
                    [('珊瑚红', '#EF6B6B'), ('玫瑰粉', '#E3A7B3'), ('晴空蓝', '#7CC8FF'),
                     ('琥珀金', '#FFC486'), ('纯白', '#FFFFFF')])
        row.addStretch()
        row = self._row(bar)
        self._spin(row, 'bar_font_pt', '字号', 14, 48)
        self._spin(row, 'bar_width', '宽度', 360, 1600, step=20)
        self._auto_height(row, 'bar_height', '高度', 56, 260, self._estimate_bar_height)
        row.addStretch()

        island = self._page('dynamic_island', '● 灵动岛歌词设置')
        row = self._row(island)
        self._check(row, 'island_locked', '锁定穿透')
        self._combo(row, 'island_lyric_mode', '词显',
                    [('双语', 'bilingual'), ('仅正文', 'original'), ('仅译文', 'translation')])
        self._check(row, 'island_follow_font', '跟随艺术字体')
        self._combo(row, 'island_hover_mode', '悬停',
                    [('自动避让隐藏', 'auto_hide'), ('展开音乐卡片', 'expand'), ('无动作', 'none')])
        self._reset(row, '居中复位', dict(island_offset_x=0, island_offset_y=0))
        row.addStretch()
        row = self._row(island)
        self._combo(row, 'island_style', '外观', [('贴顶刘海', 'notch'), ('悬浮胶囊', 'pill')])
        self._combo(row, 'island_motion', '转场',
                    [('灵动上浮', 'fluid'), ('柔光淡融', 'dissolve'), ('清风横滑', 'slide'), ('果冻弹跃', 'spring')])
        self._spin(row, 'island_font_pt', '字号', 16, 34)
        self._spin(row, 'island_width', '长度', 300, 1600, step=20)
        self._auto_height(row, 'island_height', '高度', 32, 160, self._estimate_island_height)
        row.addStretch()
        row = self._row(island)
        self._spin(row, 'island_offset_x', '左右偏移', -800, 800)
        self._spin(row, 'island_offset_y', '顶部边距', 0, 300)
        row.addStretch()
        self.sync(cfg)

    def _on_mode_toggled(self, mode_key, checked):
        enabled = [m for m in MODES if self.mode_buttons[m].isChecked()]
        if not enabled:
            # Always keep at least one mode checked.
            btn = self.mode_buttons[mode_key]
            blocked = btn.blockSignals(True)
            try:
                btn.setChecked(True)
            finally:
                btn.blockSignals(blocked)
            return
        focus_mode = mode_key if checked else (
            self._cfg.get('mode') if self._cfg.get('mode') in enabled else enabled[-1])
        self.changed.emit({'enabled_modes': enabled, 'mode': focus_mode})

    def _estimate_island_height(self):
        if callable(self._height_provider):
            try:
                live = self._height_provider('dynamic_island')
                if live and live > 0:
                    return float(live)
            except Exception:
                pass
        pt = int(self._cfg.get('island_font_pt', 22))
        if self._cfg.get('island_lyric_mode', 'bilingual') == 'bilingual' and self._cfg.get('island_dual_line', True):
            return max(68, pt + max(12, round(pt * .64)) + 32)
        return max(44, pt + 22)

    def _estimate_bar_height(self):
        if callable(self._height_provider):
            try:
                live = self._height_provider('desktop_bar')
                if live and live > 0:
                    return float(live)
            except Exception:
                pass
        pt = int(self._cfg.get('bar_font_pt', 24))
        main_f = QFont('Microsoft YaHei UI')
        main_f.setPointSizeF(float(pt))
        main_f.setBold(True)
        main_h = math.ceil(QFontMetricsF(main_f).height())
        if self._cfg.get('bar_dual_line', True):
            sub_f = QFont('Microsoft YaHei UI')
            sub_f.setPointSizeF(float(max(9, round(pt * .70))))
            sub_h = math.ceil(QFontMetricsF(sub_f).height())
            return 62 + main_h + max(10, round(main_h * .26)) + sub_h
        return 62 + main_h

    def _page(self, name, caption=None):
        widget = self.pages[name] = QFrame()
        widget.setObjectName(f'extModePage_{name}')
        widget.setStyleSheet(
            f'QFrame#extModePage_{name}{{'
            'background:rgba(255,255,255,10);'
            'border:1px solid rgba(255,255,255,24);'
            'border-radius:8px;}'
            f'QFrame#extModePage_{name} QLabel,QFrame#extModePage_{name} QCheckBox{{'
            'background:transparent;border:none;}}'
        )
        self.box.addWidget(widget)
        box = QVBoxLayout(widget)
        box.setContentsMargins(9, 6, 9, 7)
        box.setSpacing(5)
        if caption:
            lbl = QLabel(caption)
            lbl.setStyleSheet('color:rgba(232,190,210,235);font-size:11px;font-weight:700;'
                              'background:transparent;border:none;')
            self.page_headers[name] = lbl
            box.addWidget(lbl)
        return box

    def sync_art_mode(self, mode):
        mode = 'bilingual' if mode == 'bilingual' else 'original'
        combo = getattr(self, 'art_lyric_combo', None)
        if combo is None:
            return
        blocked = combo.blockSignals(True)
        try:
            idx = combo.findData(mode)
            if idx >= 0:
                combo.setCurrentIndex(idx)
        finally:
            combo.blockSignals(blocked)

    @staticmethod
    def _row(box):
        row = QHBoxLayout()
        row.setSpacing(6)
        box.addLayout(row)
        return row

    def _reset(self, row, text, changes):
        btn = QPushButton(text)
        btn.setAutoDefault(False)
        btn.clicked.connect(lambda: self.changed.emit(changes))
        row.addWidget(btn)

    def _check(self, row, key, text):
        widget = self.fields[key] = QCheckBox(text)
        widget.clicked.connect(lambda value: self.changed.emit({key: value}))
        row.addWidget(widget)

    def _combo(self, row, key, text, pairs):
        widget = self.fields[key] = QComboBox()
        for label, value in pairs:
            widget.addItem(label, value)
        widget.activated[int].connect(lambda i: self.changed.emit({key: widget.itemData(i)}))
        row.addWidget(QLabel(text))
        row.addWidget(widget)

    def _spin(self, row, key, text, lo, hi, step=1):
        widget = self.fields[key] = QSpinBox()
        widget.setRange(lo, hi)
        if step > 1:
            widget.setSingleStep(step)
        widget.setKeyboardTracking(False)
        widget.valueChanged.connect(lambda value: self.changed.emit({key: value}))
        row.addWidget(QLabel(text))
        row.addWidget(widget)

    def _auto_height(self, row, key, text, lo, hi, auto_fn):
        widget = self.fields[key] = _AutoHeightSpinBox(lo, hi, auto_fn, step=4)
        def on_changed(value, k=key, low=lo):
            clamped = 0 if value <= 0 else max(low, value)
            if clamped != value:
                blocked = widget.blockSignals(True)
                try:
                    widget.setValue(clamped)
                finally:
                    widget.blockSignals(blocked)
            self.changed.emit({k: clamped})
        widget.valueChanged.connect(on_changed)
        row.addWidget(QLabel(text))
        row.addWidget(widget)

    def sync(self, cfg):
        self._cfg = dict(cfg)
        enabled = list(cfg.get('enabled_modes') or [cfg.get('mode', 'teleprompter')])
        for m in MODES:
            btn = self.mode_buttons[m]
            blocked = btn.blockSignals(True)
            try:
                btn.setChecked(m in enabled)
            finally:
                btn.blockSignals(blocked)
        for name, page in self.pages.items():
            page.setVisible(name in enabled)
            hdr = self.page_headers.get(name)
            if hdr is not None:
                hdr.setVisible(name in enabled)
        for key, field in self.fields.items():
            blocked = field.blockSignals(True)
            try:
                if isinstance(field, QCheckBox):
                    field.setChecked(cfg[key])
                elif isinstance(field, QSpinBox):
                    field.setValue(cfg[key])
                else:
                    idx = field.findData(cfg[key])
                    if idx < 0:
                        field.addItem(cfg[key], cfg[key])
                        idx = field.count() - 1
                    field.setCurrentIndex(idx)
            finally:
                field.blockSignals(blocked)
        if callable(self._art_mode_getter):
            try:
                self.sync_art_mode(self._art_mode_getter())
            except Exception:
                pass

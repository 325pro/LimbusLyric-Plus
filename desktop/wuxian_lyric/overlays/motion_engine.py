"""Deterministic 8-entrance / 10-exit artistic motion engine for WuxianLyric v3.0.0.

Faithful Python port of Android v1.7.1 ``LyricMotionEngine.kt`` with 32-bit seeded
hashing, Fisher-Yates per-glyph rank shuffling, and normalized ``exit_flavor``
(``0.0..1.0``) modulation across block-level and per-glyph exit curves.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

from ..models import EntranceStyle, ExitStyle

ENTRANCE_POOL: tuple[EntranceStyle, ...] = (
    EntranceStyle.SMART,
    EntranceStyle.SOFT,
    EntranceStyle.TYPEWRITER,
    EntranceStyle.RISE,
    EntranceStyle.SLIDE,
    EntranceStyle.BOUNCE,
    EntranceStyle.TOKEN,
)

EXIT_POOL: tuple[ExitStyle, ...] = (
    ExitStyle.FADE,
    ExitStyle.PER_CHAR,
    ExitStyle.WIPE_LTR,
    ExitStyle.WIPE_RTL,
    ExitStyle.SHRINK,
    ExitStyle.HOP_DROP,
    ExitStyle.SOFT_DRIFT,
    ExitStyle.BLUR_DECAY,
)


@dataclass(frozen=True)
class GlyphEntrancePose:
    """Per-glyph entrance transform and visibility state at a given timestamp."""

    alpha: float
    dx: float = 0.0
    dy: float = 0.0
    scale: float = 1.0
    show_caret: bool = False


@dataclass(frozen=True)
class BlockExitPose:
    """Whole-line exit transform state for block-level exit animations."""

    alpha: float
    dx: float = 0.0
    dy: float = 0.0
    scale: float = 1.0
    rot_deg: float = 0.0
    scatter_radius_px: float = 0.0


@dataclass(frozen=True)
class GlyphExitPose:
    """Per-glyph exit transform and optional trailing ghost state."""

    alpha: float
    dx: float = 0.0
    dy: float = 0.0
    scale: float = 1.0
    rot_deg: float = 0.0
    ghost_alpha: float = 0.0
    ghost_dx: float = 0.0
    ghost_dy: float = 0.0
    ghost_scale_x: float = 1.0
    ghost_scale_y: float = 1.0
    ghost_rot_deg: float = 0.0


def _clamp(value: float, lo: float, hi: float) -> float:
    if value < lo:
        return lo
    if value > hi:
        return hi
    return value


def _clamp_int(value: int, lo: int, hi: int) -> int:
    if value < lo:
        return lo
    if value > hi:
        return hi
    return value


def _mix_seed(seed: int, salt: int) -> int:
    """32-bit deterministic avalanche hash matching Android LyricMotionEngine."""
    x = (int(seed) ^ int(salt)) & 0xFFFFFFFF
    x = ((x ^ (x >> 16)) * 0x45D9F3B) & 0xFFFFFFFF
    x = ((x ^ (x >> 16)) * 0x45D9F3B) & 0xFFFFFFFF
    return (x ^ (x >> 16)) & 0xFFFFFFFF


def _unit_hash(seed: int, salt: int) -> float:
    return (_mix_seed(seed, salt) & 0x00FFFFFF) / float(0x00FFFFFF)


def _coerce_entrance(style: EntranceStyle | str) -> EntranceStyle:
    if isinstance(style, EntranceStyle):
        return style
    try:
        return EntranceStyle(str(style).strip().lower())
    except ValueError:
        return EntranceStyle.SMART


def _coerce_exit(style: ExitStyle | str) -> ExitStyle:
    if isinstance(style, ExitStyle):
        return style
    try:
        return ExitStyle(str(style).strip().lower())
    except ValueError:
        return ExitStyle.FADE


def _normalize_flavor(exit_flavor: float) -> float:
    """Normalize exit_flavor to ``[0.0, 1.0]`` (also tolerates ``0..100`` percentages)."""
    try:
        val = float(exit_flavor)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(val):
        return 0.0
    if val > 1.0:
        val = val / 100.0
    return _clamp(val, 0.0, 1.0)


def _round_half_up(val: float) -> int:
    return int(math.floor(val + 0.5))


class LyricMotionEngine:
    """Pure-math animation sampler for all 8 entrance styles and 10 exit styles."""

    ENTRANCE_POOL: tuple[EntranceStyle, ...] = ENTRANCE_POOL
    EXIT_POOL: tuple[ExitStyle, ...] = EXIT_POOL

    @staticmethod
    def quad_out(p: float) -> float:
        x = _clamp(float(p), 0.0, 1.0)
        inv = 1.0 - x
        return 1.0 - inv * inv

    @staticmethod
    def smoothstep(p: float) -> float:
        x = _clamp(float(p), 0.0, 1.0)
        return x * x * (3.0 - 2.0 * x)

    @staticmethod
    def resolve_entrance(style: EntranceStyle | str, seed: int) -> EntranceStyle:
        """Resolve ``EntranceStyle.RANDOM`` deterministically into one of the 7 concrete styles."""
        resolved = _coerce_entrance(style)
        if resolved != EntranceStyle.RANDOM:
            return resolved
        idx = (_mix_seed(seed, 0x2E1A51) & 0x7FFFFFFF) % len(ENTRANCE_POOL)
        return ENTRANCE_POOL[idx]

    @staticmethod
    def resolve_exit(style: ExitStyle | str, seed: int) -> ExitStyle:
        """Resolve ``ExitStyle.RANDOM`` deterministically into one of the 8 animated exit styles."""
        resolved = _coerce_exit(style)
        if resolved != ExitStyle.RANDOM:
            return resolved
        idx = (_mix_seed(seed, 0x5E7B3D) & 0x7FFFFFFF) % len(EXIT_POOL)
        return EXIT_POOL[idx]

    @staticmethod
    def shuffle_ranks(count: int, seed: int) -> list[float]:
        """Generate deterministic normalized ``[0.0, 1.0]`` per-glyph departure ranks."""
        n = int(count)
        if n <= 0:
            return []
        if n == 1:
            return [0.0]
        indices = list(range(n))
        rng = random.Random(_mix_seed(seed, 0x6A09E667))
        for i in range(n - 1, 0, -1):
            j = rng.randrange(i + 1)
            indices[i], indices[j] = indices[j], indices[i]
        ranks = [0.0] * n
        denom = float(n - 1)
        for pos, orig_idx in enumerate(indices):
            ranks[orig_idx] = pos / denom
        return ranks

    @staticmethod
    def attack_duration_ms(style: EntranceStyle | str) -> int:
        """Per-glyph entrance attack duration in milliseconds."""
        s = _coerce_entrance(style)
        if s == EntranceStyle.TYPEWRITER:
            return 75
        if s in (EntranceStyle.SOFT, EntranceStyle.RISE, EntranceStyle.SLIDE):
            return 240
        if s == EntranceStyle.BOUNCE:
            return 280
        # SMART, TOKEN, RANDOM
        return 220

    @staticmethod
    def glyph_delay_ms(
        style: EntranceStyle | str,
        glyph_index: int,
        stagger_ms: int,
        *,
        allow_fast_compress: bool = False,
    ) -> int:
        """Compute deterministic stagger onset delay (ms) for glyph ``glyph_index``."""
        s = _coerce_entrance(style)
        idx = max(0, int(glyph_index))
        stagger = int(stagger_ms)
        if s == EntranceStyle.TOKEN:
            return 0
        if s == EntranceStyle.TYPEWRITER:
            min_step = 0 if allow_fast_compress else 28
            return idx * _clamp_int(stagger, min_step, 120)
        return idx * _clamp_int(stagger, 0, 120)

    @staticmethod
    def sample_entrance(
        style: EntranceStyle | str,
        elapsed_ms: float | int,
        attack_ms: float | int,
        density: float = 1.0,
        is_sub: bool = False,
        is_leading_typing: bool = False,
    ) -> GlyphEntrancePose:
        """Sample per-glyph entrance pose for any of the 8 entrance styles."""
        s = _coerce_entrance(style)
        denom = max(1.0, float(attack_ms))
        p = _clamp(float(elapsed_ms) / denom, 0.0, 1.0)
        d = max(0.25, float(density))

        if is_sub:
            e = (
                LyricMotionEngine.smoothstep(p)
                if s in (EntranceStyle.SMART, EntranceStyle.RANDOM)
                else LyricMotionEngine.quad_out(p)
            )
            return GlyphEntrancePose(alpha=e, dx=0.0, dy=0.0, scale=1.0, show_caret=False)

        if s in (EntranceStyle.SMART, EntranceStyle.RANDOM):
            e = LyricMotionEngine.smoothstep(p)
            return GlyphEntrancePose(
                alpha=0.24 + 0.76 * e,
                dx=0.0,
                dy=(1.0 - e) * 6.0 * d,
                scale=0.86 + 0.14 * e,
                show_caret=False,
            )

        if s == EntranceStyle.SOFT:
            e = LyricMotionEngine.quad_out(p)
            return GlyphEntrancePose(
                alpha=0.18 + 0.82 * e,
                dx=0.0,
                dy=0.0,
                scale=1.0,
                show_caret=False,
            )

        if s == EntranceStyle.TYPEWRITER:
            e = LyricMotionEngine.quad_out(p)
            return GlyphEntrancePose(
                alpha=0.35 + 0.65 * e,
                dx=0.0,
                dy=0.0,
                scale=0.96 + 0.04 * e,
                show_caret=bool(is_leading_typing and p < 0.95),
            )

        if s == EntranceStyle.RISE:
            e = LyricMotionEngine.quad_out(p)
            return GlyphEntrancePose(
                alpha=0.20 + 0.80 * e,
                dx=0.0,
                dy=13.0 * d * (1.0 - e),
                scale=1.0,
                show_caret=False,
            )

        if s == EntranceStyle.SLIDE:
            e = LyricMotionEngine.quad_out(p)
            return GlyphEntrancePose(
                alpha=0.20 + 0.80 * e,
                dx=-15.0 * d * (1.0 - e),
                dy=0.0,
                scale=1.0,
                show_caret=False,
            )

        if s == EntranceStyle.BOUNCE:
            e = LyricMotionEngine.quad_out(p)
            inv = 1.0 - p
            wave = math.sin(math.pi * p) * inv
            return GlyphEntrancePose(
                alpha=0.20 + 0.80 * e,
                dx=0.0,
                dy=(11.0 * inv * inv - 5.0 * wave) * d,
                scale=0.92 + 0.08 * e + 0.05 * wave,
                show_caret=False,
            )

        # EntranceStyle.TOKEN
        e = LyricMotionEngine.quad_out(p)
        return GlyphEntrancePose(
            alpha=e,
            dx=0.0,
            dy=(1.0 - e) * 4.0 * d,
            scale=0.96 + 0.04 * e,
            show_caret=False,
        )

    @staticmethod
    def is_per_glyph_exit(style: ExitStyle | str) -> bool:
        s = _coerce_exit(style)
        return s in (ExitStyle.PER_CHAR, ExitStyle.WIPE_LTR, ExitStyle.WIPE_RTL)

    @staticmethod
    def exit_duration_ms(style: ExitStyle | str, base_fade_ms: int = 520) -> int:
        """Compute effective exit duration in milliseconds for the given exit style."""
        s = _coerce_exit(style)
        base = max(0, int(base_fade_ms))
        if s == ExitStyle.INSTANT or base <= 0:
            return 0
        if s == ExitStyle.SHRINK:
            return max(1, _round_half_up(base * 0.76))
        if s == ExitStyle.HOP_DROP:
            return max(1, _round_half_up(base * 1.45))
        if s == ExitStyle.BLUR_DECAY:
            return max(1, _round_half_up(base * 1.35))
        return base

    @staticmethod
    def max_visible_exit_ms(style: ExitStyle | str, base_fade_ms: int = 520) -> int:
        """Upper-bound exit duration across resolved styles (used for lifecycle retention)."""
        s = _coerce_exit(style)
        if s == ExitStyle.INSTANT:
            return 0
        if s == ExitStyle.RANDOM:
            return max(LyricMotionEngine.exit_duration_ms(st, base_fade_ms) for st in EXIT_POOL)
        return LyricMotionEngine.exit_duration_ms(s, base_fade_ms)

    @staticmethod
    def sample_block_exit(
        style: ExitStyle | str,
        progress: float,
        exit_flavor: float = 0.5,
        seed: int = 0,
        density: float = 1.0,
    ) -> BlockExitPose:
        """Sample whole-block exit pose with ``exit_flavor`` (``0.0..1.0``) modulation."""
        s = _coerce_exit(style)
        p = _clamp(float(progress), 0.0, 1.0)
        raw = _normalize_flavor(exit_flavor)
        f = (raw ** 0.72) if raw > 0.0 else 0.0
        d = max(0.25, float(density))
        e = LyricMotionEngine.smoothstep(p)

        if s == ExitStyle.INSTANT:
            return BlockExitPose(alpha=0.0)

        if s == ExitStyle.FADE:
            return BlockExitPose(
                alpha=1.0 - e,
                dy=-42.0 * d * raw * LyricMotionEngine.quad_out(p),
            )

        if s == ExitStyle.SHRINK:
            base_scale = 1.0 - 0.16 * e
            if raw > 0.0 and p < 0.34:
                pulse = math.sin(math.pi * (p / 0.34))
                scale = base_scale * (1.0 + 0.055 * raw * pulse) * (1.0 + 0.070 * f * pulse)
            else:
                scale = base_scale
            return BlockExitPose(
                alpha=1.0 - e,
                dy=5.0 * d * e,
                scale=scale,
            )

        if s == ExitStyle.HOP_DROP:
            fade_p = _clamp((p - 0.16) / 0.84, 0.0, 1.0)
            alpha = 1.0 - LyricMotionEngine.smoothstep(fade_p)
            up = (18.0 + 14.0 * raw + 18.0 * f) * d
            drop = (36.0 + 24.0 * raw + 34.0 * f) * d
            if p <= 0.30:
                dy = -up * math.sin((p / 0.30) * (math.pi * 0.5))
            else:
                q = (p - 0.30) / 0.70
                dy = -up * (1.0 - q) + drop * q * q
            sign = 1.0 if (int(seed) & 1) == 0 else -1.0
            rot_amp = 3.5 * f + (3.0 * ((raw - 0.55) / 0.45) if raw > 0.55 else 0.0)
            rot_deg = sign * rot_amp * math.sin(math.pi * p)
            return BlockExitPose(
                alpha=alpha,
                dy=dy,
                rot_deg=rot_deg,
            )

        if s == ExitStyle.SOFT_DRIFT:
            return BlockExitPose(
                alpha=1.0 - e,
                dy=(7.0 * e + 28.0 * raw * (p ** 2.25) + 38.0 * f * (p ** 1.80)) * d,
                scale=1.0 - 0.018 * e,
            )

        if s == ExitStyle.BLUR_DECAY:
            return BlockExitPose(
                alpha=1.0 - e,
                scale=(1.0 + 0.035 * raw * e) * (1.0 + 0.060 * f * e),
                scatter_radius_px=(3.5 + 7.5 * f) * d * (p ** 1.15),
            )

        return BlockExitPose(alpha=1.0 - e)

    @staticmethod
    def sample_glyph_exit(
        style: ExitStyle | str,
        progress: float,
        exit_flavor: float = 0.5,
        order: float = 0.0,
        geom_x: float = 0.5,
        glyph_seed: int = 0,
        density: float = 1.0,
    ) -> GlyphExitPose:
        """Sample per-glyph exit pose (``PER_CHAR``, ``WIPE_LTR``, ``WIPE_RTL``) with ``exit_flavor``."""
        s = _coerce_exit(style)
        p = _clamp(float(progress), 0.0, 1.0)
        raw = _normalize_flavor(exit_flavor)
        f = (raw ** 0.72) if raw > 0.0 else 0.0
        d = max(0.25, float(density))

        if s == ExitStyle.INSTANT:
            return GlyphExitPose(alpha=0.0)

        if s == ExitStyle.PER_CHAR:
            ord_v = _clamp(float(order), 0.0, 1.0)
            if raw <= 0.0:
                start = ord_v * 0.58
                lp = _clamp((p - start) / 0.42, 0.0, 1.0)
                ease = LyricMotionEngine.smoothstep(lp)
                scale = 1.0 - 0.07 * ease
                return GlyphExitPose(
                    alpha=1.0 - ease,
                    dx=0.0,
                    dy=3.0 * d * ease,
                    scale=scale,
                    rot_deg=0.0,
                    ghost_alpha=0.0,
                    ghost_scale_x=scale,
                    ghost_scale_y=scale,
                )

            jitter = (_unit_hash(glyph_seed, 17) - 0.5) * 0.32 * f
            window = max(0.27, 0.42 - 0.12 * f)
            order_span = 0.58 - 0.08 * f
            start = _clamp(ord_v * order_span + jitter, 0.0, 1.0 - window)
            lp = _clamp((p - start) / window, 0.0, 1.0)
            ease = LyricMotionEngine.smoothstep(lp)
            theta = _unit_hash(glyph_seed, 29) * (2.0 * math.pi)
            drift = (10.0 + 28.0 * f) * f * (ease ** 1.12) * d
            dx = math.cos(theta) * drift
            dy = (3.0 + 2.0 * f) * d * ease + math.sin(theta) * drift * 0.86
            scale = 1.0 - (0.07 + 0.10 * f) * ease
            rot_deg = (_unit_hash(glyph_seed, 43) - 0.5) * 2.0 * 7.5 * f * ease
            ghost_alpha = 0.0 if (lp <= 0.0 or lp >= 1.0) else max(0.0, 0.10 * f * math.sin(math.pi * lp))
            ghost_dx = -math.cos(theta) * (4.5 + 8.5 * f) * d
            ghost_dy = -math.sin(theta) * (3.5 + 6.0 * f) * d
            return GlyphExitPose(
                alpha=1.0 - ease,
                dx=dx,
                dy=dy,
                scale=scale,
                rot_deg=rot_deg,
                ghost_alpha=ghost_alpha,
                ghost_dx=ghost_dx,
                ghost_dy=ghost_dy,
                ghost_scale_x=scale * 1.012,
                ghost_scale_y=scale * 1.012,
                ghost_rot_deg=rot_deg * 0.45,
            )

        if s in (ExitStyle.WIPE_LTR, ExitStyle.WIPE_RTL):
            g = _clamp(float(geom_x), 0.0, 1.0)
            wipe_order = g if s == ExitStyle.WIPE_LTR else 1.0 - g
            direction = 1.0 if s == ExitStyle.WIPE_LTR else -1.0
            if raw <= 0.0:
                start = wipe_order * 0.56
                lp = _clamp((p - start) / 0.44, 0.0, 1.0)
                ease = LyricMotionEngine.smoothstep(lp)
                scale = 1.0 - 0.035 * ease
                return GlyphExitPose(
                    alpha=1.0 - ease,
                    dx=7.0 * d * direction * ease,
                    dy=0.0,
                    scale=scale,
                    rot_deg=0.0,
                    ghost_alpha=0.0,
                    ghost_scale_x=scale,
                    ghost_scale_y=scale,
                )

            start_span = 0.60 - 0.04 * f
            fade_span = 0.40 + 0.04 * f
            start = wipe_order * start_span
            lp = _clamp((p - start) / max(0.10, fade_span), 0.0, 1.0)
            ease = LyricMotionEngine.smoothstep(lp)
            dx = direction * (6.0 + 1.0 * f) * d * (ease ** 1.20)
            scale = 1.0 - (0.035 - 0.023 * f) * ease
            envelope = 0.0 if (lp <= 0.0 or lp >= 1.0) else (max(0.0, math.sin(math.pi * lp)) ** 1.8)
            ghost_alpha = 0.085 * f * envelope
            ghost_dx = -direction * (3.0 + 6.0 * f) * d
            return GlyphExitPose(
                alpha=1.0 - ease,
                dx=dx,
                dy=0.0,
                scale=scale,
                rot_deg=0.0,
                ghost_alpha=ghost_alpha,
                ghost_dx=ghost_dx,
                ghost_dy=0.0,
                ghost_scale_x=scale * (1.0 + 0.028 * f),
                ghost_scale_y=scale,
                ghost_rot_deg=0.0,
            )

        return GlyphExitPose(alpha=1.0 - LyricMotionEngine.smoothstep(p))


# Alias for Kotlin parity
effective_exit_duration_ms = LyricMotionEngine.exit_duration_ms

# Module-level function exports for direct import convenience
quad_out = LyricMotionEngine.quad_out
smoothstep = LyricMotionEngine.smoothstep
resolve_entrance = LyricMotionEngine.resolve_entrance
resolve_exit = LyricMotionEngine.resolve_exit
shuffle_ranks = LyricMotionEngine.shuffle_ranks
attack_duration_ms = LyricMotionEngine.attack_duration_ms
glyph_delay_ms = LyricMotionEngine.glyph_delay_ms
sample_entrance = LyricMotionEngine.sample_entrance
is_per_glyph_exit = LyricMotionEngine.is_per_glyph_exit
exit_duration_ms = LyricMotionEngine.exit_duration_ms
max_visible_exit_ms = LyricMotionEngine.max_visible_exit_ms
sample_block_exit = LyricMotionEngine.sample_block_exit
sample_glyph_exit = LyricMotionEngine.sample_glyph_exit

__all__ = [
    "ENTRANCE_POOL",
    "EXIT_POOL",
    "GlyphEntrancePose",
    "BlockExitPose",
    "GlyphExitPose",
    "LyricMotionEngine",
    "quad_out",
    "smoothstep",
    "resolve_entrance",
    "resolve_exit",
    "shuffle_ranks",
    "attack_duration_ms",
    "glyph_delay_ms",
    "sample_entrance",
    "is_per_glyph_exit",
    "exit_duration_ms",
    "effective_exit_duration_ms",
    "max_visible_exit_ms",
    "sample_block_exit",
    "sample_glyph_exit",
]

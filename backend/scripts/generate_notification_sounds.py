"""Generate the 10 original Uy Textile notification melodies.

The script is dependency-light: it synthesizes PCM with the Python standard
library and encodes MP3 with ``lameenc`` (a build-time helper only). The
resulting MP3 files are committed under ``app/static/sounds`` so the backend
can serve them and the admin PWA can play them.

Run:
    python scripts/generate_notification_sounds.py
"""

from __future__ import annotations

import math
import random
import struct
import wave
from pathlib import Path

import lameenc

SAMPLE_RATE = 44_100
OUT_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "sounds"


def _silence(duration: float) -> list[float]:
    return [0.0] * int(SAMPLE_RATE * duration)


def _tone(
    freq: float,
    duration: float,
    amp: float = 1.0,
    harmonics: tuple[tuple[float, float], ...] = ((1.0, 1.0),),
    attack: float = 0.006,
    decay: float = 3.2,
    sustain: float = 0.0,
    vibrato: float = 0.0,
) -> list[float]:
    """Additive tone with an exponential decay envelope."""
    n = int(SAMPLE_RATE * duration)
    out = [0.0] * n
    attack_n = max(1, int(SAMPLE_RATE * attack))
    for i in range(n):
        t = i / SAMPLE_RATE
        env = math.exp(-decay * t)
        if i < attack_n:
            env *= i / attack_n
        if sustain:
            env = max(env, sustain * math.exp(-1.5 * t))
        if vibrato:
            phase_mod = vibrato * math.sin(2 * math.pi * 5.2 * t)
        else:
            phase_mod = 0.0
        sample = 0.0
        for ratio, weight in harmonics:
            sample += weight * math.sin(
                2 * math.pi * freq * ratio * t + phase_mod * ratio
            )
        out[i] = amp * env * sample
    return out


def _noise(duration: float, amp: float = 1.0, decay: float = 18.0) -> list[float]:
    n = int(SAMPLE_RATE * duration)
    rng = random.Random(1337 + n)
    out = [0.0] * n
    for i in range(n):
        t = i / SAMPLE_RATE
        out[i] = amp * math.exp(-decay * t) * (rng.random() * 2.0 - 1.0)
    return out


def _mix_at(base: list[float], track: list[float], start: float) -> list[float]:
    offset = int(SAMPLE_RATE * start)
    need = offset + len(track)
    if len(base) < need:
        base.extend([0.0] * (need - len(base)))
    for i, value in enumerate(track):
        base[offset + i] += value
    return base


def _mix(*tracks: list[float]) -> list[float]:
    length = max(len(track) for track in tracks)
    out = [0.0] * length
    for track in tracks:
        for i, value in enumerate(track):
            out[i] += value
    return out


def _normalize(samples: list[float], peak: float = 0.92) -> list[float]:
    high = max((abs(value) for value in samples), default=0.0)
    if high <= 0:
        return samples
    scale = peak / high
    return [value * scale for value in samples]


def _fade(samples: list[float], fade_in: float = 0.008, fade_out: float = 0.05) -> list[float]:
    n = len(samples)
    a = min(n, int(SAMPLE_RATE * fade_in))
    b = min(n, int(SAMPLE_RATE * fade_out))
    for i in range(a):
        samples[i] *= i / max(1, a)
    for i in range(b):
        samples[n - 1 - i] *= i / max(1, b)
    return samples


def _finish(samples: list[float], duration: float) -> list[float]:
    target = int(SAMPLE_RATE * duration)
    if len(samples) < target:
        samples.extend([0.0] * (target - len(samples)))
    samples = samples[:target]
    return _fade(_normalize(samples))


def _bell(freq: float, duration: float, amp: float = 1.0) -> list[float]:
    return _tone(
        freq,
        duration,
        amp=amp,
        harmonics=(
            (1.0, 1.0),
            (2.01, 0.55),
            (2.99, 0.32),
            (4.18, 0.18),
            (5.43, 0.12),
            (6.79, 0.07),
        ),
        attack=0.003,
        decay=2.2,
    )


def _pluck(freq: float, duration: float, amp: float = 1.0) -> list[float]:
    return _tone(
        freq,
        duration,
        amp=amp,
        harmonics=(
            (1.0, 1.0),
            (2.0, 0.35),
            (3.0, 0.16),
            (4.0, 0.08),
        ),
        attack=0.004,
        decay=4.5,
    )


def _marimba(freq: float, duration: float, amp: float = 1.0) -> list[float]:
    return _tone(
        freq,
        duration,
        amp=amp,
        harmonics=(
            (1.0, 1.0),
            (3.93, 0.28),
            (9.2, 0.08),
        ),
        attack=0.003,
        decay=5.5,
    )


def _pad(freq: float, duration: float, amp: float = 1.0) -> list[float]:
    return _tone(
        freq,
        duration,
        amp=amp,
        harmonics=((1.0, 1.0), (2.0, 0.22), (3.0, 0.08)),
        attack=0.12,
        decay=0.35,
        sustain=0.5,
        vibrato=0.0015,
    )


def classic_bell() -> list[float]:
    out: list[float] = []
    out = _mix_at(out, _bell(659.25, 3.6, 0.9), 0.0)
    out = _mix_at(out, _bell(493.88, 3.0, 0.55), 0.55)
    out = _mix_at(out, _bell(783.99, 2.6, 0.45), 1.15)
    out = _mix_at(out, _bell(659.25, 2.2, 0.35), 1.7)
    return _finish(out, 4.4)


def cash_register() -> list[float]:
    out: list[float] = []
    out = _mix_at(out, _noise(0.12, 0.7, 30.0), 0.0)
    out = _mix_at(out, _bell(783.99, 2.4, 0.85), 0.10)
    out = _mix_at(out, _bell(1046.50, 2.0, 0.55), 0.16)
    out = _mix_at(out, _noise(0.5, 0.18, 7.0), 0.35)
    out = _mix_at(out, _bell(1318.51, 1.8, 0.5), 1.15)
    out = _mix_at(out, _noise(0.08, 0.45, 40.0), 1.12)
    return _finish(out, 3.2)


def digital_alert() -> list[float]:
    out: list[float] = []
    pattern = [(880.0, 0.0), (1174.66, 0.22), (1567.98, 0.44)]
    for repeat in range(2):
        base = repeat * 1.05
        for freq, offset in pattern:
            beep = _tone(
                freq,
                0.20,
                amp=0.65,
                harmonics=((1.0, 1.0), (3.0, 0.22), (5.0, 0.08)),
                attack=0.004,
                decay=8.0,
            )
            out = _mix_at(out, beep, base + offset)
    return _finish(out, 3.0)


def soft_piano() -> list[float]:
    out: list[float] = []
    melody = [
        (261.63, 0.0, 1.9),
        (329.63, 0.42, 1.7),
        (392.00, 0.84, 1.5),
        (493.88, 1.26, 1.6),
        (523.25, 1.9, 2.6),
        (392.00, 2.6, 1.4),
        (329.63, 3.1, 1.2),
        (261.63, 3.6, 2.4),
    ]
    for freq, offset, duration in melody:
        out = _mix_at(out, _pluck(freq, duration, 0.55), offset)
    out = _mix_at(out, _pad(130.81, 5.8, 0.16), 0.0)
    out = _mix_at(out, _pad(196.00, 5.8, 0.10), 0.0)
    return _finish(out, 6.0)


def corporate_notification() -> list[float]:
    out: list[float] = []
    notes = [(392.00, 0.0), (523.25, 0.35), (659.25, 0.70)]
    for freq, offset in notes:
        out = _mix_at(out, _marimba(freq, 2.4, 0.7), offset)
    out = _mix_at(out, _pad(196.00, 3.6, 0.18), 0.0)
    out = _mix_at(out, _marimba(783.99, 2.2, 0.55), 1.35)
    out = _mix_at(out, _marimba(1046.50, 2.0, 0.40), 1.7)
    return _finish(out, 4.0)


def modern_pop() -> list[float]:
    out: list[float] = []
    arp = [440.00, 523.25, 659.25, 880.00, 659.25, 523.25]
    for index in range(10):
        freq = arp[index % len(arp)]
        offset = index * 0.22
        out = _mix_at(
            out,
            _tone(
                freq,
                0.45,
                amp=0.5,
                harmonics=((1.0, 1.0), (2.0, 0.3), (4.0, 0.12)),
                attack=0.004,
                decay=7.5,
            ),
            offset,
        )
    for index in range(5):
        out = _mix_at(
            out,
            _tone(
                110.0,
                0.36,
                amp=0.45,
                harmonics=((1.0, 1.0), (2.0, 0.2)),
                attack=0.005,
                decay=8.0,
            ),
            index * 0.44,
        )
    out = _mix_at(out, _bell(1760.00, 1.6, 0.18), 1.6)
    return _finish(out, 5.0)


def uzbek_melody() -> list[float]:
    # Hijaz-flavoured phrase (D, Eb, F#, G, A, Bb, C#) on a plucked instrument.
    out: list[float] = []
    phrase = [
        (293.66, 0.00, 0.55),
        (311.13, 0.28, 0.50),
        (369.99, 0.56, 0.55),
        (392.00, 0.84, 0.50),
        (440.00, 1.12, 0.60),
        (466.16, 1.48, 0.55),
        (554.37, 1.84, 0.65),
        (440.00, 2.28, 0.50),
        (466.16, 2.56, 0.45),
        (392.00, 2.84, 0.50),
        (369.99, 3.12, 0.45),
        (311.13, 3.40, 0.40),
        (293.66, 3.68, 0.75),
    ]
    for freq, offset, amp in phrase:
        out = _mix_at(out, _pluck(freq, 2.2, amp), offset)
    out = _mix_at(out, _pluck(146.83, 3.2, 0.35), 0.0)
    out = _mix_at(out, _pluck(220.00, 3.0, 0.30), 1.12)
    # Ornamental repeat, softer.
    for freq, offset, amp in phrase:
        out = _mix_at(out, _pluck(freq, 1.8, amp * 0.45), offset + 4.1)
    out = _mix_at(out, _bell(587.33, 2.0, 0.22), 5.6)
    return _finish(out, 7.0)


def notification_pro() -> list[float]:
    out: list[float] = []
    for index, freq in enumerate((659.25, 880.00, 1318.51)):
        out = _mix_at(
            out,
            _tone(
                freq,
                0.24,
                amp=0.7,
                harmonics=((1.0, 1.0), (2.0, 0.2), (3.0, 0.1)),
                attack=0.003,
                decay=10.0,
            ),
            index * 0.26,
        )
        out = _mix_at(out, _noise(0.03, 0.18, 60.0), index * 0.26)
    out = _mix_at(out, _bell(1760.00, 1.4, 0.22), 0.78)
    return _finish(out, 3.0)


def marimba() -> list[float]:
    out: list[float] = []
    pattern = [
        (523.25, 0.00),
        (659.25, 0.24),
        (783.99, 0.48),
        (1046.50, 0.72),
        (783.99, 1.02),
        (659.25, 1.26),
        (523.25, 1.50),
        (659.25, 1.86),
        (783.99, 2.10),
        (1046.50, 2.34),
        (1318.51, 2.70),
        (1046.50, 3.10),
        (783.99, 3.40),
        (659.25, 3.70),
    ]
    for freq, offset in pattern:
        out = _mix_at(out, _marimba(freq, 1.8, 0.62), offset)
    out = _mix_at(out, _marimba(261.63, 2.4, 0.35), 0.0)
    out = _mix_at(out, _marimba(392.00, 2.0, 0.30), 1.86)
    return _finish(out, 5.0)


def grand_chime() -> list[float]:
    out: list[float] = []
    notes = [523.25, 659.25, 783.99, 987.77, 1046.50]
    for index, freq in enumerate(notes):
        out = _mix_at(out, _bell(freq, 4.8, 0.55), index * 0.16)
    out = _mix_at(out, _bell(1318.51, 3.6, 0.32), 0.9)
    out = _mix_at(out, _bell(1567.98, 3.0, 0.22), 1.3)
    out = _mix_at(out, _pad(261.63, 5.6, 0.14), 0.0)
    out = _mix_at(out, _pad(392.00, 5.6, 0.10), 0.0)
    return _finish(out, 6.0)


MELODIES = [
    ("01-classic-bell.mp3", classic_bell),
    ("02-cash-register.mp3", cash_register),
    ("03-digital-alert.mp3", digital_alert),
    ("04-soft-piano.mp3", soft_piano),
    ("05-corporate-notification.mp3", corporate_notification),
    ("06-modern-pop.mp3", modern_pop),
    ("07-uzbek-melody.mp3", uzbek_melody),
    ("08-notification-pro.mp3", notification_pro),
    ("09-marimba.mp3", marimba),
    ("10-grand-chime.mp3", grand_chime),
]


def encode_mp3(samples: list[float], path: Path) -> None:
    pcm = b"".join(
        struct.pack("<h", max(-32768, min(32767, int(value * 32767))))
        for value in samples
    )
    encoder = lameenc.Encoder()
    encoder.set_bit_rate(128)
    encoder.set_in_sample_rate(SAMPLE_RATE)
    encoder.set_channels(1)
    encoder.set_quality(2)
    data = encoder.encode(pcm)
    data += encoder.flush()
    path.write_bytes(data)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for filename, builder in MELODIES:
        samples = builder()
        path = OUT_DIR / filename
        encode_mp3(samples, path)
        print(f"{filename}: {len(samples) / SAMPLE_RATE:.2f}s, {path.stat().st_size} bytes")


if __name__ == "__main__":
    main()

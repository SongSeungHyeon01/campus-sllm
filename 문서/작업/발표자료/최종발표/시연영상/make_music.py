"""시연 영상 배경음악을 직접 합성한다 (외부 음원 없음 → 저작권 문제 없음).

C - G - Am - F 진행, 110 BPM. 부드러운 패드 + 8분음 아르페지오 + 베이스 + 가벼운 킥·하이햇.
처음 1.5초 서서히 커지고 마지막 3초 서서히 작아진다.
사용: python make_music.py <출력.wav> [길이 초=51.6]
"""
import sys
import wave

import numpy as np

SR = 44100
OUT = sys.argv[1]
DUR = float(sys.argv[2]) if len(sys.argv) > 2 else 51.6
BPM = 110
BEAT = 60 / BPM
BAR = 4 * BEAT
N = int(SR * DUR)
rng = np.random.default_rng(7)


def hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


# 코드 (MIDI 번호): C, G, Am, F — 두 마디씩
CHORDS = [(60, 64, 67), (59, 62, 67), (57, 60, 64), (57, 60, 65)]
ROOTS = [48, 43, 45, 41]

L = np.zeros(N)
R = np.zeros(N)


def add(sig, start, pan=0.0, gain=1.0):
    i = int(start * SR)
    if i >= N:
        return
    sig = sig[: N - i] * gain
    L[i:i + len(sig)] += sig * (1 - pan) / 2 * 2 ** 0.5
    R[i:i + len(sig)] += sig * (1 + pan) / 2 * 2 ** 0.5


def env(n, a, d_rate):
    t = np.arange(n) / SR
    e = np.exp(-t * d_rate)
    att = int(a * SR)
    if att:
        e[:att] *= np.linspace(0, 1, att)
    return e


def pluck(m, dur=0.5):
    n = int(dur * SR)
    t = np.arange(n) / SR
    f = hz(m)
    s = np.sin(2 * np.pi * f * t) + 0.35 * np.sin(4 * np.pi * f * t) + 0.12 * np.sin(6 * np.pi * f * t)
    return s * env(n, 0.004, 6.5)


def pad(notes, dur):
    n = int(dur * SR)
    t = np.arange(n) / SR
    s = np.zeros(n)
    for m in notes:
        for det in (-0.12, 0.0, 0.12):
            f = hz(m + det)
            s += np.sin(2 * np.pi * f * t) + 0.2 * np.sin(4 * np.pi * f * t)
    e = np.minimum(1, t / 0.6) * np.minimum(1, (dur - t) / 0.5)
    return s / (len(notes) * 3) * np.clip(e, 0, 1)


def bass(m, dur):
    n = int(dur * SR)
    t = np.arange(n) / SR
    f = hz(m)
    s = np.sin(2 * np.pi * f * t) + 0.3 * np.sin(4 * np.pi * f * t)
    return s * env(n, 0.01, 2.2)


def kick():
    n = int(0.35 * SR)
    t = np.arange(n) / SR
    f = 120 * np.exp(-t * 18) + 45
    return np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 9)


def hat():
    n = int(0.06 * SR)
    s = rng.standard_normal(n)
    s = np.diff(np.concatenate([[0], s]))          # 고음만 남기기 (간단한 하이패스)
    return s * np.exp(-np.arange(n) / SR * 70)


bar = 0
t0 = 0.0
while t0 < DUR:
    ci = (bar // 2) % 4
    chord, root = CHORDS[ci], ROOTS[ci]
    if bar % 2 == 0:
        add(pad(chord, 2 * BAR + 0.4), t0, 0.0, 0.22)
    add(bass(root, BAR), t0, 0.0, 0.18)
    add(bass(root, BAR / 2), t0 + 2 * BEAT, 0.0, 0.12)
    arp = [chord[0] + 12, chord[1] + 12, chord[2] + 12, chord[1] + 12 + 12 * (bar % 2), chord[2] + 12, chord[1] + 12, chord[0] + 24, chord[2] + 12]
    for k, m in enumerate(arp):
        add(pluck(m), t0 + k * BEAT / 2, -0.35 if k % 2 else 0.35, 0.24)
    if bar >= 1:                                   # 첫 마디는 비트 없이
        for b in range(4):
            if b % 2 == 0:
                add(kick(), t0 + b * BEAT, 0.0, 0.26)
            add(hat(), t0 + b * BEAT + BEAT / 2, 0.2, 0.1)
    bar += 1
    t0 += BAR

mix = np.stack([L, R], axis=1)
t = np.arange(N) / SR
fade = np.minimum(1, t / 1.5) * np.clip((DUR - t) / 3.0, 0, 1)
mix *= fade[:, None]
mix = np.tanh(mix * 1.2) / np.tanh(1.2)            # 부드럽게 눌러 튀는 소리 방지
mix *= 0.5 / np.max(np.abs(mix))                   # 최대 약 -6dB (말소리를 덮지 않게)
pcm = (mix * 32767).astype(np.int16)
with wave.open(OUT, "wb") as w:
    w.setnchannels(2)
    w.setsampwidth(2)
    w.setframerate(SR)
    w.writeframes(pcm.tobytes())
print("saved", OUT, f"{DUR:.1f}s")

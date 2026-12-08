"""시연 영상 만들기 (하나투어 해커톤 시연영상 구성 참고).

장면마다: 파란 배경 + 왼쪽 큰 자막 두 줄 + 작은 설명 한 줄 + 오른쪽 휴대폰(또는 노트북) 틀 안의 실제 화면.
앞뒤로 표지 장면. 장면 사이는 0.6초 겹쳐 넘김, 자막과 기기는 장면 시작 0.8초 동안 서서히 들어옴.
사용: python make_video.py <캡처 폴더> <마스코트.png> <출력.mp4>
배경 사진: 마스코트 그림과 같은 폴더의 photo_campus.jpg · photo_students.jpg · photo_study.jpg (유원대학교·AI소프트웨어학과 홈페이지 공개 사진)
"""
import sys
from pathlib import Path

import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

SHOTS, MASCOT, OUT = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
W, H, FPS = 1920, 1080, 30
FONT = r"C:\Windows\Fonts\NotoSansKR-VF.ttf"
ACC = (47, 91, 211)


def font(size, weight="Bold"):
    f = ImageFont.truetype(FONT, size)
    try:
        f.set_variation_by_name(weight)
    except Exception:
        pass
    return f


def background(seed=0):
    """파란 그라데이션 + 큰 흐린 원 몇 개 (사진 대신)."""
    y = np.linspace(0, 1, H)[:, None]
    x = np.linspace(0, 1, W)[None, :]
    top, bot = np.array([30, 63, 158]), np.array([60, 110, 230])
    t = np.clip(0.65 * y + 0.35 * x, 0, 1)[..., None]
    img = (top * (1 - t) + bot * t).astype(np.uint8)
    im = Image.fromarray(img, "RGB")
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(glow)
    rng = np.random.default_rng(seed)
    for _ in range(6):
        r = int(rng.integers(160, 420))
        cx, cy = int(rng.integers(0, W)), int(rng.integers(0, H))
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(255, 255, 255, int(rng.integers(14, 30))))
    glow = glow.filter(ImageFilter.GaussianBlur(90))
    im.paste(glow, (0, 0), glow)
    return im


FIG = Path(MASCOT).parent
PHOTOS = {"campus": FIG / "photo_campus.jpg", "students": FIG / "photo_students.jpg", "study": FIG / "photo_study.jpg"}


def photo_bg(name, blur=16, alpha=0.62):
    """학교 홈페이지 사진을 화면에 꽉 채우고 흐리게 한 뒤 파란 막을 덮는다 (하나투어 영상의 흐린 사진 배경처럼)."""
    im = Image.open(PHOTOS[name]).convert("RGB")
    r = max(W / im.width, H / im.height)
    im = im.resize((int(im.width * r) + 1, int(im.height * r) + 1), Image.LANCZOS)
    x, y = (im.width - W) // 2, (im.height - H) // 2
    im = im.crop((x, y, x + W, y + H))
    if blur:
        im = im.filter(ImageFilter.GaussianBlur(blur))
    y_ = np.linspace(0, 1, H)[:, None]
    x_ = np.linspace(0, 1, W)[None, :]
    t = np.clip(0.6 * y_ + 0.4 * (1 - x_), 0, 1)[..., None]
    tint = (np.array([22, 48, 130]) * t + np.array([40, 80, 190]) * (1 - t))
    out = np.asarray(im).astype(np.float32) * (1 - alpha) + tint * alpha
    return Image.fromarray(out.astype(np.uint8), "RGB")


def rounded(im, r):
    m = Image.new("L", im.size, 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, im.size[0] - 1, im.size[1] - 1], r, fill=255)
    out = im.convert("RGBA")
    out.putalpha(m)
    return out


def shadow(size, r, blur=40, alpha=110, pad=60):
    s = Image.new("RGBA", (size[0] + 2 * pad, size[1] + 2 * pad), (0, 0, 0, 0))
    ImageDraw.Draw(s).rounded_rectangle([pad, pad + 20, pad + size[0], pad + size[1] + 20], r, fill=(10, 20, 60, alpha))
    return s.filter(ImageFilter.GaussianBlur(blur)), pad


def phone(shot, h=900):
    """휴대폰 틀 (검은 테두리, 둥근 모서리) 안에 화면."""
    sc = Image.open(shot).convert("RGB")
    sw = int(h * sc.width / sc.height)
    sc = sc.resize((sw, h), Image.LANCZOS).filter(ImageFilter.UnsharpMask(1.2, 70, 2))   # 줄인 화면 글씨를 또렷하게
    b = 16
    body = Image.new("RGBA", (sw + 2 * b, h + 2 * b), (0, 0, 0, 0))
    ImageDraw.Draw(body).rounded_rectangle([0, 0, body.width - 1, body.height - 1], 62, fill=(18, 20, 26, 255))
    body.paste(rounded(sc, 48), (b, b), rounded(sc, 48))
    return body


def laptop(shot, w=1000):
    sc = Image.open(shot).convert("RGB")
    h = int(w * sc.height / sc.width)
    sc = sc.resize((w, h), Image.LANCZOS).filter(ImageFilter.UnsharpMask(1.2, 70, 2))
    b = 14
    lid = Image.new("RGBA", (w + 2 * b, h + 2 * b + 46), (0, 0, 0, 0))
    d = ImageDraw.Draw(lid)
    d.rounded_rectangle([0, 0, w + 2 * b - 1, h + 2 * b - 1], 22, fill=(18, 20, 26, 255))
    lid.paste(sc, (b, b))
    d.rounded_rectangle([-40 + 40, h + 2 * b, w + 2 * b - 1, h + 2 * b + 26], 10, fill=(190, 196, 208, 255))
    return lid


def caption_layer(lines, sub, x, y, big=78):
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    fb, fs = font(big), font(30, "Regular")
    yy = y
    for ln in lines:
        d.text((x, yy), ln, font=fb, fill=(255, 255, 255, 255))
        yy += int(big * 1.32)
    d.text((x, yy + 22), sub, font=fs, fill=(220, 228, 250, 255))
    d.rectangle([x, y - 34, x + 70, y - 28], fill=(255, 255, 255, 255))
    return layer


def ease(t):
    t = min(max(t, 0.0), 1.0)
    return 1 - (1 - t) ** 3


class Scene:
    def __init__(self, dur, draw):
        self.dur, self.draw = dur, draw


def device_scene(shot, lines, sub, dur=6.0, kind="phone", seed=0, step=None, photo=None):
    bg = photo_bg(photo) if photo else background(seed)
    dev = phone(shot) if kind == "phone" else laptop(shot)
    sh, pad = shadow(dev.size, 60 if kind == "phone" else 22)
    cap = caption_layer(lines, sub, 150, 400 if kind == "phone" else 380, big=78 if kind == "phone" else 64)
    if step:
        ImageDraw.Draw(cap).text((150, 300 if kind == "phone" else 280), step, font=font(26, "Bold"), fill=(200, 214, 250, 255))
    dx = W - 420 - dev.width if kind == "phone" else W - 90 - dev.width   # 12/08: 가운데가 비어 보여 휴대폰을 왼쪽으로
    dy = (H - dev.height) // 2
    static = None

    def draw(t):
        nonlocal static
        k = ease(t / 0.8)
        if k >= 1 and static is not None:
            return static
        im = bg.copy().convert("RGBA")
        off = int((1 - k) * 60)
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        layer.paste(sh, (dx - pad, dy - pad + off), sh)
        layer.paste(dev, (dx, dy + off), dev)
        im = Image.alpha_composite(im, Image.blend(Image.new("RGBA", (W, H), (0, 0, 0, 0)), layer, k))
        c = cap.transform(cap.size, Image.AFFINE, (1, 0, int((1 - k) * 40), 0, 1, 0))
        im = Image.alpha_composite(im, Image.blend(Image.new("RGBA", (W, H), (0, 0, 0, 0)), c, k))
        frame = np.asarray(im.convert("RGB"))
        if k >= 1:
            static = frame
        return frame
    return Scene(dur, draw)


def title_scene(big, sub, small, dur=4.5, seed=9, photo=None, mascot=True, blur=16, alpha=0.62):
    bg = photo_bg(photo, blur, alpha) if photo else background(seed)
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    if mascot:
        m = Image.open(MASCOT).convert("RGBA")
        mh = 420
        m = m.resize((int(mh * m.width / m.height), mh), Image.LANCZOS)
        layer.paste(m, ((W - m.width) // 2, 150), m)
    for text, f, y, col in [(big, font(96), 610, (255, 255, 255, 255)), (sub, font(38, "Medium"), 750, (235, 240, 255, 255)),
                            (small, font(26, "Regular"), 830, (200, 214, 250, 255))]:
        w = d.textlength(text, font=f)
        d.text(((W - w) // 2, y), text, font=f, fill=col)
    static = None

    def draw(t):
        nonlocal static
        k = ease(t / 1.0)
        if k >= 1 and static is not None:
            return static
        im = Image.alpha_composite(bg.convert("RGBA"), Image.blend(Image.new("RGBA", (W, H), (0, 0, 0, 0)), layer, k))
        fr = np.asarray(im.convert("RGB"))
        if k >= 1:
            static = fr
        return fr
    return Scene(dur, draw)


S = lambda n: SHOTS / n
SCENES = [
    # 여는 장면: 학교 홈페이지의 학생 사진 (흐리지 않게, 어둡게만)
    title_scene("물어봐 캠퍼스", "학교 정보는 있는데, 못 찾는다", "유원대학교 캡스톤디자인 2  ·  1조  ·  시연", photo="students", mascot=False, blur=4, alpha=0.68),
    device_scene(S("01_campus.png"), ["캠퍼스부터", "골라요"], "아산 · 영동, 버스와 공지가 달라서 먼저 고릅니다", photo="campus"),
    device_scene(S("02_home.png"), ["궁금한 건,", "말로 물어봐요"], "학교 홈페이지 자료로 찾아 답합니다", photo="campus"),
    device_scene(S("03_bus.png"), ["다음 버스는,", "코드가 계산해요"], "지금 시각과 요일로 시간표에서 바로", photo="students"),
    device_scene(S("04_refund.png"), ["답마다", "출처가 붙어요"], "어느 공지인지, 언제 모았는지, 원문까지", photo="students"),
    device_scene(S("05_clarify.png"), ["모자라면,", "먼저 되물어요"], "정류장을 모르면 짐작하지 않고 묻습니다", photo="study"),
    device_scene(S("06_notfound.png"), ["모르는 건,", "모른다고 해요"], "근거가 없으면 답을 지어내지 않습니다", photo="study"),
    device_scene(S("07_admin_answer.png"), ["모르는 질문은", "관리자에게"], "답변 대기에 모이고, 답하면 FAQ로", kind="laptop", photo="campus"),
    device_scene(S("09_faq_answer.png"), ["다음 학생부터는", "바로 답해요"], "관리자 등록 답변으로 표시됩니다", photo="students"),
    title_scene("물어봐 캠퍼스", "물어보면, 학교 자료로 답합니다", "RAG + sLLM  ·  캡스톤디자인 2 · 1조 송승현 · 이승우", dur=4.5, photo="campus"),
]
XF = 0.6      # 장면 사이 겹치는 시간 (초)


def frames():
    for i, sc in enumerate(SCENES):
        n = int(sc.dur * FPS)
        nxt = SCENES[i + 1] if i + 1 < len(SCENES) else None
        xf = int(XF * FPS) if nxt else 0
        for f in range(n - xf):
            yield sc.draw(f / FPS)
        for f in range(xf):
            a = (f + 1) / (xf + 1)
            yield (sc.draw((n - xf + f) / FPS) * (1 - a) + nxt.draw(f / FPS) * a).astype(np.uint8)
        if nxt:
            nxt.skip = xf


def main():
    total = sum(s.dur for s in SCENES) - XF * (len(SCENES) - 1)
    w = imageio_ffmpeg.write_frames(str(OUT), (W, H), fps=FPS, codec="libx264", pix_fmt_out="yuv420p", quality=None,
                                    output_params=["-crf", "12", "-preset", "slow", "-tune", "stillimage"],   # 12/08: 화질 올림 (작은 글씨 뭉개짐 방지)
                                    macro_block_size=8)
    w.send(None)
    k = 0
    for i, sc in enumerate(SCENES):
        start = int(getattr(sc, "skip", 0))
        n = int(sc.dur * FPS)
        nxt = SCENES[i + 1] if i + 1 < len(SCENES) else None
        xf = int(XF * FPS) if nxt else 0
        for f in range(start, n - xf):
            w.send(np.ascontiguousarray(sc.draw(f / FPS))); k += 1
        for f in range(xf):
            a = (f + 1) / (xf + 1)
            fr = sc.draw((n - xf + f) / FPS).astype(np.float32) * (1 - a) + nxt.draw(f / FPS).astype(np.float32) * a
            w.send(np.ascontiguousarray(fr.astype(np.uint8))); k += 1
        if nxt:
            nxt.skip = xf
    w.close()
    print(f"saved {OUT} frames {k} ({k / FPS:.1f}s, planned {total:.1f}s)")


if __name__ == "__main__":
    main()

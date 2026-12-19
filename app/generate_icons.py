"""StreamCapture ikon seti üretici (Pillow).

1024x1024 tuvalde çizip LANCZOS ile küçülterek keskin/anti-aliased
ikonlar üretir. Script olarak çalıştırılır:

    python app/generate_icons.py
"""

import os

from PIL import Image, ImageDraw

BASE = 1024
MARGIN = 48
RADIUS = 220


def _dikey_gecis(ust, alt, genislik, yukseklik):
    """İki renk arasında dikey doğrusal geçiş üretir (RGBA)."""
    serit = Image.new("RGBA", (1, yukseklik))
    pikseller = serit.load()
    for y in range(yukseklik):
        oran = y / max(1, yukseklik - 1)
        r = int(ust[0] + (alt[0] - ust[0]) * oran)
        g = int(ust[1] + (alt[1] - ust[1]) * oran)
        b = int(ust[2] + (alt[2] - ust[2]) * oran)
        pikseller[0, y] = (r, g, b, 255)
    return serit.resize((genislik, yukseklik))


def _yuvarlak_poligon_maske(noktalar, yuvarlak=26):
    """Köşeleri küçük dairelerle yumuşatılmış poligon maskesi (L)."""
    maske = Image.new("L", (BASE, BASE), 0)
    cizim = ImageDraw.Draw(maske)
    cizim.polygon(noktalar, fill=255)
    for x, y in noktalar:
        cizim.ellipse(
            (x - yuvarlak, y - yuvarlak, x + yuvarlak, y + yuvarlak), fill=255
        )
    return maske


def draw_icon():
    canvas = Image.new("RGBA", (BASE, BASE), (0, 0, 0, 0))

    # 1) Yuvarlatılmış kare arka plan + koyu grafit dikey geçiş
    kutu = (MARGIN, MARGIN, BASE - MARGIN, BASE - MARGIN)
    cerceve_maske = Image.new("L", (BASE, BASE), 0)
    ImageDraw.Draw(cerceve_maske).rounded_rectangle(
        kutu, radius=RADIUS, fill=255
    )
    zemin = _dikey_gecis(
        (0x18, 0x1C, 0x24), (0x23, 0x2A, 0x36), BASE, BASE
    )
    canvas.paste(zemin, (0, 0), cerceve_maske)

    # 2) İnce mavi-gri iç kenarlık
    cizim = ImageDraw.Draw(canvas)
    cizim.rounded_rectangle(
        kutu, radius=RADIUS, outline=(0x33, 0x41, 0x55, 255), width=10
    )

    # 3) Stilize yayın halkaları (düşük opaklık, okun arkasında)
    isik = Image.new("RGBA", (BASE, BASE), (0, 0, 0, 0))
    isik_cizim = ImageDraw.Draw(isik)
    merkez_x, merkez_y = BASE // 2, 520
    for yaricap, renk in (
        (330, (0x29, 0xB6, 0xF6, 90)),
        (412, (0x38, 0xBD, 0xF8, 55)),
    ):
        yay_kutu = (
            merkez_x - yaricap,
            merkez_y - yaricap,
            merkez_x + yaricap,
            merkez_y + yaricap,
        )
        isik_cizim.arc(yay_kutu, start=200, end=340, fill=renk, width=26)
        isik_cizim.arc(yay_kutu, start=20, end=160, fill=renk, width=26)
    canvas = Image.alpha_composite(canvas, isik)

    # 4) Dolgun indirme oku (gövde + başlık), mavi geçişli
    ok_maske = Image.new("L", (BASE, BASE), 0)
    ok_cizim = ImageDraw.Draw(ok_maske)
    ok_cizim.rounded_rectangle((452, 240, 572, 548), radius=40, fill=255)
    bas_noktalari = [(372, 512), (652, 512), (512, 676)]
    bas_maske = _yuvarlak_poligon_maske(bas_noktalari, 28)
    ok_maske = Image.composite(
        Image.new("L", (BASE, BASE), 255), ok_maske, bas_maske
    )
    ok_maske.paste(255, mask=bas_maske)
    ok_gecis = _dikey_gecis(
        (0x29, 0xB6, 0xF6), (0x0E, 0x63, 0x9C), BASE, BASE
    )
    canvas.paste(ok_gecis, (0, 0), ok_maske)

    # Üst parlama vurgusu (ok gövdesinin tepesinde)
    vurgu = Image.new("RGBA", (BASE, BASE), (0, 0, 0, 0))
    ImageDraw.Draw(vurgu).rounded_rectangle(
        (476, 262, 548, 306), radius=22, fill=(255, 255, 255, 70)
    )
    canvas = Image.alpha_composite(canvas, vurgu)

    # 5) Alt yakalama / taban çizgisi
    cizim = ImageDraw.Draw(canvas)
    cizim.rounded_rectangle(
        (300, 724, 724, 796), radius=36, fill=(0xE6, 0xED, 0xF3, 255)
    )

    # 6) Sağ üst canlı kayıt rozeti
    rozet_x, rozet_y = 785, 240
    cizim.ellipse(
        (rozet_x - 132, rozet_y - 132, rozet_x + 132, rozet_y + 132),
        fill=(0x18, 0x1C, 0x24, 255),
    )
    cizim.ellipse(
        (rozet_x - 105, rozet_y - 105, rozet_x + 105, rozet_y + 105),
        fill=(0xFF, 0x3B, 0x30, 255),
    )
    parlak = Image.new("RGBA", (BASE, BASE), (0, 0, 0, 0))
    ImageDraw.Draw(parlak).ellipse(
        (rozet_x - 52, rozet_y - 62, rozet_x - 8, rozet_y - 18),
        fill=(255, 255, 255, 170),
    )
    canvas = Image.alpha_composite(canvas, parlak)

    return canvas


def _kaydet(base_image):
    kok = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    assets = os.path.join(kok, "app", "assets")
    ext_icons = os.path.join(kok, "extension", "icons")
    os.makedirs(assets, exist_ok=True)
    os.makedirs(ext_icons, exist_ok=True)

    def boyutla(size):
        return base_image.resize((size, size), Image.LANCZOS)

    boyutla(256).save(os.path.join(assets, "icon.png"))
    base_image.save(
        os.path.join(assets, "icon.ico"),
        format="ICO",
        sizes=[
            (16, 16),
            (24, 24),
            (32, 32),
            (48, 48),
            (64, 64),
            (128, 128),
            (256, 256),
        ],
    )
    boyutla(16).save(os.path.join(ext_icons, "icon16.png"))
    boyutla(48).save(os.path.join(ext_icons, "icon48.png"))
    boyutla(128).save(os.path.join(ext_icons, "icon128.png"))


def main():
    ikon = draw_icon()
    _kaydet(ikon)


if __name__ == "__main__":
    main()

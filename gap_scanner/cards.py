"""Image cards for the public seal channel: a sealed capsule when a signal is recorded, and the same
capsule opened 30 days later. Cards show nothing a caption doesn't: the sealed card has no trade details."""
import io
import math

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:                      # pragma: no cover - cards are optional
    Image = None

W, H = 1080, 1080
BG, PANEL, LINE = (5, 7, 13), (10, 15, 26), (31, 42, 64)
CYAN, VIOLET, TEXT, MUTE, RED, AMBER = (94, 234, 212), (167, 139, 250), (230, 234, 242), (170, 179, 197), (248, 113, 113), (251, 191, 36)
FONT_DIRS = ["/usr/share/fonts/truetype/dejavu/", "/usr/share/fonts/dejavu/"]


def _font(size, bold=False, mono=False):
    name = "DejaVuSansMono" if mono else "DejaVuSans"
    name += "-Bold.ttf" if bold else ".ttf"
    for d in FONT_DIRS:
        try:
            return ImageFont.truetype(d + name, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def _base(title_color):
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    for x in range(0, W, 36):                              # dotted grid
        for y in range(0, H, 36):
            d.point((x, y), fill=(21, 28, 43))
    cx, cy = W // 2, 330
    for r, col in ((230, LINE), (180, title_color), (120, VIOLET)):
        d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=col, width=3)
    for k in range(72):                                     # vault dial
        a = k * math.pi / 36
        d.line((cx + 205 * math.cos(a), cy + 205 * math.sin(a), cx + 222 * math.cos(a), cy + 222 * math.sin(a)), fill=LINE, width=4)
    return im, d, cx, cy


def _center(d, y, text, font, fill):
    w = d.textlength(text, font=font)
    d.text(((W - w) / 2, y), text, font=font, fill=fill)


def _png(im):
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def _group(digest, n=32):
    s = digest[:n]
    return " ".join(s[i:i + 4] for i in range(0, len(s), 4))


def sealed_card(seq, stamp, digest, opens, site=""):
    """seq: 57 · stamp: '28 Dec 2026, 09:42:15 IST' · opens: '27 Jan 2027'."""
    if Image is None:
        return None
    im, d, cx, cy = _base(CYAN)
    # padlock
    d.rounded_rectangle((cx - 58, cy - 10, cx + 58, cy + 80), radius=14, fill=CYAN)
    d.arc((cx - 40, cy - 75, cx + 40, cy + 15), 180, 360, fill=CYAN, width=16)
    d.ellipse((cx - 11, cy + 18, cx + 11, cy + 40), fill=BG)
    d.rectangle((cx - 4, cy + 34, cx + 4, cy + 58), fill=BG)
    _center(d, 600, "BRAMASHTRA", _font(30, bold=True), MUTE)
    _center(d, 645, f"SEALED CAPSULE #{seq}", _font(64, bold=True), TEXT)
    _center(d, 735, stamp, _font(34), CYAN)
    _center(d, 800, _group(digest), _font(30, mono=True), VIOLET)
    d.rounded_rectangle((190, 880, W - 190, 950), radius=35, outline=LINE, width=3)
    _center(d, 897, f"Opens on {opens}", _font(32, bold=True), AMBER)
    if site:
        _center(d, 990, site, _font(26), MUTE)
    return _png(im)


def opened_card(seq, label, sealed_at, entry, exit_px, pnl, reason, site=""):
    """Revealed 30 days later: which option, entry/exit and how it ended."""
    if Image is None:
        return None
    win = pnl > 0
    col = CYAN if win else RED
    im, d, cx, cy = _base(col)
    # open lock
    d.rounded_rectangle((cx - 58, cy - 10, cx + 58, cy + 80), radius=14, fill=col)
    d.arc((cx - 40, cy - 105, cx + 40, cy - 15), 180, 360, fill=col, width=16)
    d.line((cx + 32, cy - 60, cx + 32, cy - 10), fill=col, width=16)
    _center(d, 600, f"CAPSULE #{seq} OPENED", _font(34, bold=True), MUTE)
    _center(d, 650, label, _font(60, bold=True), TEXT)
    _center(d, 735, f"Sealed {sealed_at}", _font(30), MUTE)
    _center(d, 790, f"Entry Rs {entry:.2f}  →  Exit Rs {exit_px:.2f}", _font(36), TEXT)
    _center(d, 850, f"{'+' if win else ''}{pnl:.2f}%  ·  {'Profit' if win else 'Loss'}", _font(46, bold=True), col)
    if site:
        _center(d, 990, f"Check it yourself at {site}", _font(26), MUTE)
    return _png(im)

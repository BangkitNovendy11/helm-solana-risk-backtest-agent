#!/usr/bin/env python3
"""Build the HELM demo video (<=3 min) + README screenshots.

Runs the agent LIVE (real CoinGecko + Solana RPC output), then renders
a terminal-style video frame by frame with PIL and assembles with ffmpeg.

Usage: python3 demo/make_video.py
Output: demo/helm-demo.mp4, docs/screenshot-*.png
"""
import os
import subprocess
import sys
import textwrap

from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRAMES = os.path.join(ROOT, "demo", "frames")
DOCS = os.path.join(ROOT, "docs")
VIDEO = os.path.join(ROOT, "demo", "helm-demo.mp4")
WALLET = "BJE5MMbqXjVwjAF7oxwPYXnTXDyspzZyt4vwenNw5ruG"

W, H = 1280, 720
FPS = 12
BG = (13, 17, 23)
FG = (230, 237, 243)
GREEN = (63, 185, 80)
AMBER = (210, 153, 34)
DIM = (139, 148, 158)
ACCENT = (88, 166, 255)

MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
MONO_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"
SANS_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


def font(path, size):
    return ImageFont.truetype(path, size)


def run_agent(args):
    """Run the agent live; return stdout text."""
    proc = subprocess.run(
        [sys.executable, "agent.py"] + args,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
    )
    return proc.stdout + proc.stderr


def blank():
    return Image.new("RGB", (W, H), BG)


def draw_terminal_base(draw):
    draw.rounded_rectangle([24, 24, W - 24, H - 24], radius=12,
                           outline=(48, 54, 61), width=2)
    draw.ellipse([48, 42, 60, 54], fill=(255, 95, 86))
    draw.ellipse([68, 42, 80, 54], fill=(255, 189, 46))
    draw.ellipse([88, 42, 100, 54], fill=(39, 201, 63))
    draw.text((116, 36), "helm — zsh", font=font(MONO, 16), fill=DIM)


def render_terminal(lines):
    img = blank()
    draw = ImageDraw.Draw(img)
    draw_terminal_base(draw)
    f = font(MONO, 19)
    y = 72
    for text, color in lines:
        for chunk in textwrap.wrap(text, width=96, replace_whitespace=False,
                                   drop_whitespace=False) or [""]:
            draw.text((48, y), chunk, font=f, fill=color)
            y += 26
            if y > H - 60:
                return img
    return img


def render_title(lines, accent_line=None):
    img = blank()
    draw = ImageDraw.Draw(img)
    draw.text((80, 200), "HELM", font=font(SANS_BOLD, 150), fill=GREEN)
    y = 380
    for text in lines:
        draw.text((84, y), text, font=font(MONO, 26), fill=FG)
        y += 44
    if accent_line:
        draw.text((84, y + 10), accent_line, font=font(MONO, 22), fill=ACCENT)
    return img


def clean_emoji(text):
    repl = {"🟢": "", "🟡": "", "🔴": "", "✅": "[ok]", "⚠️": "[!]",
            "ℹ️": "[i]", "⚪": ""}
    for k, v in repl.items():
        text = text.replace(k, v)
    return text.replace("**", "")


def render_report_card(report_path):
    """Render the risk report as a document card (key sections only)."""
    with open(report_path) as f:
        text = f.read()
    img = blank()
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([60, 40, W - 60, H - 40], radius=12,
                           outline=(48, 54, 61), width=2)
    f_title = font(SANS_BOLD, 28)
    f_body = font(MONO, 17)
    lines = []
    in_backtest = False
    for raw in text.splitlines():
        if raw.startswith("# "):
            lines.append(("TITLE", clean_emoji(raw[2:])))
        elif raw.startswith("**Risk:"):
            lines.append(("RISK", clean_emoji(raw)))
        elif raw.startswith("## Suggested"):
            lines.append(("SECTION", "Suggested position size"))
        elif raw.startswith("For a **$"):
            lines.append(("BODY", clean_emoji(raw)))
        elif raw.startswith("## Backtest"):
            lines.append(("SECTION", "Backtest — 30 days, $1,000"))
            in_backtest = True
        elif in_backtest and raw.startswith("| ") and "---" not in raw \
                and "Strategy" not in raw:
            lines.append(("ROW", clean_emoji(raw)))
        elif raw.startswith("**Best in this window"):
            lines.append(("BEST", clean_emoji(raw)))
        if len(lines) >= 22:
            break
    y = 66
    for kind, raw in lines:
        if kind == "TITLE":
            draw.text((90, y), raw, font=f_title, fill=FG)
            y += 50
        elif kind == "RISK":
            draw.text((90, y), raw, font=font(MONO_BOLD, 20), fill=AMBER)
            y += 36
        elif kind == "SECTION":
            draw.text((90, y), raw, font=font(MONO_BOLD, 20), fill=ACCENT)
            y += 34
        elif kind == "BODY":
            for chunk in textwrap.wrap(raw, width=100):
                draw.text((90, y), chunk, font=f_body, fill=FG)
                y += 26
        elif kind == "ROW":
            cells = [c.strip() for c in raw.strip("|").split("|")]
            short = f"{cells[0][:40]:<40} {cells[1]:>10}  {cells[2]:>8}  {cells[3]}"
            draw.text((90, y), short, font=f_body, fill=FG)
            y += 26
        elif kind == "BEST":
            for chunk in textwrap.wrap(raw, width=100):
                draw.text((90, y), chunk, font=font(MONO_BOLD, 18), fill=GREEN)
                y += 26
        if y > H - 70:
            break
    return img


def frames_for_terminal_output(cmd, output, hold_frames=8):
    frames = []
    shown = []
    full = f"$ {cmd}"
    for i in range(1, len(full) + 1, 3):
        frames.append(render_terminal([(full[:i] + "▌", GREEN)]))
    frames.append(render_terminal([(full, GREEN)]))
    shown.append((full, GREEN))
    for line in output.splitlines():
        if not line.strip():
            continue
        color = GREEN if line.startswith("[") else FG
        shown.append((line, color))
        for _ in range(hold_frames):
            frames.append(render_terminal(list(shown)))
    for _ in range(24):
        frames.append(render_terminal(list(shown)))
    return frames


def hold(img, seconds):
    return [img] * int(seconds * FPS)


def main():
    os.makedirs(FRAMES, exist_ok=True)
    os.makedirs(DOCS, exist_ok=True)
    print("== running HELM live: BONK ==")
    bonk_out = run_agent(["BONK"])
    print(bonk_out)
    print("== running HELM live: wallet ==")
    wallet_out = run_agent([WALLET])
    print(wallet_out)

    frames = []
    frames += hold(render_title(
        ["Solana Position Risk & Backtest Agent",
         "Live CoinGecko data  •  Solana on-chain facts"],
        "CoinGecko x Superteam  —  Long Tail: Trading & Financial Markets"), 4)
    frames += frames_for_terminal_output("python3 agent.py BONK", bonk_out)
    report_path = os.path.join(ROOT, "reports", "report-bonk.md")
    report_img = render_report_card(report_path)
    frames += hold(report_img, 10)
    frames += frames_for_terminal_output(
        f"python3 agent.py {WALLET[:8]}...", wallet_out)
    frames += hold(render_title(
        ["How big is too big? HELM answers it.",
         "Risk score, position size, backtest — one command."],
        "github.com/BangkitNovendy11  •  HELM — research, not financial advice"), 5)

    print(f"rendering {len(frames)} frames ...")
    for i, img in enumerate(frames):
        img.save(os.path.join(FRAMES, f"frame_{i:04d}.png"))
    term_img = render_terminal([(f"$ python3 agent.py BONK", GREEN)] +
                               [(l, GREEN if l.startswith("[") else FG)
                                for l in bonk_out.splitlines() if l.strip()])
    term_img.save(os.path.join(DOCS, "screenshot-terminal.png"))
    report_img.save(os.path.join(DOCS, "screenshot-report.png"))
    wl_img = render_terminal(
        [(f"$ python3 agent.py {WALLET[:8]}...", GREEN)] +
        [(l, FG) for l in wallet_out.splitlines() if l.strip()])
    wl_img.save(os.path.join(DOCS, "screenshot-wallet.png"))

    print("assembling video with ffmpeg ...")
    subprocess.run([
        "ffmpeg", "-y", "-framerate", str(FPS),
        "-i", os.path.join(FRAMES, "frame_%04d.png"),
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart", VIDEO,
    ], check=True, capture_output=True)
    for f in os.listdir(FRAMES):
        os.remove(os.path.join(FRAMES, f))
    os.rmdir(FRAMES)
    dur = len(frames) / FPS
    print(f"done: {VIDEO} ({dur:.0f}s, {len(frames)} frames)")
    print(f"screenshots in {DOCS}")


if __name__ == "__main__":
    main()

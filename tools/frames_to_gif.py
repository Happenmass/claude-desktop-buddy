#!/usr/bin/env python3
"""
Turn per-frame character crops into the GIFs a character pack expects.

Batch mode (primary): pass a parent directory whose subdirectories are
animation states (sleep/, idle_1/, idle_2/, busy/, ...) and each
subdirectory holds pre-extracted frames (one character per file). One
<state>.gif is written per subdirectory.

Leaf mode: pass a directory of frames directly (or a list of frame files)
to produce a single GIF; requires `-o <path.gif>`.

Frames are ordered by a natural key so "Image.jpg", "Image 1.jpg",
"Image 2.jpg", ..., "Image 10.jpg" line up correctly. Each frame is
scaled down (aspect-preserving, no upscale) to fit the canvas, then
right-aligned with `--right-pad` px to the canvas right edge and vertically
centered. Transparent input is flattened to the canvas background color.

Usage:
  # Batch — every subdir of wukong/ becomes characters/wukong/<state>.gif:
  python3 tools/frames_to_gif.py wukong/ -o characters/wukong/

  # Single state:
  python3 tools/frames_to_gif.py wukong/sleep/ -o characters/wukong/sleep.gif

  # Explicit frame list:
  python3 tools/frames_to_gif.py frame1.png frame2.png ... -o out.gif
"""
import argparse
import re
from pathlib import Path
from PIL import Image

VALID_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def natural_key(p: Path):
    """Sort 'Name.ext' before 'Name 1.ext' < 'Name 2.ext' < ... < 'Name 10.ext'."""
    m = re.match(r"^(.*?)\s+(\d+)(\.[^.]+)$", p.name)
    if m:
        return (m.group(1), int(m.group(2)), m.group(3))
    m2 = re.match(r"^(.*?)(\.[^.]+)$", p.name)
    if m2:
        return (m2.group(1), -1, m2.group(2))
    return (p.name, -1, "")


def _frames_in(d: Path) -> list[Path]:
    return sorted(
        [p for p in d.iterdir() if p.is_file() and p.suffix.lower() in VALID_EXTS],
        key=natural_key,
    )


def resolve_states(src_args: list[Path]) -> dict[str, list[Path]]:
    """Return {state_name: [frame_paths]}.

    Multiple positional args → single state (name from first path's parent).
    Single directory → batch if any subdir has frames, otherwise leaf.
    """
    if len(src_args) > 1:
        return {"frames": list(src_args)}

    src = src_args[0]
    if src.is_file():
        return {"frames": [src]}
    if not src.is_dir():
        raise ValueError(f"{src}: not a file or directory")

    # Prefer batch when subdirs contain frames — avoids picking up stray
    # GIFs or intermediate outputs left in the parent.
    subdir_states = {}
    for sub in sorted(src.iterdir()):
        if sub.is_dir():
            frames = _frames_in(sub)
            if frames:
                subdir_states[sub.name] = frames
    if subdir_states:
        return subdir_states

    direct = _frames_in(src)
    if direct:
        return {src.name: direct}
    raise ValueError(f"no frames found under {src}")


def compose_and_stitch(frames_paths: list[Path], W: int, H: int, right_pad: int,
                       frame_ms: int, colors: int, out: Path,
                       bg_rgb=(0, 0, 0)) -> Path:
    out_frames = []
    for p in frames_paths:
        im = Image.open(p).convert("RGBA")
        scale = min(W / im.width, H / im.height, 1.0)
        if scale < 1.0:
            im = im.resize((max(1, round(im.width * scale)),
                            max(1, round(im.height * scale))), Image.LANCZOS)
        canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        x = W - right_pad - im.width
        y = (H - im.height) // 2
        canvas.paste(im, (x, y))
        flat = Image.new("RGB", (W, H), bg_rgb)
        flat.paste(canvas, mask=canvas.split()[-1])
        out_frames.append(flat.convert("P", palette=Image.ADAPTIVE, colors=colors))

    out_frames[0].save(
        out, save_all=True, append_images=out_frames[1:],
        duration=frame_ms, loop=0, disposal=2, optimize=True,
    )
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src", nargs="+", type=Path,
                    help="parent dir (batch), leaf dir, or individual frame files")
    ap.add_argument("-o", "--output", type=Path,
                    help="output dir (batch/leaf) or .gif path (single); defaults to input dir in batch mode")
    ap.add_argument("--width", type=int, default=96)
    ap.add_argument("--height", type=int, default=110)
    ap.add_argument("--right-pad", type=int, default=10,
                    help="px between image right edge and canvas right edge")
    ap.add_argument("--frame-ms", type=int, default=200, help="per-frame duration (200ms = 5fps)")
    ap.add_argument("--colors", type=int, default=64, help="adaptive palette size (matches prep_character.py)")
    args = ap.parse_args()

    states = resolve_states(args.src)

    # Pick output location.
    if args.output and args.output.suffix.lower() == ".gif":
        if len(states) != 1:
            ap.error("-o <file.gif> requires exactly one state (leaf or file list)")
        out_paths = {next(iter(states)): args.output}
        args.output.parent.mkdir(parents=True, exist_ok=True)
    else:
        out_dir = args.output or (args.src[0] if args.src[0].is_dir() else args.src[0].parent)
        out_dir.mkdir(parents=True, exist_ok=True)
        out_paths = {name: out_dir / f"{name}.gif" for name in states}

    total = 0
    for name, frames in states.items():
        out = compose_and_stitch(frames, args.width, args.height, args.right_pad,
                                 args.frame_ms, args.colors, out_paths[name])
        size = out.stat().st_size
        total += size
        print(f"  {name}: {len(frames)} frames -> {out} ({size:,} bytes)")
    if len(states) > 1:
        print(f"  total: {total:,} bytes (cap 1,843,200 / 1800 KB)")


if __name__ == "__main__":
    main()

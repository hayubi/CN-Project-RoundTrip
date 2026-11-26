#!/usr/bin/env python3
"""
make_site.py - generate the test web site: index.html with N embedded images.

Images are real PNG files filled with random pixels (incompressible), so every
object has a predictable size on the wire. Default sizes are 6-12 KB, which fit
inside Linux's initial congestion window (10 segments, about 14 KB): one object
then costs one RTT to transfer, matching the textbook model.

Also creates form.html (POST demo).

Usage: python3 make_site.py --out ../www --count 20 [--min-kb 6 --max-kb 12]
       python3 make_site.py --out ../www --touch 5     # "update" 5 objects
"""

import argparse
import os
import random
import struct
import time
import zlib


def png_bytes(width, height, seed):
    rnd = random.Random(seed)
    raw = bytearray()
    for _ in range(height):
        raw.append(0)  # filter type: none
        raw.extend(rnd.getrandbits(8) for _ in range(width * 3))

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)  # 8-bit RGB
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) +
            chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def image_for_size(target_bytes, seed):
    # random RGB is incompressible: ~3 bytes per pixel
    side = max(8, int((target_bytes / 3) ** 0.5))
    return png_bytes(side, side, seed)


def build(out, count, min_kb, max_kb, seed):
    img_dir = os.path.join(out, "images")
    os.makedirs(img_dir, exist_ok=True)
    rnd = random.Random(seed)
    names = []
    for i in range(1, count + 1):
        size = rnd.randint(min_kb * 1024, max_kb * 1024)
        name = f"img{i:02d}.png"
        with open(os.path.join(img_dir, name), "wb") as f:
            f.write(image_for_size(size, seed * 1000 + i))
        names.append(name)

    tiles = "\n".join(
        f'    <figure><img src="/images/{n}" width="96" height="96" alt="object {i+1}">'
        f"<figcaption>{n}</figcaption></figure>" for i, n in enumerate(names))
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>CS-3001 Project 20 test page ({count} objects)</title>
  <style>
    body {{ font-family: sans-serif; margin: 2rem; background:#fafafa; color:#222 }}
    .grid {{ display:grid; grid-template-columns: repeat(auto-fill, 110px); gap: 12px }}
    figure {{ margin:0; text-align:center; font-size:12px }}
    img {{ image-rendering: pixelated; border:1px solid #ccc }}
  </style>
</head>
<body>
  <h1>HTTP/1.1 test page</h1>
  <p>Base HTML file plus {count} embedded objects. Generated {time.strftime('%Y-%m-%d %H:%M:%S')}.</p>
  <div class="grid">
{tiles}
  </div>
  <p><a href="/form.html">POST demo form</a> | <a href="/old-index.html">old link (301)</a> |
     <a href="/missing.html">missing page (404)</a></p>
</body>
</html>
"""
    with open(os.path.join(out, "index.html"), "w") as f:
        f.write(html)

    form = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>POST demo</title></head>
<body style="font-family:sans-serif;margin:2rem">
  <h1>POST demo</h1>
  <form method="POST" action="/submit">
    <label>Name <input name="name" value="Manahil"></label><br><br>
    <label>Roll no <input name="roll" value="24K-1026"></label><br><br>
    <button type="submit">Send POST</button>
  </form>
</body></html>
"""
    with open(os.path.join(out, "form.html"), "w") as f:
        f.write(form)
    total = sum(os.path.getsize(os.path.join(img_dir, n)) for n in names)
    print(f"wrote {out}/index.html + {count} images ({total/1024:.1f} KB total) + form.html")


def touch(out, k, seed):
    """Modify k images (new pixels, new mtime) to simulate updated content."""
    img_dir = os.path.join(out, "images")
    names = sorted(n for n in os.listdir(img_dir) if n.endswith(".png"))
    rnd = random.Random(seed if seed is not None else time.time())
    chosen = sorted(rnd.sample(names, min(k, len(names))))
    now = time.time()
    for n in chosen:
        p = os.path.join(img_dir, n)
        size = os.path.getsize(p)
        with open(p, "wb") as f:
            f.write(image_for_size(size, rnd.getrandbits(32)))
        # make sure Last-Modified moves forward by at least one second
        os.utime(p, (now + 1, now + 1))
    print("updated:", " ".join(chosen))
    return chosen


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    p = argparse.ArgumentParser()
    p.add_argument("--out", default=os.path.join(here, "..", "www"))
    p.add_argument("--count", type=int, default=20)
    p.add_argument("--min-kb", type=int, default=6)
    p.add_argument("--max-kb", type=int, default=12)
    p.add_argument("--seed", type=int, default=3001)
    p.add_argument("--touch", type=int, default=0, help="update K existing images and exit")
    a = p.parse_args()
    if a.touch:
        touch(a.out, a.touch, None)
    else:
        build(a.out, a.count, a.min_kb, a.max_kb, a.seed)


if __name__ == "__main__":
    main()

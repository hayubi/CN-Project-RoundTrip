#!/usr/bin/env python3
"""
compare_nginx.py - table and plot for the optional Nginx comparison.

Reads results/nginx_compare.jsonl and results/nginx_bench.jsonl
(written by scripts/compare_nginx.sh) and writes
results/nginx_table.md and results/plots/nginx_comparison.png.
"""

import json
import os
import statistics
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
R = os.path.join(HERE, "..", "results")
INK, INK2, GRID, SURFACE = "#0b0b0b", "#52514e", "#e4e3df", "#fcfcfb"
OURS, NGINX = "#2a78d6", "#1baf7a"


def load(name):
    p = os.path.join(R, name)
    if not os.path.exists(p):
        return []
    with open(p) as f:
        return [json.loads(l) for l in f if l.strip()]


def ms(vals):
    m = statistics.mean(vals)
    sd = statistics.stdev(vals) if len(vals) > 1 else 0.0
    return m, sd


def main():
    pages, bench = load("nginx_compare.jsonl"), load("nginx_bench.jsonl")
    if not pages:
        raise SystemExit("no data - run: sudo ./scripts/compare_nginx.sh")

    pg = defaultdict(list)
    for r in pages:
        pg[(r["rtt_ms"], r["mode"], r["server"])].append(r["page_load_ms"])
    bg = defaultdict(list)
    for b in bench:
        bg[(b["rtt_ms"], b["server"])].append(b["req_per_s"])

    rtts = sorted({k[0] for k in pg})
    md = ["# Optional feature - comparison with Nginx", "",
          "Same www/ folder, same topology and netem RTT. Our server: Python sockets + thread pool "
          "(port 8080). Nginx 1.x (port 8081). Mean ± standard deviation over the runs.", "",
          "## Table N1 - Page load time (ms), 20-object page", "",
          "| RTT | Mode | Our server | Nginx | Ours / Nginx |", "|---|---|---|---|---|"]
    for rtt in rtts:
        for mode in ("nonpersistent", "persistent"):
            o, n = pg.get((rtt, mode, "ours")), pg.get((rtt, mode, "nginx"))
            if not o or not n:
                continue
            (om, osd), (nm, nsd) = ms(o), ms(n)
            md.append(f"| {rtt} ms | {mode} | {om:.1f} ± {osd:.1f} | {nm:.1f} ± {nsd:.1f} | {om / nm:.2f} |")

    md += ["", "## Table N2 - Requests per second (10 clients, persistent)", "",
           "| RTT | Our server | Nginx | Nginx / ours |", "|---|---|---|---|"]
    brtts = sorted({k[0] for k in bg})
    for rtt in brtts:
        o, n = bg.get((rtt, "ours")), bg.get((rtt, "nginx"))
        if not o or not n:
            continue
        (om, osd), (nm, nsd) = ms(o), ms(n)
        label = "0 ms (no delay)" if rtt == 0 else f"{rtt} ms"
        md.append(f"| {label} | {om:.1f} ± {osd:.1f} | {nm:.1f} ± {nsd:.1f} | {nm / om:.2f}× |")

    md += ["", "Reading the result: with no added delay the server's own speed (CPU) decides, "
           "so the C-based Nginx is faster. With 20-200 ms RTT the network round trips dominate and "
           "both servers give nearly the same page load time - the textbook RTT model depends on "
           "the protocol (persistent or not), not on how fast the server software is."]

    with open(os.path.join(R, "nginx_table.md"), "w") as f:
        f.write("\n".join(md) + "\n")
    print("\n".join(md))

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("matplotlib missing - skipping plot")
        return
    plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False,
                         "figure.facecolor": SURFACE, "axes.facecolor": SURFACE,
                         "axes.edgecolor": INK2, "xtick.color": INK2, "ytick.color": INK2})
    fig, axes = plt.subplots(1, 2, figsize=(10, 4))

    ax = axes[0]
    labels, xs, w = [], [], 0.38
    for i, rtt in enumerate(rtts):
        for j, mode in enumerate(("nonpersistent", "persistent")):
            x = i * 2.4 + j * 1.0
            xs.append(x)
            labels.append(f"{rtt} ms\n{'non-pers.' if mode == 'nonpersistent' else 'persistent'}")
            for k, (srv, col) in enumerate((("ours", OURS), ("nginx", NGINX))):
                v = pg.get((rtt, mode, srv))
                if v:
                    m, sd = ms(v)
                    ax.bar(x + (k - 0.5) * w, m, w * 0.92, yerr=sd, capsize=2, color=col,
                           label=("Our server" if srv == "ours" else "Nginx") if (i, j) == (0, 0) else None,
                           zorder=2)
    ax.set_xticks(xs)
    ax.set_xticklabels(labels, fontsize=8)
    ax.set_ylabel("Page load time (ms)")
    ax.set_title("Page load time: ours vs Nginx", loc="left", fontsize=11)
    ax.yaxis.grid(True, color=GRID, zorder=0)
    ax.legend(frameon=False, fontsize=9)

    ax = axes[1]
    xs = list(range(len(brtts)))
    for k, (srv, col) in enumerate((("ours", OURS), ("nginx", NGINX))):
        vals = [ms(bg[(r, srv)]) if bg.get((r, srv)) else (0, 0) for r in brtts]
        ax.bar([x + (k - 0.5) * w for x in xs], [v[0] for v in vals], w * 0.92,
               yerr=[v[1] for v in vals], capsize=2, color=col,
               label="Our server" if srv == "ours" else "Nginx", zorder=2)
    ax.set_xticks(xs)
    ax.set_xticklabels(["no delay" if r == 0 else f"{r} ms" for r in brtts])
    ax.set_yscale("log")
    ax.set_ylabel("Requests per second (log)")
    ax.set_title("Throughput: ours vs Nginx", loc="left", fontsize=11)
    ax.yaxis.grid(True, color=GRID, which="both", zorder=0)
    ax.legend(frameon=False, fontsize=9)

    fig.tight_layout()
    os.makedirs(os.path.join(R, "plots"), exist_ok=True)
    out = os.path.join(R, "plots", "nginx_comparison.png")
    fig.savefig(out, dpi=160)
    print(f"\nwrote results/nginx_table.md and {out}")


if __name__ == "__main__":
    main()

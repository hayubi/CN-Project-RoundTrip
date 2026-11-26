#!/usr/bin/env python3
"""
analyze.py - turn results/raw.jsonl + results/bench.jsonl into the experiment
table (mean, standard deviation, range over the runs), a CSV, and plots.
It also computes the textbook (Kurose & Ross 2.2.2) RTT model for each mode
from the RTT that was actually measured with ping.

Textbook model, N embedded objects, transmission time ignored:
  non-persistent, serial  : 2 RTT per object, base included -> 2(N+1) RTT
  persistent, no pipelining: 1 RTT handshake + (N+1) requests -> (N+2) RTT
  persistent, pipelined   : handshake + base + one round for all objects -> 3 RTT
  proxy (conditional GET) : client<->proxy is on the LAN (~0); the proxy keeps one
                            persistent connection to the server and sends N+1
                            conditional GETs -> (N+2) RTT, same as persistent
  proxy (fresh, max-age)  : no contact with the server -> ~0 RTT

Usage: python3 analysis/analyze.py [--results results]
Outputs: results/results_table.md, results/summary.csv, results/plots/*.png
"""

import argparse
import csv
import json
import os
import statistics
from collections import defaultdict

ORDER = ["nonpersistent", "persistent", "pipelined", "proxy_cold", "proxy_warm",
         "proxy_after_update", "proxy_fresh"]
LABEL = {
    "nonpersistent": "Non-persistent (HTTP/1.0)",
    "persistent": "Persistent (keep-alive)",
    "pipelined": "Persistent + pipelining",
    "proxy_cold": "Proxy, cold cache",
    "proxy_warm": "Proxy, warm (304)",
    "proxy_after_update": "Proxy, after update",
    "proxy_fresh": "Proxy, fresh hit",
}

# reference palette (dataviz skill), light mode
INK, INK2, GRID, SURFACE = "#0b0b0b", "#52514e", "#e4e3df", "#fcfcfb"
S1, S2, S3 = "#2a78d6", "#eb6834", "#1baf7a"


def model_rtts(scenario, n):
    return {"nonpersistent": 2 * (n + 1), "persistent": n + 2, "pipelined": 3,
            "proxy_cold": n + 2, "proxy_warm": n + 2, "proxy_after_update": n + 2,
            "proxy_fresh": 0}.get(scenario)


def stats(vals):
    vals = [v for v in vals if v is not None]
    if not vals:
        return None
    return {"mean": statistics.mean(vals), "sd": statistics.stdev(vals) if len(vals) > 1 else 0.0,
            "min": min(vals), "max": max(vals), "n": len(vals)}


def fmt(s, digits=1):
    if s is None:
        return "-"
    return f"{s['mean']:.{digits}f} ± {s['sd']:.{digits}f}"


def load_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return [json.loads(l) for l in f if l.strip()]


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    p = argparse.ArgumentParser()
    p.add_argument("--results", default=os.path.join(here, "..", "results"))
    a = p.parse_args()
    R = a.results
    raw = load_jsonl(os.path.join(R, "raw.jsonl"))
    bench = load_jsonl(os.path.join(R, "bench.jsonl"))
    if not raw:
        raise SystemExit(f"no data in {R}/raw.jsonl - run scripts/run_experiments.py first")

    groups = defaultdict(list)
    for r in raw:
        groups[(r["rtt_ms"], r["scenario"])].append(r)
    rtts = sorted({k[0] for k in groups})

    rows = []
    for rtt in rtts:
        for sc in ORDER:
            g = groups.get((rtt, sc))
            if not g:
                continue
            n = g[0]["objects"]
            rtt_meas = stats([r.get("rtt_measured_ms") for r in g])
            m = model_rtts(sc, n)
            model_ms = m * rtt_meas["mean"] if (m is not None and rtt_meas) else None
            plt_s = stats([r["page_load_ms"] for r in g])
            row = {
                "rtt_set_ms": rtt, "scenario": sc, "runs": len(g), "objects": n,
                "rtt_measured_ms": round(rtt_meas["mean"], 2) if rtt_meas else None,
                "plt_mean_ms": round(plt_s["mean"], 1), "plt_sd_ms": round(plt_s["sd"], 1),
                "plt_min_ms": round(plt_s["min"], 1), "plt_max_ms": round(plt_s["max"], 1),
                "model_rtts": m, "model_ms": round(model_ms, 1) if model_ms is not None else None,
                "tcp_conn_client": stats([r["tcp_connections"] for r in g])["mean"],
                "bytes_received": round(stats([r["bytes_received"] for r in g])["mean"]),
            }
            if sc.startswith("proxy"):
                for k in ("cache_hit_ratio", "bytes_saved_by_304", "bytes_saved_by_fresh",
                          "bytes_from_origin", "origin_requests", "origin_connections"):
                    s = stats([r.get(f"proxy_{k}") for r in g])
                    row[k] = round(s["mean"], 4) if s else None
            rows.append(row)

    os.makedirs(os.path.join(R, "plots"), exist_ok=True)
    fields = sorted({k for r in rows for k in r}, key=lambda k: list(rows[0]).index(k)
                    if k in rows[0] else 99)
    with open(os.path.join(R, "summary.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)

    # ---------------------------------------------------------------- markdown
    md = ["# Experiment results", "",
          f"Runs per condition: {max(r['runs'] for r in rows)}. Values are mean ± standard deviation "
          "(range in brackets). Model = textbook RTT count × measured RTT (transmission time ignored).", ""]
    md += ["## Table 1 - Page load time and connections", "",
           "| RTT set | RTT measured | Mode | Page load time (ms) | Range (ms) | Model (ms) | "
           "Measured / model | TCP conns (client) |",
           "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        ratio = (f"{r['plt_mean_ms'] / r['model_ms']:.2f}" if r["model_ms"] else "-")
        md.append(f"| {r['rtt_set_ms']} ms | {r['rtt_measured_ms']} ms | {LABEL[r['scenario']]} | "
                  f"{r['plt_mean_ms']} ± {r['plt_sd_ms']} | [{r['plt_min_ms']}, {r['plt_max_ms']}] | "
                  f"{r['model_ms'] if r['model_ms'] is not None else '-'} ({r['model_rtts']} RTT) | "
                  f"{ratio} | {r['tcp_conn_client']:.0f} |")

    md += ["", "## Table 2 - Speed-up relative to non-persistent", "",
           "| RTT set | Persistent | Pipelined | Proxy warm (304) | Proxy fresh |", "|---|---|---|---|---|"]
    for rtt in rtts:
        base = next((r for r in rows if r["rtt_set_ms"] == rtt and r["scenario"] == "nonpersistent"), None)
        if not base:
            continue
        cells = []
        for sc in ("persistent", "pipelined", "proxy_warm", "proxy_fresh"):
            r = next((x for x in rows if x["rtt_set_ms"] == rtt and x["scenario"] == sc), None)
            cells.append(f"{base['plt_mean_ms'] / r['plt_mean_ms']:.2f}×" if r and r["plt_mean_ms"] else "-")
        md.append(f"| {rtt} ms | " + " | ".join(cells) + " |")

    md += ["", "## Table 3 - Caching proxy", "",
           "| RTT set | Scenario | Hit ratio | Bytes from server | Bytes saved by 304 | "
           "Bytes saved (fresh) | Requests to server | New TCP conns to server |",
           "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        if r["scenario"].startswith("proxy"):
            md.append(f"| {r['rtt_set_ms']} ms | {LABEL[r['scenario']]} | {r['cache_hit_ratio']:.2f} | "
                      f"{r['bytes_from_origin']:,.0f} | {r['bytes_saved_by_304']:,.0f} | "
                      f"{r['bytes_saved_by_fresh']:,.0f} | {r['origin_requests']:.0f} | "
                      f"{r['origin_connections']:.0f} |")

    brows = []
    if bench:
        bg = defaultdict(list)
        for b in bench:
            bg[(b["rtt_ms"], b["scenario"])].append(b)
        md += ["", "## Table 4 - Requests per second "
               f"({bench[0]['concurrency']} concurrent clients, {bench[0]['duration_s']:.0f} s per run)", "",
               "| RTT set | Mode | Requests/s | p50 latency (ms) | p95 latency (ms) | TCP conns |",
               "|---|---|---|---|---|---|"]
        for rtt in sorted({k[0] for k in bg}):
            for sc in ("nonpersistent", "persistent", "proxy_persistent"):
                g = bg.get((rtt, sc))
                if not g:
                    continue
                rps = stats([x["req_per_s"] for x in g])
                brows.append((rtt, sc, rps))
                md.append(f"| {rtt} ms | {sc} | {fmt(rps)} | {fmt(stats([x['latency_ms_p50'] for x in g]))} | "
                          f"{fmt(stats([x['latency_ms_p95'] for x in g]))} | "
                          f"{stats([x['tcp_connections'] for x in g])['mean']:.0f} |")

    with open(os.path.join(R, "results_table.md"), "w") as f:
        f.write("\n".join(md) + "\n")
    print("\n".join(md))

    plot(rows, brows, rtts, os.path.join(R, "plots"))
    print(f"\nwrote {R}/results_table.md, {R}/summary.csv, {R}/plots/")


def plot(rows, brows, rtts, outdir):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("matplotlib not installed - skipping plots (pip install matplotlib)")
        return

    plt.rcParams.update({"font.size": 10, "axes.edgecolor": INK2, "axes.labelcolor": INK,
                         "xtick.color": INK2, "ytick.color": INK2, "text.color": INK,
                         "axes.spines.top": False, "axes.spines.right": False,
                         "figure.facecolor": SURFACE, "axes.facecolor": SURFACE})

    def get(sc, rtt):
        return next((r for r in rows if r["scenario"] == sc and r["rtt_set_ms"] == rtt), None)

    def grouped(ax, series, title, ylabel, model=True):
        width = 0.8 / len(series)
        xs = range(len(rtts))
        for i, (sc, color) in enumerate(series):
            vals, errs, models = [], [], []
            for rtt in rtts:
                r = get(sc, rtt)
                vals.append(r["plt_mean_ms"] if r else 0)
                errs.append(r["plt_sd_ms"] if r else 0)
                models.append(r["model_ms"] if r else None)
            pos = [x - 0.4 + width * (i + 0.5) for x in xs]
            ax.bar(pos, vals, width * 0.92, color=color, yerr=errs, capsize=3,
                   error_kw={"ecolor": INK2, "lw": 1}, label=LABEL[sc], zorder=2)
            if model:
                mx = [p for p, m in zip(pos, models) if m]
                my = [m for m in models if m]
                ax.scatter(mx, my, marker="_", s=260, color=INK, linewidths=2, zorder=3,
                           label="Textbook model" if i == 0 else None)
        ax.set_xticks(list(xs))
        ax.set_xticklabels([f"{r} ms" for r in rtts])
        ax.set_xlabel("RTT on the R1-R2 link")
        ax.set_ylabel(ylabel)
        ax.set_title(title, loc="left", fontsize=11)
        ax.yaxis.grid(True, color=GRID, lw=0.8, zorder=0)
        ax.legend(frameon=False, fontsize=9)

    fig, ax = plt.subplots(figsize=(7.5, 4.2))
    grouped(ax, [("nonpersistent", S1), ("persistent", S2), ("pipelined", S3)],
            "Page load time, 20-object page (mean ± sd, 3 runs)", "Page load time (ms)")
    fig.tight_layout()
    fig.savefig(os.path.join(outdir, "load_time_connection_modes.png"), dpi=160)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(7.5, 4.2))
    grouped(ax, [("proxy_cold", S1), ("proxy_warm", S2), ("proxy_fresh", S3)],
            "Page load time through the caching proxy", "Page load time (ms)", model=False)
    base = [get("persistent", r)["plt_mean_ms"] if get("persistent", r) else None for r in rtts]
    for i, b in enumerate(base):
        if b:
            ax.hlines(b, i - 0.42, i + 0.42, colors=INK2, linestyles="dashed", lw=1.2, zorder=3,
                      label="Direct, persistent" if i == 0 else None)
    ax.legend(frameon=False, fontsize=9)
    fig.tight_layout()
    fig.savefig(os.path.join(outdir, "load_time_proxy.png"), dpi=160)
    plt.close(fig)

    # bytes the proxy pulled from the server per page, by scenario (one RTT is enough: bytes don't depend on RTT)
    rtt0 = rtts[0]
    scs = [s for s in ("proxy_cold", "proxy_warm", "proxy_after_update", "proxy_fresh") if get(s, rtt0)]
    if scs:
        fig, ax = plt.subplots(figsize=(7.5, 3.6))
        vals = [get(s, rtt0)["bytes_from_origin"] / 1024 for s in scs]
        ax.barh([LABEL[s] for s in scs], vals, color=S1, height=0.55, zorder=2)
        for y, v in enumerate(vals):
            ax.text(v + max(vals) * 0.01, y, f"{v:.1f} KB", va="center", fontsize=9, color=INK)
        ax.invert_yaxis()
        ax.set_xlabel("Body bytes sent by the server for one page load (KB)")
        ax.set_title("Bytes crossing the slow link per page load", loc="left", fontsize=11)
        ax.xaxis.grid(True, color=GRID, lw=0.8, zorder=0)
        fig.tight_layout()
        fig.savefig(os.path.join(outdir, "bytes_from_server.png"), dpi=160)
        plt.close(fig)

    if brows:
        fig, ax = plt.subplots(figsize=(7.5, 4.0))
        names = {"nonpersistent": "Non-persistent", "persistent": "Persistent",
                 "proxy_persistent": "Persistent via proxy"}
        for sc, color in (("nonpersistent", S1), ("persistent", S2), ("proxy_persistent", S3)):
            pts = [(r, s) for (r, c, s) in brows if c == sc]
            if not pts:
                continue
            ax.errorbar([str(r) + " ms" for r, _ in pts], [s["mean"] for _, s in pts],
                        yerr=[s["sd"] for _, s in pts], color=color, lw=2, marker="o", ms=7,
                        capsize=3, label=names[sc])
        ax.set_yscale("log")
        ax.set_xlabel("RTT on the R1-R2 link")
        ax.set_ylabel("Requests per second (log scale)")
        ax.set_title("Throughput of the server (mean ± sd, 3 runs)", loc="left", fontsize=11)
        ax.yaxis.grid(True, color=GRID, lw=0.8, which="both")
        ax.legend(frameon=False, fontsize=9)
        fig.tight_layout()
        fig.savefig(os.path.join(outdir, "requests_per_second.png"), dpi=160)
        plt.close(fig)


if __name__ == "__main__":
    main()

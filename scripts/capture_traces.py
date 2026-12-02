#!/usr/bin/env python3
"""
capture_traces.py - record one .pcapng trace per key protocol exchange.

Each trace is captured with dumpcap (pcapng) inside the right namespace while
a scripted exchange runs. Default RTT is 100 ms so handshakes and round trips
are easy to see on Wireshark's time axis.

  01_nonpersistent_http10.pcapng       client eth0: 21 TCP handshakes + FINs, HTTP/1.0
  02_persistent_keepalive.pcapng       client eth0: 1 handshake, 21 requests on it
  03_pipelined.pcapng                  client eth0: 20 requests in one burst
  04_proxy_cold_miss.pcapng            proxy eth0: client->proxy and proxy->server, all 200
  05_proxy_warm_304.pcapng             proxy eth0: conditional GETs answered 304 Not Modified
  06_proxy_after_update_304_200.pcapng proxy eth0: 304 for unchanged, 200 for 5 changed objects
  07_methods_status_codes.pcapng       client eth0: GET 200, HEAD, POST, 301, 404, 405, 304
  08_traceroute_icmp.pcapng            client eth0: UDP probes + ICMP Time Exceeded per hop
  09_proxy_fresh_hit.pcapng            proxy eth0: max-age cache, no packets to the server

Usage: sudo python3 scripts/capture_traces.py [--rtt 100]
Then open captures/*.pcapng in Wireshark and follow docs/WIRESHARK_GUIDE.md.
"""

import argparse
import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from run_experiments import (ROOT, SRC, WWW, PY, SERVER, PROXY, PAGE, Services, ns,  # noqa: E402
                             proxy_ctl, sh)

CAP = os.path.join(ROOT, "captures")
HTTP_FILTER = "tcp port 8080 or tcp port 8888"


class Capture:
    def __init__(self, name, namespace, bpf):
        self.path = os.path.join(CAP, name)
        if os.path.exists(self.path):
            os.remove(self.path)
        tool = shutil.which("dumpcap")
        if tool:
            cmd = ["ip", "netns", "exec", namespace, tool, "-q", "-i", "eth0", "-f", bpf, "-w", self.path]
            self.convert = False
        else:   # fallback: tcpdump writes pcap; converted with editcap if available
            cmd = ["ip", "netns", "exec", namespace, "tcpdump", "-U", "-q", "-i", "eth0", "-w",
                   self.path + ".pcap", bpf]
            self.convert = True
        self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1.5)

    def stop(self):
        time.sleep(0.8)
        self.proc.terminate()
        self.proc.wait(timeout=5)
        if self.convert:
            if shutil.which("editcap"):
                sh(f"editcap -F pcapng {self.path}.pcap {self.path}")
                os.remove(self.path + ".pcap")
            else:
                self.path += ".pcap"
        print(f"  saved {os.path.relpath(self.path, ROOT)}")


def loader(mode):
    extra = f"--proxy {PROXY}" if mode == "proxy" else ""
    return ns("client", f"{PY} {SRC}/loader.py --url {PAGE} --mode {mode} {extra}").splitlines()[0]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--rtt", type=int, default=100)
    p.add_argument("--no-netem", action="store_true")
    a = p.parse_args()
    if os.geteuid() != 0:
        sys.exit("run with sudo")
    os.makedirs(CAP, exist_ok=True)
    logdir = os.path.join(ROOT, "results", "logs")
    os.makedirs(logdir, exist_ok=True)
    if not a.no_netem:
        sh(f"bash {ROOT}/scripts/netem.sh set {a.rtt}")

    sh(f"{PY} {SRC}/make_site.py --out {WWW}")
    svc = Services(logdir)
    curl = "curl -s --noproxy '*' -o /dev/null -w '%{http_code}\\n'"
    try:
        svc.start(max_age=0)

        for name, mode in (("01_nonpersistent_http10.pcapng", "nonpersistent"),
                           ("02_persistent_keepalive.pcapng", "persistent"),
                           ("03_pipelined.pcapng", "pipelined")):
            c = Capture(name, "client", HTTP_FILTER)
            loader(mode)
            c.stop()

        proxy_ctl("reset")
        c = Capture("04_proxy_cold_miss.pcapng", "proxy", HTTP_FILTER)
        loader("proxy")
        c.stop()

        c = Capture("05_proxy_warm_304.pcapng", "proxy", HTTP_FILTER)
        loader("proxy")
        c.stop()

        time.sleep(1.1)
        print("  " + sh(f"{PY} {SRC}/make_site.py --out {WWW} --touch 5").strip())
        c = Capture("06_proxy_after_update_304_200.pcapng", "proxy", HTTP_FILTER)
        loader("proxy")
        c.stop()

        c = Capture("07_methods_status_codes.pcapng", "client", HTTP_FILTER)
        base = f"http://{SERVER}"
        ns("client", f"{curl} {base}/index.html")                               # 200
        ns("client", f"{curl} -I {base}/index.html")                            # HEAD 200
        ns("client", f"{curl} -X POST -d 'name=Hafsa&roll=24K-0846' {base}/submit")  # POST 200
        ns("client", f"{curl} {base}/old-index.html")                           # 301
        ns("client", f"{curl} {base}/does-not-exist.html")                      # 404
        ns("client", f"{curl} -X POST -d 'x=1' {base}/index.html")              # 405
        lm = ns("client", f"curl -s --noproxy '*' -I {base}/index.html | grep -i '^last-modified' "
                          "| cut -d' ' -f2- | tr -d '\\r'").strip()
        ns("client", f"{curl} -H 'If-Modified-Since: {lm}' {base}/index.html")  # 304
        c.stop()

        c = Capture("08_traceroute_icmp.pcapng", "client", "icmp or udp")
        ns("client", "traceroute -n -q 1 -w 2 10.0.3.10", check=False)
        c.stop()

        # fresh-cache contrast: server allows caching for 300 s
        sh(f"{PY} {SRC}/make_site.py --out {WWW}")
        svc.start(max_age=300)
        proxy_ctl("reset")
        loader("proxy")               # prime
        c = Capture("09_proxy_fresh_hit.pcapng", "proxy", HTTP_FILTER)
        loader("proxy")
        c.stop()
    finally:
        svc.stop()
        sh(f"{PY} {SRC}/make_site.py --out {WWW}")
        if not a.no_netem:
            sh(f"bash {ROOT}/scripts/netem.sh clear", check=False)
    print("\nOpen the traces in Wireshark; annotation steps are in docs/WIRESHARK_GUIDE.md")


if __name__ == "__main__":
    main()

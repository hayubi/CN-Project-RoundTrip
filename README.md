# Round Trip

An HTTP/1.1 web server and caching proxy built from raw Python sockets, tested on a small routed network to see how persistent connections and conditional GET change page load time.

Computer Networks (CS3001) course project, Fall 2026.
By **Hafsa Ayubi** and **Manahil Abbas**.

![Network diagram](docs/architecture.png)

## What this project does

Our textbook gives a simple model for how long a web page takes to load. It counts round trips (RTT): 42 for HTTP/1.0, 22 for HTTP/1.1 with one reused connection, and 3 with pipelining, for a page with one HTML file and 20 images. We built everything needed to test this on a real network:

- **Web server** (`src/server.py`): GET, HEAD and POST, status codes 200, 301, 304, 404 and 405, Content-Length, keep-alive, conditional GET (If-Modified-Since and If-None-Match) and a thread pool.
- **Caching proxy** (`src/proxy.py`): keeps a copy of every reply and checks it with the server before reusing it. The `X-Cache` header shows MISS, HIT, REVALIDATED (304) or UPDATED (200).
- **Test client** (`src/loader.py`): loads the page like a browser in four modes (non persistent, persistent, pipelined, through the proxy) and reports the load time and the number of TCP connections.
- **Routed network**: five Linux network namespaces (client, proxy, server and two routers) across four subnets with static routes. tc netem adds 20, 100 or 200 ms of RTT on the link between the routers.

No HTTP libraries are used. Every request and response is built and parsed in `src/httpcommon.py`.

## Results

Every case ran 3 times at each delay. Page load time in milliseconds (mean):

| Case | 20 ms | 100 ms | 200 ms | TCP connections |
|---|---|---|---|---|
| HTTP/1.0, non persistent | 965 | 4,340 | 8,534 | 21 |
| HTTP/1.1, persistent | 512 | 2,320 | 4,478 | 1 |
| HTTP/1.1, pipelining | 164 | 725 | 1,442 | 1 |
| Proxy, repeat visit (304) | 536 | 2,319 | 4,498 | 1 |
| Proxy, fresh hit (max-age) | 26 | 25 | 27 | 1 |

- Persistent connections were 1.87 to 1.91 times faster than HTTP/1.0. The textbook model predicts 1.91.
- Non persistent and persistent times stayed within 1 to 9 percent of the model.
- Pipelining was 5.9 times faster than HTTP/1.0, but about 2.4 times slower than the model, because TCP slow start needs several round trips to send 188 KB of images.
- On a repeat visit, conditional GET saved all 191,931 bytes of the page, but no time, because every check still costs one round trip.
- After 5 images changed, the cache hit ratio was 0.76 (16 of 21).
- A fresh cache hit loaded the page in about 25 ms at every delay.
- Compared with Nginx, our server was just as fast whenever there was network delay. With no delay, Nginx handled 1.8 times more requests per second.

The full report is in [`docs/CN_Project_Report.pdf`](docs/CN_Project_Report.pdf) and the slides are in [`docs/Round_Trip_slides.pdf`](docs/Round_Trip_slides.pdf).

## Repository layout

```
src/
  httpcommon.py       shared HTTP parsing and headers
  server.py           web server
  proxy.py            caching proxy
  loader.py           browser-like test client
  bench.py            requests per second benchmark
  make_site.py        creates the test site (index.html and 20 images)
scripts/
  topology.sh         builds or removes the network (up, down, status)
  netem.sh            sets or clears the delay on the router link
  show_routing.sh     routing tables, traceroute and ping
  run_experiments.py  all experiments (3 delays, 7 cases, 3 runs)
  capture_traces.py   records the Wireshark traces
  demo.sh             step by step live demo
  compare_nginx.sh    same tests against Nginx
analysis/
  analyze.py          tables and graphs from the results
  compare_nginx.py    Nginx table and graph
results/              raw data, tables and graphs
captures/             9 Wireshark traces (.pcapng)
evidence/             routing tables and traceroute output
docs/                 network diagram, report and slides
www/                  the test site
```

## Addressing plan

| Subnet | Network | Devices |
|---|---|---|
| LAN A | 10.0.1.0/24 | client 10.0.1.10, R1 10.0.1.1 |
| LAN B | 10.0.2.0/24 | proxy 10.0.2.10 (port 8888), R1 10.0.2.1 |
| LAN C | 10.0.3.0/24 | server 10.0.3.10 (port 8080), R2 10.0.3.1 |
| Router link | 10.0.12.0/30 | R1 10.0.12.1, R2 10.0.12.2 (delay added here) |

R1 reaches 10.0.3.0/24 through 10.0.12.2. R2 reaches 10.0.1.0/24 and 10.0.2.0/24 through 10.0.12.1.

## How to run

Tested on Ubuntu 24.04 in VirtualBox. Run all commands from the repository folder.

**Install**

```bash
sudo apt update
sudo apt install -y python3 python3-matplotlib iproute2 iputils-ping traceroute tcpdump tshark wireshark curl ethtool
chmod +x scripts/*.sh scripts/*.py src/*.py
```

**Live demo**

```bash
sudo ./scripts/topology.sh up
sudo ./scripts/demo.sh 100
```

The demo runs 12 steps (press Enter between them): routing tables and traceroute, the 100 ms delay, non persistent, persistent and pipelined page loads, the proxy with an empty cache, a 304 visit and an update, proxy statistics, and the HTTP methods and status codes.

**Full experiments** (about 15 minutes)

```bash
sudo python3 scripts/run_experiments.py
python3 analysis/analyze.py
```

**Packet captures**

```bash
sudo python3 scripts/capture_traces.py --rtt 100
```

**Nginx comparison**

```bash
sudo apt install -y nginx
sudo ./scripts/compare_nginx.sh
python3 analysis/compare_nginx.py
```

**Remove the network**

```bash
sudo ./scripts/topology.sh down
```

## More details

### Running the server and proxy by hand

```bash
sudo ./scripts/topology.sh up
sudo ./scripts/netem.sh set 100
python3 src/make_site.py
sudo ip netns exec server python3 src/server.py --host 10.0.3.10 --port 8080 --root www
sudo ip netns exec proxy  python3 src/proxy.py  --host 10.0.2.10 --port 8888 --default-origin 10.0.3.10:8080
```

Then, from another terminal, load the page from the client in each mode:

```bash
C="sudo ip netns exec client"
$C python3 src/loader.py --url http://10.0.3.10:8080/index.html --mode nonpersistent
$C python3 src/loader.py --url http://10.0.3.10:8080/index.html --mode persistent
$C python3 src/loader.py --url http://10.0.3.10:8080/index.html --mode pipelined
$C python3 src/loader.py --url http://10.0.3.10:8080/index.html --mode proxy --proxy 10.0.2.10:8888
$C curl --noproxy '*' -x http://10.0.2.10:8888 -D - -o /dev/null http://10.0.3.10:8080/images/img01.png
```

The proxy also answers a few control URLs, for example `curl --noproxy '*' http://10.0.2.10:8888/__proxy/stats`.

| URL | What it does |
|---|---|
| `/__proxy/stats` | Hit ratio, bytes saved by 304 and other counters |
| `/__proxy/reset` | Empties the cache and resets the counters |
| `/__proxy/flush` | Empties the cache only |
| `/__proxy/resetstats` | Resets the counters only |
| `/__proxy/cache` | Lists what is in the cache |

The server has `/__stats`, which shows the TCP connections accepted and the requests served.

### The seven test cases

`scripts/run_experiments.py` runs every case at each RTT, 3 times.

| Case | What happens |
|---|---|
| nonpersistent | HTTP/1.0, a new TCP connection for every object |
| persistent | HTTP/1.1, one connection, one request at a time |
| pipelined | HTTP/1.1, one connection, all image requests sent together |
| proxy_cold | Through the proxy with an empty cache, so every object is a MISS |
| proxy_warm | Nothing changed, so the server answers 304 for all 21 objects |
| proxy_after_update | 5 images changed on the server, so 16 replies are 304 and 5 are 200 |
| proxy_fresh | The server sends `Cache-Control: max-age=300`, so the proxy does not contact the server |

Useful options:

| Option | Meaning |
|---|---|
| `--rtts 20 100 200` | RTT values to test |
| `--runs 3` | Runs per case |
| `--touch 5` | Images changed before the after update visit |
| `--rate 10mbit` | Adds a bandwidth limit on the router link, which makes the bytes saved by 304 show up as saved time |
| `--bench-duration 5` | Seconds for the requests per second test |
| `--bench-concurrency 10` | Clients in the requests per second test |

### Textbook model

For N = 20 objects. Sending time is ignored, because each image (6 to 12 KB) fits in the first TCP window.

| Mode | RTTs | 20 ms | 100 ms | 200 ms |
|---|---|---|---|---|
| Non persistent | 2(N+1) = 42 | 840 ms | 4.2 s | 8.4 s |
| Persistent | N+2 = 22 | 440 ms | 2.2 s | 4.4 s |
| Pipelined | 3 | 60 ms | 300 ms | 600 ms |
| Proxy with conditional GET | N+2 = 22 | 440 ms | 2.2 s | 4.4 s |
| Proxy fresh hit | about 0 | about 0 | about 0 | about 0 |

`analysis/analyze.py` uses the RTT measured with ping instead of the round numbers above, and reports measured time divided by the model.

### Running on WSL2

Network namespaces work on WSL2, but tc netem must be in the kernel. Check it with:

```bash
sudo ip netns add t && sudo ip netns exec t tc qdisc add dev lo root netem delay 10ms \
  && echo "netem OK"; sudo ip netns del t
```

If it prints `Specified qdisc kind is unknown`, run `wsl --update` in Windows PowerShell, restart WSL with `wsl --shutdown` and try again. If it still fails, use an Ubuntu VM in VirtualBox, as we did.

To open the captures, install Wireshark inside WSL (`sudo apt install wireshark`, works with WSLg), or copy the `captures` folder to Windows with `explorer.exe captures` and open the files in Windows Wireshark.

## Common problems

| Problem | Fix |
|---|---|
| `File exists` when running `topology.sh up` | The network is already up, so you can continue |
| `Address already in use` | An old server or proxy is still running: `sudo pkill -f src/server.py; sudo pkill -f src/proxy.py` |
| Port 8888 traffic not shown as HTTP in Wireshark | Analyze, Decode As, TCP port 8888, HTTP |

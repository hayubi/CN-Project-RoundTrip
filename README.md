# HTTP/1.1 Web Server and Caching Proxy from Sockets

CS3001 Computer Networks, Fall 2026, Project 20

Manahil Abbas (24K-1026) and Hafsa Ayubi (24K-0846)

We built an HTTP/1.1 web server and a caching proxy using only Python sockets, and ran them on a small routed network made with Linux namespaces (two routers, four subnets). We then loaded a web page with 20 images in seven different ways at 20, 100 and 200 ms RTT, three runs each, and compared the results with the textbook RTT model (Kurose and Ross, sections 2.2 and 3.5).

The full report is in `docs/CN_Project_Report.docx`.

## What is in this repository

```
src/
  server.py        HTTP/1.1 web server
  proxy.py         caching proxy with conditional GET
  loader.py        page loader (non persistent, persistent, pipelined, through proxy)
  bench.py         requests per second test
  httpcommon.py    shared HTTP parsing code
  make_site.py     builds the test page in www/ (--touch K changes K images)
scripts/
  topology.sh          builds the network (up, down, status)
  netem.sh             sets delay on the R1 to R2 link (set, clear, show)
  show_routing.sh      routing tables, ping and traceroute, saved to evidence/
  run_experiments.py   runs all the tests
  capture_traces.py    records the Wireshark traces into captures/
  demo.sh              live demo, press Enter between steps
  compare_nginx.sh     runs the same tests against Nginx
analysis/
  analyze.py           tables (mean, standard deviation, range), textbook model and graphs
  compare_nginx.py     Nginx comparison table and graph
www/                   test page: index.html, form.html and 20 images
results/               raw results (JSON lines), tables and graphs
captures/              nine .pcapng traces
evidence/              routing tables and traceroute output
docs/
  architecture.png        network diagram
  architecture.drawio     editable version of the diagram
  CN_Project_Report.docx  technical report
```

## Network

The whole network runs on one machine using five namespaces: client, proxy, server, R1 and R2. They are joined with veth pairs and use static routing. Delay is added with tc netem only on the R1 to R2 link, half of the RTT in each direction. The proxy is on the R1 side, so the client to proxy path is fast and only traffic to the server crosses the slow link.

![Architecture](docs/architecture.png)

| Subnet | Network | Devices |
|---|---|---|
| LAN A | 10.0.1.0/24 | client eth0 10.0.1.10, R1 eth0 10.0.1.1 |
| LAN B | 10.0.2.0/24 | proxy eth0 10.0.2.10 (TCP 8888), R1 eth1 10.0.2.1 |
| LAN C | 10.0.3.0/24 | server eth0 10.0.3.10 (TCP 8080), R2 eth1 10.0.3.1 |
| R1 to R2 | 10.0.12.0/30 | R1 eth2 10.0.12.1, R2 eth0 10.0.12.2 (netem delay here) |

## Requirements

Ubuntu 22.04 or 24.04 (native, VirtualBox VM or WSL2) with Python 3.

```
sudo apt update
sudo apt install -y python3 python3-matplotlib iproute2 iputils-ping traceroute tcpdump tshark wireshark curl apache2-utils ethtool unzip git
```

Nginx is only needed for the comparison:

```
sudo apt install -y nginx
```

To check that netem works (it should print netem OK):

```
sudo ip netns add t && sudo ip netns exec t tc qdisc add dev lo root netem delay 10ms && echo "netem OK"; sudo ip netns del t
```

## How to run

Run all commands from inside the project folder.

1. Get the code

```
git clone https://github.com/<your-username>/http-cache-lab.git
cd http-cache-lab
chmod +x scripts/*.sh scripts/*.py src/*.py
```

2. Build the network and test it

```
sudo ./scripts/topology.sh up
sudo ip netns exec client ping -c 3 10.0.3.10
```

You should get 3 replies with ttl=62, because the packets pass through two routers. If topology.sh says "File exists", the network is already up.

3. Routing tables and traceroute

```
sudo ./scripts/netem.sh set 100
sudo ./scripts/show_routing.sh
sudo ./scripts/netem.sh clear
```

The output is saved in `evidence/routing_and_traceroute.txt`.

4. Run all experiments and make the tables and graphs (about 15 minutes)

```
sudo python3 scripts/run_experiments.py
python3 analysis/analyze.py
```

The tables go to `results/results_table.md` and the graphs to `results/plots/`.

5. Record the packet captures

```
sudo python3 scripts/capture_traces.py --rtt 100
```

6. Nginx comparison (about 10 minutes)

```
sudo ./scripts/compare_nginx.sh
python3 analysis/compare_nginx.py
```

7. Live demo

```
sudo ./scripts/demo.sh 100
```

The demo has 12 steps: routing, delay, starting the server and proxy, the three connection modes, the proxy with an empty cache, a second visit with 304 replies, a visit after 5 images change, proxy statistics, methods and status codes, and cleanup.

8. Remove the network

```
sudo ./scripts/topology.sh down
```

The network does not survive a restart, so run step 2 again after rebooting.

## Server and proxy

The server supports GET, HEAD and POST (POST at /submit). It returns 200, 301 (from /old-index.html to /index.html), 304 and 404, plus error codes like 400, 405 and 505. Every file is sent with Content-Length, Last-Modified and an ETag, and the server answers If-Modified-Since and If-None-Match with 304. Connections use keep alive with a 15 second idle timeout and up to 1000 requests per connection. Each connection is handled by a thread pool with 64 workers. By default the server sends Cache-Control no-cache.

The proxy takes the full URL from the client, forwards the short form to the server and adds a Via header. Every reply gets an X-Cache header:

| X-Cache | Meaning |
|---|---|
| MISS | not in cache, fetched from the server and saved |
| REVALIDATED | checked with conditional GET, server said 304, saved copy sent |
| UPDATED | checked with conditional GET, server sent a new 200, copy replaced |
| HIT | still fresh (max-age), sent without asking the server |

POST requests go straight through without caching. The cache holds up to 64 MB, and the proxy shows its counters (hits, requests to server, bytes saved by 304) at /__proxy/stats.

## Experiments

The test page is index.html (3,229 bytes) and 20 PNG images of 6 to 12 KB, 191,931 bytes in total. Every case was run at 20, 100 and 200 ms RTT, three times each.

1. Non persistent, HTTP/1.0 with a new TCP connection for each object
2. Persistent, HTTP/1.1 with one connection and one request at a time
3. Pipelined, all 20 image requests sent together on one connection
4. Proxy with an empty cache
5. Proxy with a warm cache, every object checked with conditional GET
6. Proxy after 5 of the 20 images were replaced
7. Proxy fresh hit, with the server sending Cache-Control max-age=300

Throughput was measured with 10 clients for 5 seconds per run.

## Results

1. Persistent connections were 1.87 to 1.91 times faster than non persistent, matching the textbook value of 1.91 (42 RTT against 22 RTT).
2. Pipelining was about 5.9 times faster than non persistent, but took about 7 RTT instead of 3 because of TCP slow start.
3. With a warm cache, the 304 replies saved all 191,931 bytes of the page, but the page was not faster because every 304 still needs one round trip on the slow link.
4. After 5 images changed, the hit ratio was 0.76 (16 of 21) and about 75 percent of the bytes were still saved.
5. Fresh hits loaded the whole page in 25 to 27 ms at every RTT, because the proxy did not contact the server at all.
6. Persistent connections doubled requests per second, for example 92.6 against 46.6 at 100 ms.
7. Our server and Nginx had the same page load time at 20, 100 and 200 ms. With no delay, Nginx handled 1.80 times more requests per second.

All tables are in the report and in `results/`.

## Packet captures

All traces were recorded at 100 ms RTT.

| File | What it shows |
|---|---|
| 01_nonpersistent_http10 | 21 TCP connections, one per object, Connection close |
| 02_persistent_keepalive | one connection for all 21 objects, keep alive |
| 03_pipelined | all 20 image requests sent in two TCP packets |
| 04_proxy_cold_miss | every object fetched from the server, X-Cache MISS |
| 05_proxy_warm_304 | If-Modified-Since and If-None-Match, 304 Not Modified |
| 06_proxy_after_update_304_200 | 304 for unchanged objects, 200 for the 5 new images |
| 07_methods_status_codes | GET, HEAD, POST, 301, 404, 405 and 304 |
| 08_traceroute_icmp | ICMP Time exceeded from R1 and R2 |
| 09_proxy_fresh_hit | no HTTP traffic to the server, X-Cache HIT |

Useful Wireshark filters:

```
tcp.flags.syn==1 && tcp.flags.ack==0
http
http.response.code==304 || http.request
ip.addr==10.0.3.10 && http
icmp
```

## Limitations

All nodes run on one machine with virtual links, so the times include some Python and virtualization overhead. There was no packet loss and no bandwidth limit. The loader fetches objects one by one, while real browsers open several connections at once. The cache does not support Vary, Expires or guessed freshness.

## AI use

We used Claude, an AI assistant made by Anthropic, to help write the code, the scripts and the first draft of the report. We ran every experiment, took all the packet captures and checked the results ourselves. The full disclosure is in Appendix B of the report.

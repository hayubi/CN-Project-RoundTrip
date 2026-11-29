# Experiment results

Runs per condition: 3. Values are mean ± standard deviation (range in brackets). Model = textbook RTT count × measured RTT (transmission time ignored).

## Table 1 - Page load time and connections

| RTT set | RTT measured | Mode | Page load time (ms) | Range (ms) | Model (ms) | Measured / model | TCP conns (client) |
|---|---|---|---|---|---|---|---|
| 20 ms | 21.34 ms | Non-persistent (HTTP/1.0) | 965.1 ± 4.8 | [959.6, 968.5] | 896.5 (42 RTT) | 1.08 | 21 |
| 20 ms | 21.34 ms | Persistent (keep-alive) | 512.4 ± 5.9 | [507.8, 519.1] | 469.6 (22 RTT) | 1.09 | 1 |
| 20 ms | 21.34 ms | Persistent + pipelining | 163.5 ± 1.1 | [162.9, 164.8] | 64.0 (3 RTT) | 2.55 | 1 |
| 20 ms | 21.34 ms | Proxy, cold cache | 543.2 ± 3.4 | [539.6, 546.3] | 469.6 (22 RTT) | 1.16 | 1 |
| 20 ms | 21.34 ms | Proxy, warm (304) | 536.2 ± 1.3 | [534.8, 537.4] | 469.6 (22 RTT) | 1.14 | 1 |
| 20 ms | 21.34 ms | Proxy, after update | 539.7 ± 11.3 | [529.5, 551.9] | 469.6 (22 RTT) | 1.15 | 1 |
| 20 ms | 21.47 ms | Proxy, fresh hit | 25.8 ± 0.9 | [25.1, 26.8] | 0.0 (0 RTT) | - | 1 |
| 100 ms | 101.73 ms | Non-persistent (HTTP/1.0) | 4339.5 ± 11.5 | [4332.0, 4352.7] | 4272.5 (42 RTT) | 1.02 | 21 |
| 100 ms | 101.73 ms | Persistent (keep-alive) | 2320.3 ± 79.1 | [2270.9, 2411.6] | 2238.0 (22 RTT) | 1.04 | 1 |
| 100 ms | 101.73 ms | Persistent + pipelining | 725.3 ± 1.4 | [724.1, 726.8] | 305.2 (3 RTT) | 2.38 | 1 |
| 100 ms | 101.73 ms | Proxy, cold cache | 2307.2 ± 0.0 | [2307.2, 2307.3] | 2238.0 (22 RTT) | 1.03 | 1 |
| 100 ms | 101.73 ms | Proxy, warm (304) | 2319.1 ± 19.5 | [2306.8, 2341.7] | 2238.0 (22 RTT) | 1.04 | 1 |
| 100 ms | 101.73 ms | Proxy, after update | 2307.5 ± 8.8 | [2299.6, 2317.1] | 2238.0 (22 RTT) | 1.03 | 1 |
| 100 ms | 101.91 ms | Proxy, fresh hit | 24.5 ± 2.1 | [22.1, 26.0] | 0.0 (0 RTT) | - | 1 |
| 200 ms | 201.64 ms | Non-persistent (HTTP/1.0) | 8533.7 ± 8.3 | [8525.9, 8542.4] | 8468.8 (42 RTT) | 1.01 | 21 |
| 200 ms | 201.64 ms | Persistent (keep-alive) | 4478.0 ± 1.9 | [4476.0, 4479.8] | 4436.0 (22 RTT) | 1.01 | 1 |
| 200 ms | 201.64 ms | Persistent + pipelining | 1442.0 ± 17.0 | [1423.7, 1457.3] | 604.9 (3 RTT) | 2.38 | 1 |
| 200 ms | 201.64 ms | Proxy, cold cache | 4503.2 ± 5.3 | [4498.2, 4508.8] | 4436.0 (22 RTT) | 1.02 | 1 |
| 200 ms | 201.64 ms | Proxy, warm (304) | 4497.7 ± 6.3 | [4492.6, 4504.7] | 4436.0 (22 RTT) | 1.01 | 1 |
| 200 ms | 201.64 ms | Proxy, after update | 4498.8 ± 0.7 | [4498.0, 4499.3] | 4436.0 (22 RTT) | 1.01 | 1 |
| 200 ms | 202.03 ms | Proxy, fresh hit | 26.9 ± 1.0 | [26.0, 27.9] | 0.0 (0 RTT) | - | 1 |

## Table 2 - Speed-up relative to non-persistent

| RTT set | Persistent | Pipelined | Proxy warm (304) | Proxy fresh |
|---|---|---|---|---|
| 20 ms | 1.88× | 5.90× | 1.80× | 37.41× |
| 100 ms | 1.87× | 5.98× | 1.87× | 177.12× |
| 200 ms | 1.91× | 5.92× | 1.90× | 317.24× |

## Table 3 - Caching proxy

| RTT set | Scenario | Hit ratio | Bytes from server | Bytes saved by 304 | Bytes saved (fresh) | Requests to server | New TCP conns to server |
|---|---|---|---|---|---|---|---|
| 20 ms | Proxy, cold cache | 0.00 | 191,931 | 0 | 0 | 21 | 1 |
| 20 ms | Proxy, warm (304) | 1.00 | 0 | 191,931 | 0 | 21 | 1 |
| 20 ms | Proxy, after update | 0.76 | 47,628 | 144,303 | 0 | 21 | 1 |
| 20 ms | Proxy, fresh hit | 1.00 | 0 | 0 | 191,931 | 0 | 0 |
| 100 ms | Proxy, cold cache | 0.00 | 191,931 | 0 | 0 | 21 | 1 |
| 100 ms | Proxy, warm (304) | 1.00 | 0 | 191,931 | 0 | 21 | 1 |
| 100 ms | Proxy, after update | 0.76 | 46,767 | 145,164 | 0 | 21 | 1 |
| 100 ms | Proxy, fresh hit | 1.00 | 0 | 0 | 191,931 | 0 | 0 |
| 200 ms | Proxy, cold cache | 0.00 | 191,931 | 0 | 0 | 21 | 1 |
| 200 ms | Proxy, warm (304) | 1.00 | 0 | 191,931 | 0 | 21 | 1 |
| 200 ms | Proxy, after update | 0.76 | 44,270 | 147,661 | 0 | 21 | 1 |
| 200 ms | Proxy, fresh hit | 1.00 | 0 | 0 | 191,931 | 0 | 0 |

## Table 4 - Requests per second (10 concurrent clients, 5 s per run)

| RTT set | Mode | Requests/s | p50 latency (ms) | p95 latency (ms) | TCP conns |
|---|---|---|---|---|---|
| 20 ms | nonpersistent | 136.9 ± 31.7 | 68.3 ± 18.4 | 117.8 ± 35.6 | 692 |
| 20 ms | persistent | 290.3 ± 83.2 | 32.2 ± 7.4 | 58.6 ± 22.0 | 10 |
| 20 ms | proxy_persistent | 238.8 ± 83.2 | 37.8 ± 10.4 | 74.6 ± 26.1 | 10 |
| 100 ms | nonpersistent | 46.6 ± 0.1 | 208.0 ± 0.4 | 216.1 ± 1.2 | 242 |
| 100 ms | persistent | 92.6 ± 0.1 | 104.5 ± 0.2 | 108.8 ± 0.3 | 10 |
| 100 ms | proxy_persistent | 91.8 ± 0.4 | 105.2 ± 0.1 | 110.5 ± 0.9 | 10 |
| 200 ms | nonpersistent | 24.2 ± 0.1 | 408.6 ± 0.6 | 417.9 ± 2.4 | 130 |
| 200 ms | persistent | 46.7 ± 0.0 | 204.1 ± 0.2 | 208.9 ± 0.6 | 10 |
| 200 ms | proxy_persistent | 46.4 ± 0.1 | 205.3 ± 0.1 | 215.5 ± 3.4 | 10 |

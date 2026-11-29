# Optional feature - comparison with Nginx

Same www/ folder, same topology and netem RTT. Our server: Python sockets + thread pool (port 8080). Nginx 1.x (port 8081). Mean ± standard deviation over the runs.

## Table N1 - Page load time (ms), 20-object page

| RTT | Mode | Our server | Nginx | Ours / Nginx |
|---|---|---|---|---|
| 20 ms | nonpersistent | 967.1 ± 6.6 | 958.1 ± 10.0 | 1.01 |
| 20 ms | persistent | 517.3 ± 11.8 | 504.5 ± 0.6 | 1.03 |
| 100 ms | nonpersistent | 4339.5 ± 12.6 | 4310.5 ± 5.5 | 1.01 |
| 100 ms | persistent | 2274.3 ± 3.4 | 2271.0 ± 3.7 | 1.00 |
| 200 ms | nonpersistent | 8541.1 ± 7.9 | 8515.3 ± 10.2 | 1.00 |
| 200 ms | persistent | 4481.5 ± 5.6 | 4465.5 ± 0.5 | 1.00 |

## Table N2 - Requests per second (10 clients, persistent)

| RTT | Our server | Nginx | Nginx / ours |
|---|---|---|---|
| 0 ms (no delay) | 760.1 ± 34.8 | 1368.2 ± 188.0 | 1.80× |
| 20 ms | 389.5 ± 10.5 | 390.3 ± 9.9 | 1.00× |
| 100 ms | 92.8 ± 0.3 | 92.8 ± 0.4 | 1.00× |
| 200 ms | 46.8 ± 0.1 | 46.8 ± 0.0 | 1.00× |

Reading the result: with no added delay the server's own speed (CPU) decides, so the C-based Nginx is faster. With 20-200 ms RTT the network round trips dominate and both servers give nearly the same page load time - the textbook RTT model depends on the protocol (persistent or not), not on how fast the server software is.

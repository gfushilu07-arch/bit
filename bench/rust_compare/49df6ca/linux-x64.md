# SUNB-151 · linux-x64

Linux-6.18.33.2-microsoft-standard-WSL2-x86_64-with-glibc2.35 · 13th Gen Intel(R) Core(TM) i7-13700F · 2026-12-23T09:51:42.421393+00:00

bit lang snapshot-49df6ca (Goose baseline 052dc6ff8d749decc0346ee1bb73dc2772385115, build snapshot-49df6ca, runtime fc8df77b0efe) · rustc 1.94.1 (e408947bf 2026-03-25)

3 次热测，冷构建每组一次。少于 20 对时只用于短程对照。每格按中位数 / P95 展示毫秒数，差值为同轮 bit 减 Rust 的中位数。每项只衡量对应命令和固定输入，JIT 和 Cargo 开发构建分别标明。

## 编译、诊断与首次有效输出

| 工程 | 预设 | 场景 | 操作 | bit ms | Rust ms | 差值 ms |
| --- | --- | --- | --- | ---: | ---: | ---: |
| logq | release | cold | build | 1462.030 / 1462.030 | 1990.196 / 1990.196 | -528.166 |
| logq | release | unchanged | build | 479.023 / 479.024 | 30.508 / 30.727 | +448.296 |
| logq | release | startup | native | 0.620 / 0.636 | 0.495 / 0.526 | +0.121 |
| logq | dev | cold | build | 1205.314 / 1205.314 | 1675.816 / 1675.816 | -470.502 |
| logq | dev | unchanged | build | 247.995 / 258.817 | 31.356 / 32.353 | +216.639 |
| logq | dev | startup | native | 0.681 / 0.761 | 0.635 / 0.702 | +0.017 |
| logq | small | cold | build | 1257.458 / 1257.458 | 1801.353 / 1801.353 | -543.895 |
| logq | small | unchanged | build | 417.353 / 428.459 | 31.523 / 31.835 | +385.518 |
| logq | small | startup | native | 0.658 / 0.674 | 0.555 / 0.625 | +0.103 |
| countd | release | cold | build | 1408.609 / 1408.609 | 199.783 / 199.783 | +1208.826 |
| countd | release | unchanged | build | 414.910 / 425.663 | 30.829 / 31.445 | +384.081 |
| countd | release | startup | native | 1.272 / 1.443 | 1.257 / 1.419 | +0.036 |
| countd | dev | cold | build | 1216.611 / 1216.611 | 210.588 / 210.588 | +1006.023 |
| countd | dev | unchanged | build | 237.329 / 301.038 | 30.618 / 31.205 | +206.711 |
| countd | dev | startup | native | 1.443 / 1.560 | 1.123 / 1.415 | +0.437 |
| countd | small | cold | build | 1180.429 / 1180.429 | 217.197 / 217.197 | +963.232 |
| countd | small | unchanged | build | 378.869 / 400.859 | 30.515 / 30.937 | +348.711 |
| countd | small | startup | native | 1.439 / 1.751 | 0.972 / 1.018 | +0.421 |
| logq | dev | diagnostic | check | 6.164 / 6.406 | 55.361 / 55.812 | -49.197 |
| logq | dev | repair | check | 40.108 / 40.600 | 47.130 / 47.233 | -6.944 |
| logq | JIT / test | repair | test | 86.569 / 88.738 | 146.806 / 158.270 | -58.067 |
| logq | dev | leaf | check | 40.763 / 40.935 | 58.955 / 94.625 | -18.192 |
| logq | dev | leaf | build | 231.284 / 238.601 | 172.553 / 172.975 | +59.954 |
| logq | dev | leaf | native | 0.658 / 0.752 | 0.623 / 0.664 | +0.015 |
| logq | JIT / dev | leaf | run | 45.499 / 45.775 | 173.963 / 177.546 | -128.464 |
| logq | dev | dependency | check | 41.525 / 42.409 | 52.730 / 52.797 | -10.322 |
| logq | dev | dependency | build | 227.740 / 228.572 | 163.407 / 164.545 | +64.333 |
| logq | dev | dependency | native | 0.624 / 0.805 | 0.650 / 0.691 | -0.018 |
| logq | JIT / dev | dependency | run | 45.653 / 45.710 | 167.371 / 193.140 | -121.718 |

## 运行与交付

logq 按行/秒，含启动与文件读取。countd 按请求/秒，含回环客户端，单请求延迟按全部 4 KiB 请求计。CPU 与峰值为原生程序整轮中位数。Linux 峰值由 GNU time 复跑同一负载记录，吞吐和延迟取无包装器的原始轮。

| 工程 | 预设 | 工具 | 吞吐 | 请求 P95 ms | CPU ms | 峰值 MiB | 交付 B | 未改源码时复用整个程序 |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| logq | release | bit | 12923500 | — | 4.188 | 2.08 | 168696 | 0/3 |
| logq | release | rust | 9199389 | — | 7.699 | 1.90 | 595384 | 3/3 |
| logq | dev | bit | 5102459 | — | 19.151 | 2.19 | 225424 | 0/3 |
| logq | dev | rust | 1374266 | — | 72.557 | 2.27 | 6450624 | 3/3 |
| logq | small | bit | 12962942 | — | 4.436 | 1.99 | 64032 | 0/3 |
| logq | small | rust | 7344835 | — | 10.507 | 1.87 | 455328 | 3/3 |
| countd | release | bit | 2864 | 0.511 | 3.064 | 2.03 | 406240 | 0/3 |
| countd | release | rust | 3134 | 0.424 | 2.617 | 2.09 | 511576 | 3/3 |
| countd | dev | bit | 2785 | 0.498 | 3.110 | 2.40 | 482368 | 0/3 |
| countd | dev | rust | 3028 | 0.465 | 2.828 | 2.05 | 4558944 | 3/3 |
| countd | small | bit | 2770 | 0.554 | 2.974 | 2.03 | 306376 | 0/3 |
| countd | small | rust | 2968 | 0.517 | 2.761 | 2.09 | 400168 | 3/3 |

## 本机安装文件

bit 解包目录 49990083，Rust sysroot 1254740026，单位为字节。两边预装内容不同，均不计外部工具和依赖缓存。

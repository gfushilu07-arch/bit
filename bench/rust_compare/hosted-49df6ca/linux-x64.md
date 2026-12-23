# SUNB-151 · linux-x64

Linux-6.8.0-1077-azure-x86_64-with-glibc2.35 · AMD EPYC 9V74 80-Core Processor · 2026-12-23T10:39:12.073087+00:00

bit lang snapshot-49df6ca (Goose baseline 052dc6ff8d749decc0346ee1bb73dc2772385115, build snapshot-49df6ca, runtime fc8df77b0efe) · rustc 1.95.0 (59807616e 2026-04-14)

3 次热测，冷构建每组一次。少于 20 对时只用于短程对照。每格按中位数 / P95 展示毫秒数，差值为同轮 bit 减 Rust 的中位数。每项只衡量对应命令和固定输入，JIT 和 Cargo 开发构建分别标明。

## 编译、诊断与首次有效输出

| 工程 | 预设 | 场景 | 操作 | bit ms | Rust ms | 差值 ms |
| --- | --- | --- | --- | ---: | ---: | ---: |
| logq | release | cold | build | 1931.117 / 1931.117 | 3084.010 / 3084.010 | -1152.894 |
| logq | release | unchanged | build | 585.766 / 624.431 | 56.307 / 58.005 | +532.063 |
| logq | release | startup | native | 1.246 / 1.422 | 0.947 / 0.947 | +0.312 |
| logq | dev | cold | build | 1562.982 / 1562.982 | 2417.059 / 2417.059 | -854.077 |
| logq | dev | unchanged | build | 234.080 / 235.538 | 53.410 / 53.920 | +181.618 |
| logq | dev | startup | native | 1.256 / 1.421 | 1.065 / 1.082 | +0.203 |
| logq | small | cold | build | 1616.241 / 1616.241 | 2712.032 / 2712.032 | -1095.791 |
| logq | small | unchanged | build | 500.510 / 501.057 | 54.662 / 55.938 | +446.395 |
| logq | small | startup | native | 1.183 / 1.189 | 0.918 / 0.936 | +0.265 |
| countd | release | cold | build | 1840.361 / 1840.361 | 256.311 / 256.311 | +1584.051 |
| countd | release | unchanged | build | 515.897 / 818.029 | 53.898 / 55.150 | +462.919 |
| countd | release | startup | native | 1.236 / 1.255 | 1.000 / 1.401 | +0.255 |
| countd | dev | cold | build | 1656.781 / 1656.781 | 271.059 / 271.059 | +1385.723 |
| countd | dev | unchanged | build | 282.457 / 406.910 | 53.226 / 53.480 | +228.977 |
| countd | dev | startup | native | 1.285 / 1.304 | 1.078 / 1.088 | +0.216 |
| countd | small | cold | build | 1569.237 / 1569.237 | 242.344 / 242.344 | +1326.893 |
| countd | small | unchanged | build | 467.475 / 470.127 | 52.277 / 54.338 | +415.789 |
| countd | small | startup | native | 1.228 / 1.289 | 0.972 / 0.991 | +0.272 |
| logq | dev | diagnostic | check | 10.317 / 10.536 | 89.486 / 91.773 | -79.128 |
| logq | dev | repair | check | 51.816 / 51.963 | 79.487 / 81.911 | -27.671 |
| logq | JIT / test | repair | test | 113.744 / 114.383 | 144.114 / 145.389 | -30.370 |
| logq | dev | leaf | check | 51.704 / 55.143 | 104.452 / 105.357 | -49.309 |
| logq | dev | leaf | build | 236.562 / 240.612 | 179.529 / 179.608 | +57.799 |
| logq | dev | leaf | native | 1.229 / 1.274 | 1.118 / 1.181 | +0.111 |
| logq | JIT / dev | leaf | run | 57.798 / 58.677 | 179.105 / 181.033 | -120.428 |
| logq | dev | dependency | check | 50.958 / 57.205 | 90.440 / 93.188 | -36.973 |
| logq | dev | dependency | build | 235.310 / 341.313 | 158.953 / 164.456 | +78.708 |
| logq | dev | dependency | native | 1.207 / 1.361 | 1.063 / 1.069 | +0.138 |
| logq | JIT / dev | dependency | run | 57.639 / 57.653 | 157.618 / 162.498 | -99.980 |

## 运行与交付

logq 按行/秒，含启动与文件读取。countd 按请求/秒，含回环客户端，单请求延迟按全部 4 KiB 请求计。CPU 与峰值为原生程序整轮中位数。Linux 峰值由 GNU time 复跑同一负载记录，吞吐和延迟取无包装器的原始轮。

| 工程 | 预设 | 工具 | 吞吐 | 请求 P95 ms | CPU ms | 峰值 MiB | 交付 B | 未改源码时复用整个程序 |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| logq | release | bit | 7939458 | — | 11.697 | 2.12 | 168696 | 0/3 |
| logq | release | rust | 5697551 | — | 17.263 | 2.00 | 603336 | 3/3 |
| logq | dev | bit | 2064903 | — | 48.059 | 2.25 | 225424 | 0/3 |
| logq | dev | rust | 761267 | — | 130.997 | 2.25 | 6835544 | 3/3 |
| logq | small | bit | 7565274 | — | 12.903 | 2.00 | 64032 | 0/3 |
| logq | small | rust | 4453517 | — | 22.178 | 2.00 | 448656 | 3/3 |
| countd | release | bit | 5969 | 0.281 | 7.225 | 2.00 | 406192 | 0/3 |
| countd | release | rust | 8684 | 0.146 | 5.074 | 2.12 | 522424 | 3/3 |
| countd | dev | bit | 4822 | 0.478 | 8.056 | 2.38 | 482320 | 0/3 |
| countd | dev | rust | 8536 | 0.141 | 5.455 | 2.12 | 4943384 | 3/3 |
| countd | small | bit | 4899 | 0.311 | 7.855 | 2.00 | 306328 | 0/3 |
| countd | small | rust | 8126 | 0.146 | 5.407 | 2.12 | 393264 | 3/3 |

## 本机安装文件

bit 解包目录 49990480，Rust sysroot 612439494，单位为字节。两边预装内容不同，均不计外部工具和依赖缓存。

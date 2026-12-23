# SUNB-151 · macos-arm64

macOS-27.0-arm64-arm-64bit · Apple M1 · 2026-12-23T10:08:10.375730+00:00

bit lang snapshot-49df6ca (Goose baseline 052dc6ff8d749decc0346ee1bb73dc2772385115, build snapshot-49df6ca, runtime fc8df77b0efe) · rustc 1.95.0 (59807616e 2026-04-14)

3 次热测，冷构建每组一次。少于 20 对时只用于短程对照。每格按中位数 / P95 展示毫秒数，差值为同轮 bit 减 Rust 的中位数。每项只衡量对应命令和固定输入，JIT 和 Cargo 开发构建分别标明。

## 编译、诊断与首次有效输出

| 工程 | 预设 | 场景 | 操作 | bit ms | Rust ms | 差值 ms |
| --- | --- | --- | --- | ---: | ---: | ---: |
| logq | release | cold | build | 3626.726 / 3626.726 | 6483.979 / 6483.979 | -2857.253 |
| logq | release | unchanged | build | 488.370 / 772.597 | 100.040 / 106.573 | +390.084 |
| logq | release | startup | native | 4.164 / 5.109 | 5.091 / 5.301 | -0.096 |
| logq | dev | cold | build | 1245.667 / 1245.667 | 3829.311 / 3829.311 | -2583.644 |
| logq | dev | unchanged | build | 227.096 / 257.601 | 107.380 / 107.717 | +125.629 |
| logq | dev | startup | native | 5.415 / 447.063 | 4.764 / 451.641 | -0.680 |
| logq | small | cold | build | 1685.279 / 1685.279 | 5413.977 / 5413.977 | -3728.698 |
| logq | small | unchanged | build | 491.478 / 708.874 | 100.496 / 120.768 | +390.982 |
| logq | small | startup | native | 4.231 / 450.015 | 5.004 / 455.116 | -0.773 |
| countd | release | cold | build | 1255.578 / 1255.578 | 418.591 / 418.591 | +836.987 |
| countd | release | unchanged | build | 395.466 / 540.928 | 84.163 / 100.252 | +311.690 |
| countd | release | startup | native | 4.700 / 4.766 | 6.041 / 8.997 | -1.411 |
| countd | dev | cold | build | 1098.628 / 1098.628 | 1075.239 / 1075.239 | +23.388 |
| countd | dev | unchanged | build | 237.811 / 522.430 | 87.420 / 200.800 | +150.390 |
| countd | dev | startup | native | 5.749 / 445.565 | 7.416 / 450.244 | -2.593 |
| countd | small | cold | build | 2769.299 / 2769.299 | 758.220 / 758.220 | +2011.079 |
| countd | small | unchanged | build | 716.900 / 920.106 | 155.435 / 160.194 | +561.465 |
| countd | small | startup | native | 11.382 / 438.565 | 6.267 / 442.113 | +2.616 |
| logq | dev | diagnostic | check | 27.051 / 74.846 | 209.874 / 474.229 | -187.073 |
| logq | dev | repair | check | 81.611 / 120.185 | 219.907 / 324.737 | -143.675 |
| logq | JIT / test | repair | test | 187.014 / 421.362 | 994.471 / 1042.319 | -684.813 |
| logq | dev | leaf | check | 94.786 / 110.580 | 255.101 / 406.415 | -144.521 |
| logq | dev | leaf | build | 244.306 / 549.667 | 542.267 / 982.427 | -297.961 |
| logq | dev | leaf | native | 436.763 / 438.073 | 455.184 / 463.599 | -19.520 |
| logq | JIT / dev | leaf | run | 68.758 / 118.697 | 1209.746 / 2038.643 | -1091.049 |
| logq | dev | dependency | check | 81.345 / 90.268 | 165.082 / 261.479 | -80.276 |
| logq | dev | dependency | build | 289.992 / 294.214 | 371.338 / 766.268 | -77.124 |
| logq | dev | dependency | native | 440.981 / 455.895 | 448.005 / 555.694 | -7.477 |
| logq | JIT / dev | dependency | run | 83.314 / 106.189 | 877.984 / 1008.747 | -818.373 |

## 运行与交付

logq 按行/秒，含启动与文件读取。countd 按请求/秒，含回环客户端，单请求延迟按全部 4 KiB 请求计。CPU 与峰值为原生程序整轮中位数。

| 工程 | 预设 | 工具 | 吞吐 | 请求 P95 ms | CPU ms | 峰值 MiB | 交付 B | 未改源码时复用整个程序 |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| logq | release | bit | 7353549 | — | 11.428 | 1.91 | 168808 | 0/3 |
| logq | release | rust | 4178644 | — | 21.528 | 1.92 | 573024 | 3/3 |
| logq | dev | bit | 1378757 | — | 67.538 | 1.94 | 219720 | 0/3 |
| logq | dev | rust | 667358 | — | 132.984 | 2.05 | 1023992 | 3/3 |
| logq | small | bit | 7582579 | — | 11.777 | 1.86 | 89176 | 0/3 |
| logq | small | rust | 3699450 | — | 24.216 | 1.91 | 452624 | 3/3 |
| countd | release | bit | 4938 | 0.265 | 7.508 | 2.05 | 318776 | 0/3 |
| countd | release | rust | 4891 | 0.463 | 5.866 | 1.91 | 505648 | 3/3 |
| countd | dev | bit | 1926 | 1.329 | 12.257 | 2.11 | 371592 | 0/3 |
| countd | dev | rust | 5455 | 0.429 | 5.842 | 1.94 | 681336 | 3/3 |
| countd | small | bit | 3325 | 0.638 | 12.866 | 1.94 | 174920 | 0/3 |
| countd | small | rust | 2565 | 0.799 | 7.744 | 1.89 | 396704 | 3/3 |

## 本机安装文件

bit 解包目录 44868295，Rust sysroot 1325292708，单位为字节。两边预装内容不同，均不计外部工具和依赖缓存。

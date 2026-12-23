# SUNB-151 · windows-x64

Windows-11-10.0.26300-SP0 · Intel64 Family 6 Model 183 Stepping 1, GenuineIntel · 2026-12-23T09:52:34.499415+00:00

bit lang snapshot-49df6ca (Goose baseline 052dc6ff8d749decc0346ee1bb73dc2772385115, build snapshot-49df6ca, runtime fc8df77b0efe) · rustc 1.95.0 (59807616e 2026-04-14)

3 次热测，冷构建每组一次。少于 20 对时只用于短程对照。每格按中位数 / P95 展示毫秒数，差值为同轮 bit 减 Rust 的中位数。每项只衡量对应命令和固定输入，JIT 和 Cargo 开发构建分别标明。

## 编译、诊断与首次有效输出

| 工程 | 预设 | 场景 | 操作 | bit ms | Rust ms | 差值 ms |
| --- | --- | --- | --- | ---: | ---: | ---: |
| logq | release | cold | build | 906.487 / 906.487 | 4133.568 / 4133.568 | -3227.081 |
| logq | release | unchanged | build | 595.282 / 754.095 | 159.103 / 299.692 | +454.403 |
| logq | release | startup | native | 3.935 / 28.594 | 5.825 / 12.197 | -0.376 |
| logq | dev | cold | build | 605.503 / 605.503 | 3276.797 / 3276.797 | -2671.293 |
| logq | dev | unchanged | build | 292.383 / 355.804 | 125.245 / 125.858 | +166.525 |
| logq | dev | startup | native | 4.204 / 50.729 | 12.575 / 68.037 | -8.485 |
| logq | small | cold | build | 792.418 / 792.418 | 3309.149 / 3309.149 | -2516.730 |
| logq | small | unchanged | build | 541.445 / 550.450 | 108.109 / 108.785 | +439.501 |
| logq | small | startup | native | 5.528 / 63.263 | 4.364 / 57.943 | +1.164 |
| countd | release | cold | build | 876.834 / 876.834 | 501.165 / 501.165 | +375.669 |
| countd | release | unchanged | build | 664.188 / 749.976 | 102.187 / 151.395 | +562.001 |
| countd | release | startup | native | 10.879 / 12.258 | 6.101 / 7.994 | +4.341 |
| countd | dev | cold | build | 652.673 / 652.673 | 803.444 / 803.444 | -150.772 |
| countd | dev | unchanged | build | 286.970 / 290.746 | 96.557 / 98.907 | +188.063 |
| countd | dev | startup | native | 12.850 / 113.950 | 13.667 / 61.471 | +5.689 |
| countd | small | cold | build | 738.218 / 738.218 | 625.447 / 625.447 | +112.770 |
| countd | small | unchanged | build | 473.519 / 538.361 | 98.062 / 106.112 | +378.842 |
| countd | small | startup | native | 10.413 / 76.027 | 6.513 / 60.386 | +4.261 |
| logq | dev | diagnostic | check | 13.380 / 32.229 | 172.925 / 236.754 | -140.696 |
| logq | dev | repair | check | 57.295 / 185.484 | 155.265 / 164.698 | -96.014 |
| logq | JIT / test | repair | test | 140.243 / 157.298 | 530.944 / 761.139 | -373.646 |
| logq | dev | leaf | check | 56.162 / 56.188 | 170.597 / 174.649 | -114.963 |
| logq | dev | leaf | build | 289.875 / 413.260 | 835.522 / 942.693 | -422.261 |
| logq | dev | leaf | native | 7.470 / 60.582 | 14.049 / 70.502 | -6.934 |
| logq | JIT / dev | leaf | run | 58.244 / 59.958 | 695.753 / 706.709 | -635.795 |
| logq | dev | dependency | check | 58.293 / 60.798 | 163.928 / 166.091 | -105.635 |
| logq | dev | dependency | build | 282.466 / 921.619 | 652.546 / 997.162 | -335.076 |
| logq | dev | dependency | native | 7.063 / 8.521 | 15.204 / 57.400 | -8.445 |
| logq | JIT / dev | dependency | run | 58.694 / 58.723 | 768.097 / 1053.645 | -709.441 |

## 运行与交付

logq 按行/秒，含启动与文件读取。countd 按请求/秒，含回环客户端，单请求延迟按全部 4 KiB 请求计。CPU 与峰值为原生程序整轮中位数。

| 工程 | 预设 | 工具 | 吞吐 | 请求 P95 ms | CPU ms | 峰值 MiB | 交付 B | 未改源码时复用整个程序 |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| logq | release | bit | 7096628 | — | 15.625 | 4.17 | 224256 | 0/3 |
| logq | release | rust | 4225114 | — | 15.625 | 4.04 | 362496 | 3/3 |
| logq | dev | bit | 1776429 | — | 46.875 | 4.20 | 274432 | 0/3 |
| logq | dev | rust | 1001221 | — | 93.750 | 4.13 | 616960 | 3/3 |
| logq | small | bit | 4857080 | — | 15.625 | 4.16 | 221696 | 0/3 |
| logq | small | rust | 3481034 | — | 31.250 | 4.03 | 335872 | 3/3 |
| countd | release | bit | 475 | 15.025 | 15.625 | 6.96 | 373248 | 0/3 |
| countd | release | rust | 308 | 15.541 | 0.000 | 4.96 | 284160 | 3/3 |
| countd | dev | bit | 260 | 15.591 | 15.625 | 7.03 | 429056 | 0/3 |
| countd | dev | rust | 257 | 15.717 | 15.625 | 5.00 | 346624 | 3/3 |
| countd | small | bit | 445 | 15.231 | 15.625 | 6.96 | 354304 | 0/3 |
| countd | small | rust | 260 | 16.035 | 0.000 | 4.95 | 279552 | 3/3 |

## 本机安装文件

bit 解包目录 53638546，Rust sysroot 1390828239，单位为字节。两边预装内容不同，均不计外部工具和依赖缓存。

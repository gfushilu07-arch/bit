# SUNB-151 · macos-x64

macOS-15.8.3-x86_64-i386-64bit · Intel(R) Core(TM) i7-8700B CPU @ 3.20GHz · 2026-12-23T10:44:25.474437+00:00

bit lang snapshot-49df6ca (Goose baseline 052dc6ff8d749decc0346ee1bb73dc2772385115, build snapshot-49df6ca, runtime fc8df77b0efe) · rustc 1.95.0 (59807616e 2026-04-14)

3 次热测，冷构建每组一次。少于 20 对时只用于短程对照。每格按中位数 / P95 展示毫秒数，差值为同轮 bit 减 Rust 的中位数。每项只衡量对应命令和固定输入，JIT 和 Cargo 开发构建分别标明。

## 编译、诊断与首次有效输出

| 工程 | 预设 | 场景 | 操作 | bit ms | Rust ms | 差值 ms |
| --- | --- | --- | --- | ---: | ---: | ---: |
| logq | release | cold | build | 3497.626 / 3497.626 | 19367.472 / 19367.472 | -15869.846 |
| logq | release | unchanged | build | 1395.570 / 1413.132 | 231.555 / 596.441 | +839.177 |
| logq | release | startup | native | 8.555 / 8.773 | 7.943 / 10.680 | -0.145 |
| logq | dev | cold | build | 2736.623 / 2736.623 | 11404.158 / 11404.158 | -8667.535 |
| logq | dev | unchanged | build | 496.714 / 647.444 | 227.899 / 246.963 | +249.750 |
| logq | dev | startup | native | 7.681 / 8.323 | 8.161 / 28.166 | -2.068 |
| logq | small | cold | build | 4587.701 / 4587.701 | 9627.305 / 9627.305 | -5039.604 |
| logq | small | unchanged | build | 1147.684 / 1175.500 | 226.095 / 435.358 | +712.325 |
| logq | small | startup | native | 6.642 / 7.273 | 6.418 / 27.514 | -0.480 |
| countd | release | cold | build | 3844.264 / 3844.264 | 1538.480 / 1538.480 | +2305.784 |
| countd | release | unchanged | build | 747.837 / 754.198 | 197.160 / 229.178 | +518.659 |
| countd | release | startup | native | 7.452 / 8.977 | 5.146 / 6.505 | +2.350 |
| countd | dev | cold | build | 2259.411 / 2259.411 | 1028.226 / 1028.226 | +1231.185 |
| countd | dev | unchanged | build | 378.646 / 510.168 | 184.196 / 184.409 | +205.657 |
| countd | dev | startup | native | 6.047 / 6.434 | 5.608 / 5.626 | +0.702 |
| countd | small | cold | build | 2134.878 / 2134.878 | 616.659 / 616.659 | +1518.219 |
| countd | small | unchanged | build | 627.917 / 628.193 | 173.618 / 176.794 | +451.400 |
| countd | small | startup | native | 5.643 / 5.880 | 4.899 / 5.327 | +0.744 |
| logq | dev | diagnostic | check | 50.947 / 59.188 | 392.700 / 411.587 | -333.512 |
| logq | dev | repair | check | 128.576 / 160.736 | 354.518 / 355.202 | -202.543 |
| logq | JIT / test | repair | test | 323.420 / 345.165 | 561.031 / 583.445 | -260.025 |
| logq | dev | leaf | check | 123.354 / 129.831 | 382.281 / 400.482 | -259.717 |
| logq | dev | leaf | build | 449.508 / 455.067 | 641.608 / 661.117 | -193.377 |
| logq | dev | leaf | native | 7.506 / 7.613 | 6.862 / 7.439 | +0.067 |
| logq | JIT / dev | leaf | run | 135.063 / 140.352 | 676.831 / 686.364 | -536.479 |
| logq | dev | dependency | check | 122.591 / 123.857 | 345.923 / 359.513 | -223.564 |
| logq | dev | dependency | build | 455.969 / 460.713 | 633.290 / 651.102 | -177.321 |
| logq | dev | dependency | native | 7.287 / 7.339 | 7.112 / 7.463 | +0.221 |
| logq | JIT / dev | dependency | run | 132.755 / 133.038 | 650.389 / 668.942 | -517.634 |

## 运行与交付

logq 按行/秒，含启动与文件读取。countd 按请求/秒，含回环客户端，单请求延迟按全部 4 KiB 请求计。CPU 与峰值为原生程序整轮中位数。

| 工程 | 预设 | 工具 | 吞吐 | 请求 P95 ms | CPU ms | 峰值 MiB | 交付 B | 未改源码时复用整个程序 |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| logq | release | bit | 4729293 | — | 18.504 | 0.71 | 147128 | 0/3 |
| logq | release | rust | 1775637 | — | 53.642 | 0.73 | 561152 | 3/3 |
| logq | dev | bit | 1050154 | — | 91.139 | 0.74 | 197496 | 0/3 |
| logq | dev | rust | 411329 | — | 240.068 | 0.86 | 1035312 | 3/3 |
| logq | small | bit | 4829824 | — | 17.937 | 0.69 | 59784 | 0/3 |
| logq | small | rust | 1655883 | — | 57.716 | 0.73 | 437208 | 3/3 |
| countd | release | bit | 1330 | 0.909 | 31.029 | 0.98 | 297528 | 0/3 |
| countd | release | rust | 2690 | 0.657 | 11.269 | 0.78 | 479952 | 3/3 |
| countd | dev | bit | 1844 | 0.661 | 23.328 | 1.03 | 358176 | 0/3 |
| countd | dev | rust | 2549 | 0.442 | 12.356 | 0.83 | 652560 | 3/3 |
| countd | small | bit | 1704 | 0.674 | 23.687 | 0.91 | 145768 | 0/3 |
| countd | small | rust | 2693 | 0.414 | 11.072 | 0.78 | 373040 | 3/3 |

## 本机安装文件

bit 解包目录 46077015，Rust sysroot 641973007，单位为字节。两边预装内容不同，均不计外部工具和依赖缓存。

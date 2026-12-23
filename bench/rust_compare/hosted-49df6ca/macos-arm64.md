# SUNB-151 · macos-arm64

macOS-15.8.3-arm64-arm-64bit · Apple M1 (Virtual) · 2026-12-23T10:44:58.889291+00:00

bit lang snapshot-49df6ca (Goose baseline 052dc6ff8d749decc0346ee1bb73dc2772385115, build snapshot-49df6ca, runtime fc8df77b0efe) · rustc 1.95.0 (59807616e 2026-04-14)

3 次热测，冷构建每组一次。少于 20 对时只用于短程对照。每格按中位数 / P95 展示毫秒数，差值为同轮 bit 减 Rust 的中位数。每项只衡量对应命令和固定输入，JIT 和 Cargo 开发构建分别标明。

## 编译、诊断与首次有效输出

| 工程 | 预设 | 场景 | 操作 | bit ms | Rust ms | 差值 ms |
| --- | --- | --- | --- | ---: | ---: | ---: |
| logq | release | cold | build | 2141.123 / 2141.123 | 10913.826 / 10913.826 | -8772.703 |
| logq | release | unchanged | build | 567.621 / 750.241 | 137.061 / 158.501 | +433.903 |
| logq | release | startup | native | 4.148 / 4.153 | 3.976 / 4.505 | +0.177 |
| logq | dev | cold | build | 1014.268 / 1014.268 | 3208.967 / 3208.967 | -2194.700 |
| logq | dev | unchanged | build | 200.094 / 205.702 | 110.930 / 121.784 | +80.117 |
| logq | dev | startup | native | 3.215 / 3.402 | 4.774 / 5.031 | -1.372 |
| logq | small | cold | build | 1401.661 / 1401.661 | 3397.786 / 3397.786 | -1996.125 |
| logq | small | unchanged | build | 407.461 / 511.169 | 93.699 / 106.661 | +317.546 |
| logq | small | startup | native | 3.135 / 3.317 | 3.254 / 3.567 | -0.243 |
| countd | release | cold | build | 1335.783 / 1335.783 | 394.517 / 394.517 | +941.266 |
| countd | release | unchanged | build | 430.948 / 437.091 | 116.682 / 117.387 | +319.705 |
| countd | release | startup | native | 4.055 / 4.136 | 3.595 / 5.759 | +0.541 |
| countd | dev | cold | build | 1195.293 / 1195.293 | 500.625 / 500.625 | +694.668 |
| countd | dev | unchanged | build | 203.946 / 207.192 | 111.972 / 117.179 | +90.013 |
| countd | dev | startup | native | 3.923 / 4.621 | 4.970 / 5.351 | -0.731 |
| countd | small | cold | build | 1386.388 / 1386.388 | 394.829 / 394.829 | +991.559 |
| countd | small | unchanged | build | 441.709 / 454.000 | 105.411 / 111.272 | +336.298 |
| countd | small | startup | native | 3.658 / 7.761 | 3.018 / 4.825 | +0.700 |
| logq | dev | diagnostic | check | 12.798 / 16.770 | 148.875 / 150.482 | -133.712 |
| logq | dev | repair | check | 45.117 / 45.475 | 127.045 / 130.535 | -81.570 |
| logq | JIT / test | repair | test | 100.233 / 120.531 | 206.035 / 217.593 | -100.678 |
| logq | dev | leaf | check | 45.240 / 45.985 | 144.658 / 155.468 | -99.636 |
| logq | dev | leaf | build | 178.943 / 179.080 | 239.964 / 268.600 | -65.043 |
| logq | dev | leaf | native | 3.291 / 3.507 | 3.378 / 3.549 | -0.255 |
| logq | JIT / dev | leaf | run | 50.334 / 52.925 | 240.681 / 323.888 | -190.858 |
| logq | dev | dependency | check | 47.683 / 50.116 | 137.761 / 152.355 | -89.057 |
| logq | dev | dependency | build | 183.590 / 260.748 | 244.721 / 249.797 | -48.954 |
| logq | dev | dependency | native | 3.622 / 4.775 | 3.612 / 3.950 | +0.239 |
| logq | JIT / dev | dependency | run | 55.146 / 76.741 | 247.814 / 270.337 | -192.668 |

## 运行与交付

logq 按行/秒，含启动与文件读取。countd 按请求/秒，含回环客户端，单请求延迟按全部 4 KiB 请求计。CPU 与峰值为原生程序整轮中位数。

| 工程 | 预设 | 工具 | 吞吐 | 请求 P95 ms | CPU ms | 峰值 MiB | 交付 B | 未改源码时复用整个程序 |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| logq | release | bit | 7095910 | — | 12.591 | 1.45 | 168952 | 0/3 |
| logq | release | rust | 4223449 | — | 22.048 | 1.50 | 573008 | 3/3 |
| logq | dev | bit | 1590873 | — | 61.714 | 1.52 | 203272 | 0/3 |
| logq | dev | rust | 716377 | — | 137.835 | 1.69 | 1023992 | 3/3 |
| logq | small | bit | 8870687 | — | 10.285 | 1.41 | 89256 | 0/3 |
| logq | small | rust | 4494997 | — | 21.186 | 1.52 | 452624 | 3/3 |
| countd | release | bit | 4680 | 0.331 | 9.032 | 1.83 | 318808 | 0/3 |
| countd | release | rust | 8810 | 0.176 | 4.637 | 1.55 | 505632 | 3/3 |
| countd | dev | bit | 4780 | 0.318 | 8.861 | 1.89 | 371624 | 0/3 |
| countd | dev | rust | 7756 | 0.187 | 4.880 | 1.58 | 681304 | 3/3 |
| countd | small | bit | 4093 | 0.939 | 7.969 | 1.72 | 175112 | 0/3 |
| countd | small | rust | 7719 | 0.187 | 4.681 | 1.55 | 396688 | 3/3 |

## 本机安装文件

bit 解包目录 43174367，Rust sysroot 550531971，单位为字节。两边预装内容不同，均不计外部工具和依赖缓存。

# SUNB-151 · windows-x64

Windows-2022Server-10.0.20348-SP0 · Intel64 Family 6 Model 207 Stepping 2, GenuineIntel · 2026-12-23T10:40:17.559668+00:00

bit lang snapshot-49df6ca (Goose baseline 052dc6ff8d749decc0346ee1bb73dc2772385115, build snapshot-49df6ca, runtime fc8df77b0efe) · rustc 1.95.0 (59807616e 2026-04-14)

3 次热测，冷构建每组一次。少于 20 对时只用于短程对照。每格按中位数 / P95 展示毫秒数，差值为同轮 bit 减 Rust 的中位数。每项只衡量对应命令和固定输入，JIT 和 Cargo 开发构建分别标明。

## 编译、诊断与首次有效输出

| 工程 | 预设 | 场景 | 操作 | bit ms | Rust ms | 差值 ms |
| --- | --- | --- | --- | ---: | ---: | ---: |
| logq | release | cold | build | 1695.693 / 1695.693 | 5916.488 / 5916.488 | -4220.795 |
| logq | release | unchanged | build | 874.757 / 885.556 | 122.800 / 132.093 | +751.957 |
| logq | release | startup | native | 3.888 / 3.917 | 3.642 / 3.660 | +0.274 |
| logq | dev | cold | build | 1148.305 / 1148.305 | 4438.143 / 4438.143 | -3289.838 |
| logq | dev | unchanged | build | 321.014 / 325.712 | 125.394 / 163.131 | +195.408 |
| logq | dev | startup | native | 3.950 / 4.094 | 3.920 / 4.082 | +0.030 |
| logq | small | cold | build | 1379.859 / 1379.859 | 5339.272 / 5339.272 | -3959.413 |
| logq | small | unchanged | build | 739.222 / 798.960 | 121.150 / 123.525 | +618.072 |
| logq | small | startup | native | 3.968 / 4.315 | 3.717 / 3.723 | +0.319 |
| countd | release | cold | build | 1610.321 / 1610.321 | 632.045 / 632.045 | +978.276 |
| countd | release | unchanged | build | 792.723 / 802.460 | 107.439 / 112.223 | +684.923 |
| countd | release | startup | native | 10.863 / 11.012 | 4.603 / 4.690 | +6.329 |
| countd | dev | cold | build | 1128.465 / 1128.465 | 681.179 / 681.179 | +447.286 |
| countd | dev | unchanged | build | 320.730 / 330.406 | 108.828 / 109.520 | +212.522 |
| countd | dev | startup | native | 10.786 / 10.802 | 4.841 / 4.871 | +5.915 |
| countd | small | cold | build | 1304.704 / 1304.704 | 639.987 / 639.987 | +664.717 |
| countd | small | unchanged | build | 652.504 / 653.871 | 108.437 / 108.509 | +544.176 |
| countd | small | startup | native | 10.892 / 11.052 | 4.702 / 4.731 | +6.249 |
| logq | dev | diagnostic | check | 17.309 / 17.404 | 188.468 / 190.694 | -171.064 |
| logq | dev | repair | check | 83.909 / 84.349 | 182.378 / 189.921 | -98.469 |
| logq | JIT / test | repair | test | 219.129 / 219.951 | 471.601 / 1350.168 | -252.471 |
| logq | dev | leaf | check | 84.048 / 84.157 | 213.638 / 218.478 | -129.481 |
| logq | dev | leaf | build | 326.983 / 328.680 | 511.357 / 564.211 | -182.677 |
| logq | dev | leaf | native | 5.207 / 6.108 | 5.418 / 6.102 | -0.173 |
| logq | JIT / dev | leaf | run | 91.991 / 93.945 | 509.343 / 520.196 | -415.398 |
| logq | dev | dependency | check | 84.828 / 85.441 | 203.477 / 208.679 | -118.037 |
| logq | dev | dependency | build | 328.030 / 334.604 | 502.775 / 537.348 | -171.617 |
| logq | dev | dependency | native | 5.243 / 5.311 | 5.159 / 5.501 | -0.041 |
| logq | JIT / dev | dependency | run | 92.413 / 93.743 | 513.291 / 518.990 | -420.878 |

## 运行与交付

logq 按行/秒，含启动与文件读取。countd 按请求/秒，含回环客户端，单请求延迟按全部 4 KiB 请求计。CPU 与峰值为原生程序整轮中位数。

| 工程 | 预设 | 工具 | 吞吐 | 请求 P95 ms | CPU ms | 峰值 MiB | 交付 B | 未改源码时复用整个程序 |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| logq | release | bit | 5561209 | — | 15.625 | 3.03 | 224256 | 0/3 |
| logq | release | rust | 2886928 | — | 31.250 | 2.91 | 362496 | 3/3 |
| logq | dev | bit | 1078428 | — | 93.750 | 3.06 | 274432 | 0/3 |
| logq | dev | rust | 611115 | — | 156.250 | 3.00 | 616960 | 3/3 |
| logq | small | bit | 3690255 | — | 31.250 | 3.02 | 221696 | 0/3 |
| logq | small | rust | 2500113 | — | 46.875 | 2.89 | 335872 | 3/3 |
| countd | release | bit | 67 | 15.873 | 0.000 | 5.95 | 372736 | 0/3 |
| countd | release | rust | 65 | 15.939 | 0.000 | 3.32 | 284160 | 3/3 |
| countd | dev | bit | 72 | 15.889 | 0.000 | 6.00 | 429056 | 0/3 |
| countd | dev | rust | 65 | 15.910 | 0.000 | 3.37 | 346624 | 3/3 |
| countd | small | bit | 68 | 15.912 | 0.000 | 5.94 | 354304 | 0/3 |
| countd | small | rust | 66 | 15.908 | 0.000 | 3.31 | 279552 | 3/3 |

## 本机安装文件

bit 解包目录 53638945，Rust sysroot 599015389，单位为字节。两边预装内容不同，均不计外部工具和依赖缓存。

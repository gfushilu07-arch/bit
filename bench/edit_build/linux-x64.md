# Edit and build measurements · linux-x64

| Tool | Version | Archive bytes | Installed bytes |
| --- | --- | ---: | ---: |
| previous | snapshot-949caaa | 19553914 | 48755379 |
| candidate | snapshot-a301346 | 19304059 | 48091867 |

## Paired observations

Times are in ms. P95 uses nearest rank. Δ is the median of candidate minus previous within each pair. Peak is the median wait4 peak RSS in MiB. First measures arrival of the first complete line or countd READY. Start measures the first launch of a newly built program. Error rows measure time to rejection.

### cold

| App | Command | Clock | Pairs | Previous median | P95 | Peak | Candidate median | P95 | Peak | Paired Δ |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| countd | check | wall | 1 | 28.573 | 28.573 | 45.64 | 27.726 | 27.726 | 45.64 | -0.848 |
| countd | run | first | 1 | 35.294 | 35.294 | 45.64 | 34.102 | 34.102 | 45.64 | -1.192 |
| countd | build-O0 | wall | 1 | 1635.873 | 1635.873 | 81.55 | 1525.635 | 1525.635 | 81.77 | -110.239 |
| countd | start-O0 | first | 1 | 12.741 | 12.741 | 45.64 | 1.493 | 1.493 | 45.64 | -11.248 |
| countd | build-O2 | wall | 1 | 1609.091 | 1609.091 | 83.23 | 1510.318 | 1510.318 | 82.97 | -98.772 |
| countd | start-O2 | first | 1 | 1.805 | 1.805 | 45.64 | 1.830 | 1.830 | 45.64 | 0.025 |
| hello | check | wall | 1 | 2.769 | 2.769 | 44.89 | 2.602 | 2.602 | 44.89 | -0.167 |
| hello | run | first | 1 | 3.734 | 3.734 | 44.89 | 3.939 | 3.939 | 44.89 | 0.204 |
| hello | build-O0 | wall | 1 | 1300.342 | 1300.342 | 83.23 | 1272.819 | 1272.819 | 83.28 | -27.523 |
| hello | start-O0 | first | 1 | 0.627 | 0.627 | 44.89 | 0.689 | 0.689 | 44.89 | 0.062 |
| hello | build-O2 | wall | 1 | 1302.323 | 1302.323 | 83.20 | 1283.479 | 1283.479 | 83.07 | -18.844 |
| hello | start-O2 | first | 1 | 0.489 | 0.489 | 44.89 | 0.613 | 0.613 | 44.89 | 0.124 |
| logq | check | wall | 1 | 47.785 | 47.785 | 44.89 | 48.402 | 48.402 | 44.89 | 0.617 |
| logq | run | first | 1 | 56.898 | 56.898 | 44.89 | 54.343 | 54.343 | 44.89 | -2.554 |
| logq | build-O0 | wall | 1 | 1602.374 | 1602.374 | 83.15 | 1629.096 | 1629.096 | 81.58 | 26.722 |
| logq | start-O0 | first | 1 | 0.716 | 0.716 | 44.89 | 0.655 | 0.655 | 44.89 | -0.062 |
| logq | build-O2 | wall | 1 | 1709.195 | 1709.195 | 82.96 | 1737.192 | 1737.192 | 81.43 | 27.997 |
| logq | start-O2 | first | 1 | 0.806 | 0.806 | 44.89 | 0.776 | 0.776 | 44.89 | -0.030 |

### unchanged

| App | Command | Clock | Pairs | Previous median | P95 | Peak | Candidate median | P95 | Peak | Paired Δ |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| countd | check | wall | 3 | 28.359 | 28.869 | 45.64 | 27.416 | 27.864 | 45.64 | -0.943 |
| countd | run | first | 3 | 34.466 | 35.291 | 45.64 | 35.008 | 35.991 | 45.64 | -0.283 |
| countd | build-O0 | wall | 3 | 312.513 | 322.156 | 45.64 | 311.536 | 317.822 | 45.64 | -0.977 |
| countd | start-O0 | first | 3 | 1.595 | 1.714 | 45.64 | 1.325 | 1.442 | 45.64 | -0.153 |
| countd | build-O2 | wall | 3 | 322.500 | 324.545 | 45.64 | 322.197 | 325.579 | 45.64 | 3.080 |
| countd | start-O2 | first | 3 | 1.521 | 1.999 | 45.64 | 1.677 | 2.181 | 45.64 | 0.156 |
| hello | check | wall | 3 | 2.494 | 2.580 | 44.89 | 2.687 | 2.706 | 44.89 | 0.126 |
| hello | run | first | 3 | 3.533 | 3.968 | 44.89 | 3.722 | 3.895 | 44.89 | 0.116 |
| hello | build-O0 | wall | 3 | 51.302 | 52.703 | 44.89 | 50.513 | 50.905 | 44.89 | -1.125 |
| hello | start-O0 | first | 3 | 0.533 | 0.543 | 44.89 | 0.665 | 0.704 | 44.89 | 0.133 |
| hello | build-O2 | wall | 3 | 50.882 | 52.589 | 44.89 | 52.258 | 55.579 | 44.89 | 0.885 |
| hello | start-O2 | first | 3 | 0.526 | 0.697 | 44.89 | 0.558 | 0.571 | 44.89 | 0.045 |
| logq | check | wall | 3 | 48.530 | 48.660 | 44.89 | 47.687 | 52.307 | 44.89 | -0.058 |
| logq | run | first | 3 | 54.822 | 55.184 | 44.89 | 54.644 | 55.536 | 44.89 | -0.178 |
| logq | build-O0 | wall | 3 | 385.089 | 396.775 | 44.94 | 391.474 | 395.034 | 45.05 | 5.943 |
| logq | start-O0 | first | 3 | 0.785 | 0.793 | 44.89 | 0.704 | 0.737 | 44.89 | -0.057 |
| logq | build-O2 | wall | 3 | 514.755 | 514.823 | 54.25 | 514.323 | 514.871 | 54.18 | 0.116 |
| logq | start-O2 | first | 3 | 0.643 | 0.660 | 44.89 | 0.677 | 0.915 | 44.89 | 0.067 |

### leaf

| App | Command | Clock | Pairs | Previous median | P95 | Peak | Candidate median | P95 | Peak | Paired Δ |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| countd | check | wall | 20 | 26.631 | 28.413 | 45.83 | 26.914 | 28.716 | 45.83 | 0.327 |
| countd | run | first | 20 | 34.263 | 35.584 | 45.83 | 34.615 | 36.031 | 45.83 | 0.348 |
| countd | build-O0 | wall | 20 | 311.704 | 315.422 | 45.83 | 310.498 | 322.968 | 45.83 | -1.857 |
| countd | start-O0 | first | 20 | 1.508 | 1.764 | 45.83 | 1.422 | 2.038 | 45.83 | -0.009 |
| countd | build-O2 | wall | 20 | 319.025 | 328.709 | 45.83 | 320.524 | 345.047 | 45.83 | 0.145 |
| countd | start-O2 | first | 20 | 1.650 | 2.116 | 45.83 | 1.575 | 2.220 | 45.83 | -0.131 |
| hello | check | wall | 20 | 2.394 | 2.764 | 44.89 | 2.308 | 2.891 | 44.89 | -0.122 |
| hello | run | first | 20 | 3.823 | 4.274 | 44.89 | 3.721 | 4.138 | 44.89 | -0.052 |
| hello | build-O0 | wall | 20 | 49.645 | 52.401 | 44.89 | 49.693 | 52.514 | 44.89 | 0.163 |
| hello | start-O0 | first | 20 | 0.589 | 0.835 | 44.89 | 0.606 | 0.770 | 44.89 | 0.052 |
| hello | build-O2 | wall | 20 | 49.993 | 54.059 | 44.89 | 49.485 | 51.100 | 44.89 | -0.342 |
| hello | start-O2 | first | 20 | 0.553 | 0.747 | 44.89 | 0.579 | 0.730 | 44.89 | 0.007 |
| logq | check | wall | 20 | 49.264 | 51.821 | 45.08 | 49.446 | 50.751 | 45.08 | -0.164 |
| logq | run | first | 20 | 55.155 | 56.921 | 45.08 | 54.944 | 56.652 | 45.08 | -0.050 |
| logq | build-O0 | wall | 20 | 398.499 | 423.964 | 45.09 | 396.976 | 407.358 | 45.11 | -1.150 |
| logq | start-O0 | first | 20 | 0.721 | 0.956 | 45.08 | 0.673 | 1.105 | 45.08 | 0.002 |
| logq | build-O2 | wall | 20 | 519.798 | 557.683 | 54.14 | 516.009 | 564.673 | 53.99 | -2.257 |
| logq | start-O2 | first | 20 | 0.738 | 0.880 | 45.08 | 0.685 | 0.787 | 45.08 | -0.030 |

### dependency

| App | Command | Clock | Pairs | Previous median | P95 | Peak | Candidate median | P95 | Peak | Paired Δ |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| countd | check | wall | 20 | 27.046 | 28.315 | 46.02 | 27.354 | 30.732 | 46.02 | 0.742 |
| countd | run | first | 20 | 34.891 | 38.844 | 46.02 | 34.646 | 37.724 | 46.02 | -0.222 |
| countd | build-O0 | wall | 20 | 312.843 | 324.091 | 46.02 | 314.882 | 345.531 | 46.02 | 1.347 |
| countd | start-O0 | first | 20 | 1.425 | 2.224 | 46.02 | 1.495 | 1.923 | 46.02 | -0.126 |
| countd | build-O2 | wall | 20 | 322.700 | 337.891 | 46.02 | 324.201 | 355.415 | 46.02 | -0.162 |
| countd | start-O2 | first | 20 | 1.528 | 2.127 | 46.02 | 1.441 | 2.055 | 46.02 | -0.085 |
| hello | check | wall | 20 | 2.493 | 2.927 | 44.89 | 2.781 | 3.262 | 44.89 | 0.193 |
| hello | run | first | 20 | 3.992 | 4.429 | 44.89 | 4.024 | 4.756 | 44.89 | -0.091 |
| hello | build-O0 | wall | 20 | 50.526 | 51.960 | 44.89 | 50.899 | 53.533 | 44.89 | 0.135 |
| hello | start-O0 | first | 20 | 0.614 | 0.769 | 44.89 | 0.553 | 0.681 | 44.89 | -0.039 |
| hello | build-O2 | wall | 20 | 50.484 | 52.993 | 44.89 | 50.368 | 52.097 | 44.89 | 0.197 |
| hello | start-O2 | first | 20 | 0.623 | 0.736 | 44.89 | 0.578 | 0.809 | 44.89 | -0.061 |
| logq | check | wall | 20 | 49.077 | 49.874 | 45.36 | 49.651 | 51.184 | 45.36 | 0.535 |
| logq | run | first | 20 | 54.776 | 56.278 | 45.36 | 55.328 | 57.059 | 45.36 | 0.685 |
| logq | build-O0 | wall | 20 | 394.552 | 404.114 | 45.36 | 395.543 | 401.147 | 45.36 | -0.453 |
| logq | start-O0 | first | 20 | 0.686 | 0.849 | 45.46 | 0.680 | 0.831 | 45.36 | 0.011 |
| logq | build-O2 | wall | 20 | 516.162 | 523.849 | 54.02 | 518.910 | 534.579 | 53.97 | 5.386 |
| logq | start-O2 | first | 20 | 0.704 | 0.852 | 45.46 | 0.680 | 0.827 | 45.36 | 0.014 |

### error

| App | Command | Clock | Pairs | Previous median | P95 | Peak | Candidate median | P95 | Peak | Paired Δ |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| countd | check | wall | 1 | 23.736 | 23.736 | 46.39 | 24.827 | 24.827 | 46.39 | 1.091 |
| countd | run | wall | 1 | 24.504 | 24.504 | 46.39 | 23.429 | 23.429 | 46.39 | -1.074 |
| countd | build-O0 | wall | 1 | 24.874 | 24.874 | 46.39 | 23.885 | 23.885 | 46.39 | -0.989 |
| countd | build-O2 | wall | 1 | 24.766 | 24.766 | 46.39 | 24.128 | 24.128 | 46.39 | -0.638 |
| hello | check | wall | 1 | 3.000 | 3.000 | 44.89 | 2.303 | 2.303 | 44.89 | -0.696 |
| hello | run | wall | 1 | 2.334 | 2.334 | 44.89 | 2.061 | 2.061 | 44.89 | -0.272 |
| hello | build-O0 | wall | 1 | 2.611 | 2.611 | 44.89 | 2.013 | 2.013 | 44.89 | -0.598 |
| hello | build-O2 | wall | 1 | 2.113 | 2.113 | 44.89 | 2.346 | 2.346 | 44.89 | 0.233 |
| logq | check | wall | 1 | 17.781 | 17.781 | 45.64 | 19.127 | 19.127 | 45.64 | 1.347 |
| logq | run | wall | 1 | 19.717 | 19.717 | 45.64 | 19.561 | 19.561 | 45.64 | -0.156 |
| logq | build-O0 | wall | 1 | 19.513 | 19.513 | 45.64 | 20.605 | 20.605 | 45.64 | 1.093 |
| logq | build-O2 | wall | 1 | 19.028 | 19.028 | 45.64 | 19.982 | 19.982 | 45.64 | 0.954 |

### repair

| App | Command | Clock | Pairs | Previous median | P95 | Peak | Candidate median | P95 | Peak | Paired Δ |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| countd | check | wall | 1 | 28.103 | 28.103 | 46.39 | 27.738 | 27.738 | 46.39 | -0.365 |
| countd | run | first | 1 | 34.987 | 34.987 | 46.39 | 35.183 | 35.183 | 46.39 | 0.195 |
| countd | build-O0 | wall | 1 | 318.047 | 318.047 | 46.39 | 313.898 | 313.898 | 46.39 | -4.148 |
| countd | start-O0 | first | 1 | 1.525 | 1.525 | 46.39 | 2.048 | 2.048 | 46.39 | 0.523 |
| countd | build-O2 | wall | 1 | 336.938 | 336.938 | 46.39 | 329.689 | 329.689 | 46.39 | -7.249 |
| countd | start-O2 | first | 1 | 1.646 | 1.646 | 46.39 | 1.278 | 1.278 | 46.39 | -0.368 |
| hello | check | wall | 1 | 2.046 | 2.046 | 44.89 | 2.225 | 2.225 | 44.89 | 0.179 |
| hello | run | first | 1 | 3.750 | 3.750 | 44.89 | 4.034 | 4.034 | 44.89 | 0.284 |
| hello | build-O0 | wall | 1 | 49.396 | 49.396 | 44.89 | 50.515 | 50.515 | 44.89 | 1.119 |
| hello | start-O0 | first | 1 | 0.566 | 0.566 | 44.89 | 0.626 | 0.626 | 44.89 | 0.060 |
| hello | build-O2 | wall | 1 | 49.981 | 49.981 | 44.89 | 51.990 | 51.990 | 44.89 | 2.009 |
| hello | start-O2 | first | 1 | 0.504 | 0.504 | 44.89 | 0.627 | 0.627 | 44.89 | 0.123 |
| logq | check | wall | 1 | 49.593 | 49.593 | 45.64 | 48.959 | 48.959 | 45.64 | -0.635 |
| logq | run | first | 1 | 55.666 | 55.666 | 45.64 | 56.003 | 56.003 | 45.64 | 0.337 |
| logq | build-O0 | wall | 1 | 397.212 | 397.212 | 45.64 | 398.856 | 398.856 | 45.64 | 1.643 |
| logq | start-O0 | first | 1 | 0.673 | 0.673 | 45.64 | 0.667 | 0.667 | 45.64 | -0.006 |
| logq | build-O2 | wall | 1 | 516.517 | 516.517 | 54.00 | 536.850 | 536.850 | 53.99 | 20.333 |
| logq | start-O2 | first | 1 | 0.870 | 0.870 | 45.64 | 0.693 | 0.693 | 45.64 | -0.177 |

## Candidate hot builds

Sorted by descending median wall time in ms. Each phase sums calls per build. Host totals include probes. Other covers everything outside host calls, including compiler work and process overhead. Host share is the median of the individual host / wall ratios. Each median is independent.

| App | Edit | Command | N | Wall | Probe | Compile | Link | Compile + link | Host | Other | Host share |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| logq | dependency | build-O2 | 20 | 518.910 | 1.305 | 0.000 | 0.000 | 461.151 | 462.425 | 56.967 | 89.0% |
| logq | leaf | build-O2 | 20 | 516.009 | 1.354 | 0.000 | 0.000 | 457.168 | 458.581 | 57.761 | 88.9% |
| logq | leaf | build-O0 | 20 | 396.976 | 1.358 | 0.000 | 0.000 | 362.583 | 363.867 | 33.164 | 91.7% |
| logq | dependency | build-O0 | 20 | 395.543 | 1.317 | 0.000 | 0.000 | 360.612 | 362.015 | 32.939 | 91.6% |
| countd | dependency | build-O2 | 20 | 324.201 | 1.251 | 0.000 | 0.000 | 286.045 | 287.610 | 36.238 | 88.7% |
| countd | leaf | build-O2 | 20 | 320.524 | 1.368 | 0.000 | 0.000 | 283.863 | 285.188 | 35.200 | 89.0% |
| countd | dependency | build-O0 | 20 | 314.882 | 1.271 | 0.000 | 0.000 | 278.782 | 280.214 | 34.280 | 89.1% |
| countd | leaf | build-O0 | 20 | 310.498 | 1.330 | 0.000 | 0.000 | 274.076 | 275.368 | 34.947 | 88.8% |
| hello | dependency | build-O0 | 20 | 50.899 | 1.268 | 0.000 | 0.000 | 44.446 | 45.681 | 5.256 | 89.6% |
| hello | dependency | build-O2 | 20 | 50.368 | 1.300 | 0.000 | 0.000 | 43.972 | 45.261 | 5.225 | 89.6% |
| hello | leaf | build-O0 | 20 | 49.693 | 1.271 | 0.000 | 0.000 | 43.418 | 44.669 | 4.994 | 90.0% |
| hello | leaf | build-O2 | 20 | 49.485 | 1.290 | 0.000 | 0.000 | 43.147 | 44.478 | 4.950 | 89.9% |

## Cold build sizes

Median bytes. Delivery includes the executable and required non-system dependencies.

| App | Command | Tool | N | Executable | Dependencies | Delivery | First build cache |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| countd | build-O0 | previous | 1 | 380760 | 0 | 380760 | 749369 |
| countd | build-O0 | candidate | 1 | 380712 | 0 | 380712 | 749371 |
| countd | build-O2 | previous | 1 | 380544 | 0 | 380544 | 799288 |
| countd | build-O2 | candidate | 1 | 380496 | 0 | 380496 | 799290 |
| hello | build-O0 | previous | 1 | 138648 | 0 | 138648 | 561735 |
| hello | build-O0 | candidate | 1 | 138648 | 0 | 138648 | 561736 |
| hello | build-O2 | previous | 1 | 138648 | 0 | 138648 | 561735 |
| hello | build-O2 | candidate | 1 | 138648 | 0 | 138648 | 561736 |
| logq | build-O0 | previous | 1 | 169864 | 0 | 169864 | 726690 |
| logq | build-O0 | candidate | 1 | 169864 | 0 | 169864 | 726694 |
| logq | build-O2 | previous | 1 | 168696 | 0 | 168696 | 783088 |
| logq | build-O2 | candidate | 1 | 168696 | 0 | 168696 | 783092 |

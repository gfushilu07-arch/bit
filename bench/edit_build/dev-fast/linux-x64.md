# Native builds · linux-x64

Sunbit snapshot-765ef8d (Goose baseline 052dc6ff8d749decc0346ee1bb73dc2772385115, build snapshot-765ef8d, runtime fc8df77b0efe)

Times are median / nearest-rank P95 in ms, through process exit. First and repeat run the same new executable twice. The countd run includes one request and shutdown.

## Edit time relative to the default

Each row compares the same edits in all three modes. The gain uses the two build medians. At least 20 rounds, a 15% reduction and a non-increasing P95 are required for a pass. Only logq and countd count toward adoption.

| App | Edit | N | Default | -O0 | dev-fast | Gain | Result |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| hello | leaf | 24 | 49.152 / 50.365 | 48.803 / 49.853 | 65.871 / 67.192 | -34.0% | below 15% |
| hello | dependency | 24 | 49.725 / 50.883 | 50.103 / 51.146 | 67.065 / 68.665 | -34.9% | below 15% |
| logq | leaf | 24 | 500.684 / 545.220 | 383.154 / 396.787 | 203.846 / 209.716 | 59.3% | pass |
| logq | dependency | 24 | 512.404 / 537.317 | 387.859 / 398.949 | 207.724 / 215.578 | 59.5% | pass |
| countd | leaf | 24 | 313.064 / 321.344 | 304.247 / 309.105 | 185.227 / 189.357 | 40.8% | pass |
| countd | dependency | 24 | 313.405 / 330.673 | 300.545 / 328.439 | 184.322 / 192.887 | 41.2% | pass |

## logq over 100,000 records

Wall time in ms through exit, excluding one warm-up per mode.

| Mode | N | Median / P95 |
| --- | ---: | ---: |
| default | 24 | 4.934 / 5.844 |
| O0 | 24 | 7.709 / 8.126 |
| dev-fast | 24 | 13.801 / 14.415 |

## Build and execution costs

Delivery is the median executable plus non-system library bytes. Error times measure rejection. Preparation is excluded.

### hello

| Case | Mode | N | Build | First | Repeat | Delivery (B) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| cold | default | 1 | 1216.375 / 1216.375 | 0.654 / 0.654 | 0.528 / 0.528 | 138648 |
| cold | O0 | 1 | 1199.931 / 1199.931 | 0.627 / 0.627 | 1.057 / 1.057 | 138648 |
| cold | dev-fast | 1 | 1222.880 / 1222.880 | 0.638 / 0.638 | 0.589 / 0.589 | 145504 |
| unchanged | default | 3 | 49.309 / 51.553 | 0.613 / 0.641 | 0.545 / 0.701 | 138648 |
| unchanged | O0 | 3 | 50.378 / 54.238 | 0.674 / 0.782 | 0.587 / 0.595 | 138648 |
| unchanged | dev-fast | 3 | 65.781 / 67.066 | 0.733 / 0.827 | 0.623 / 0.723 | 145504 |
| leaf | default | 24 | 49.152 / 50.365 | 0.643 / 0.943 | 0.574 / 0.668 | 138648 |
| leaf | O0 | 24 | 48.803 / 49.853 | 0.656 / 0.774 | 0.589 / 0.688 | 138648 |
| leaf | dev-fast | 24 | 65.871 / 67.192 | 0.716 / 0.901 | 0.631 / 0.757 | 145472 |
| dependency | default | 24 | 49.725 / 50.883 | 0.663 / 0.791 | 0.582 / 0.707 | 138648 |
| dependency | O0 | 24 | 50.103 / 51.146 | 0.694 / 0.786 | 0.587 / 0.845 | 138648 |
| dependency | dev-fast | 24 | 67.065 / 68.665 | 0.725 / 1.002 | 0.633 / 0.738 | 145472 |
| error | default | 1 | 2.516 / 2.516 | — | — | — |
| error | O0 | 1 | 2.667 / 2.667 | — | — | — |
| error | dev-fast | 1 | 2.441 / 2.441 | — | — | — |
| repair | default | 1 | 51.128 / 51.128 | 0.797 / 0.797 | 0.604 / 0.604 | 138648 |
| repair | O0 | 1 | 50.546 / 50.546 | 0.633 / 0.633 | 0.679 / 0.679 | 138648 |
| repair | dev-fast | 1 | 67.166 / 67.166 | 0.747 / 0.747 | 0.580 / 0.580 | 145472 |

### logq

| Case | Mode | N | Build | First | Repeat | Delivery (B) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| cold | default | 1 | 1737.920 / 1737.920 | 0.886 / 0.886 | 0.712 / 0.712 | 168696 |
| cold | O0 | 1 | 1597.987 / 1597.987 | 0.811 / 0.811 | 0.675 / 0.675 | 169864 |
| cold | dev-fast | 1 | 1419.556 / 1419.556 | 0.786 / 0.786 | 0.785 / 0.785 | 225424 |
| unchanged | default | 3 | 506.136 / 519.128 | 0.825 / 0.889 | 0.855 / 1.067 | 168696 |
| unchanged | O0 | 3 | 392.567 / 396.725 | 0.773 / 0.954 | 0.678 / 0.709 | 169864 |
| unchanged | dev-fast | 3 | 209.114 / 209.650 | 0.820 / 0.988 | 0.825 / 0.890 | 225424 |
| leaf | default | 24 | 500.684 / 545.220 | 0.744 / 0.866 | 0.710 / 0.907 | 168696 |
| leaf | O0 | 24 | 383.154 / 396.787 | 0.761 / 0.991 | 0.734 / 0.924 | 169864 |
| leaf | dev-fast | 24 | 203.846 / 209.716 | 0.745 / 0.909 | 0.712 / 0.925 | 225424 |
| dependency | default | 24 | 512.404 / 537.317 | 0.762 / 1.017 | 0.793 / 1.006 | 168696 |
| dependency | O0 | 24 | 387.859 / 398.949 | 0.828 / 1.165 | 0.729 / 1.029 | 169864 |
| dependency | dev-fast | 24 | 207.724 / 215.578 | 0.846 / 1.037 | 0.721 / 0.882 | 225424 |
| error | default | 1 | 18.849 / 18.849 | — | — | — |
| error | O0 | 1 | 18.924 / 18.924 | — | — | — |
| error | dev-fast | 1 | 18.590 / 18.590 | — | — | — |
| repair | default | 1 | 519.834 / 519.834 | 0.778 / 0.778 | 0.636 / 0.636 | 168696 |
| repair | O0 | 1 | 394.875 / 394.875 | 0.871 / 0.871 | 0.769 / 0.769 | 169864 |
| repair | dev-fast | 1 | 207.724 / 207.724 | 0.717 / 0.717 | 0.720 / 0.720 | 225424 |

### countd

| Case | Mode | N | Build | First | Repeat | Delivery (B) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| cold | default | 1 | 1494.151 / 1494.151 | 2.601 / 2.601 | 19.381 / 19.381 | 380496 |
| cold | O0 | 1 | 1493.142 / 1493.142 | 1.960 / 1.960 | 19.945 / 19.945 | 380712 |
| cold | dev-fast | 1 | 1376.577 / 1376.577 | 2.820 / 2.820 | 20.012 / 20.012 | 451808 |
| unchanged | default | 3 | 314.603 / 319.930 | 2.501 / 3.177 | 19.862 / 20.423 | 380496 |
| unchanged | O0 | 3 | 302.829 / 306.791 | 2.243 / 2.841 | 19.943 / 20.426 | 380712 |
| unchanged | dev-fast | 3 | 188.014 / 189.996 | 2.241 / 2.370 | 10.955 / 10.989 | 451808 |
| leaf | default | 24 | 313.064 / 321.344 | 2.323 / 3.027 | 10.168 / 20.437 | 380496 |
| leaf | O0 | 24 | 304.247 / 309.105 | 2.433 / 2.977 | 15.216 / 20.991 | 380712 |
| leaf | dev-fast | 24 | 185.227 / 189.357 | 2.457 / 3.135 | 20.391 / 21.005 | 451808 |
| dependency | default | 24 | 313.405 / 330.673 | 2.326 / 4.347 | 19.635 / 20.811 | 380496 |
| dependency | O0 | 24 | 300.545 / 328.439 | 2.368 / 3.088 | 19.764 / 20.584 | 380712 |
| dependency | dev-fast | 24 | 184.322 / 192.887 | 2.642 / 3.864 | 15.070 / 20.580 | 451808 |
| error | default | 1 | 24.252 / 24.252 | — | — | — |
| error | O0 | 1 | 24.713 / 24.713 | — | — | — |
| error | dev-fast | 1 | 23.414 / 23.414 | — | — | — |
| repair | default | 1 | 315.361 / 315.361 | 2.163 / 2.163 | 20.578 / 20.578 | 380496 |
| repair | O0 | 1 | 328.394 / 328.394 | 2.968 / 2.968 | 19.521 / 19.521 | 380712 |
| repair | dev-fast | 1 | 186.697 / 186.697 | 2.665 / 2.665 | 20.272 / 20.272 | 451808 |

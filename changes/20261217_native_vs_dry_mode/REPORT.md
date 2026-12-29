# Evaluation Report (live)

## Settings

| Campaign | Harness | Model | Effort | CLI version | Blocked reason | Evaluation version | Runtime digests |
|---|---|---|---|---|---|---|---|
| agy-gemini-helium-medium | agy | gemini-helium-medium | default | 1.6.3 | n/a | 0.1.0 | drydock-eval@sha256:e2b745dfc4795f5fefca781643e1691b14f3c1c42f66409ad4030f7a5f092a72; drydock-eval@sha256:eda2e9eb166371ee2f2cc3c881dc3b0961adc6e2f4461ce603f02a2e918a3584 |
| claude-sonnet-5-6-medium | claude | claude-sonnet-5-6 | medium | 2.1.357 | n/a | 0.1.0 | drydock-eval@sha256:e2b745dfc4795f5fefca781643e1691b14f3c1c42f66409ad4030f7a5f092a72; drydock-eval@sha256:eda2e9eb166371ee2f2cc3c881dc3b0961adc6e2f4461ce603f02a2e918a3584 |
| codex-gpt-6-1-terra-max | codex | gpt-6.1-terra | max | 0.179.0 | n/a | 0.1.0 | drydock-eval@sha256:e2b745dfc4795f5fefca781643e1691b14f3c1c42f66409ad4030f7a5f092a72; drydock-eval@sha256:eda2e9eb166371ee2f2cc3c881dc3b0961adc6e2f4461ce603f02a2e918a3584 |

## Coverage

| Harness | Suite | Recorded | Blocked | Deferred | Unknown | Pending | Reruns |
|---|---|---|---|---|---|---|---|
| claude | terminal-bench-2.1 | 20 | 0 | 0 | 0 | 0 | 0 |
| codex | terminal-bench-2.1 | 20 | 0 | 0 | 0 | 0 | 0 |
| agy | terminal-bench-2.1 | 20 | 0 | 0 | 0 | 0 | 0 |
| claude | humaneval | 10 | 0 | 0 | 0 | 0 | 0 |
| codex | humaneval | 10 | 0 | 0 | 0 | 0 | 0 |
| agy | humaneval | 10 | 0 | 0 | 0 | 0 | 0 |

## Harness overview

Differences are Dry minus Native, so a negative time or token difference means Dry used less. Totals cover comparable pairs where both modes passed and both values were available.

| Harness | Model | Effort | Native pass | Dry pass | Pass rate difference (pp) | Native uncached input tokens | Dry uncached input tokens | Uncached input tokens difference (%) | Native output tokens | Dry output tokens | Output tokens difference (%) | Native time (s) | Dry time (s) | Time difference (%) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| agy | gemini-helium-medium | default | 15/15 (100.00%) | 15/15 (100.00%) | 0.00 | 421446 | 470927 | 11.74 | 98560 | 101205 | 2.68 | 767.27 | 1048.67 | 36.67 |
| claude | claude-sonnet-5-6 | medium | 15/15 (100.00%) | 15/15 (100.00%) | 0.00 | 130988 | 76780 | -41.38 | 41529 | 40592 | -2.26 | 2366.45 | 1784.25 | -24.60 |
| codex | gpt-6.1-terra | max | 15/15 (100.00%) | 15/15 (100.00%) | 0.00 | 216099 | 249107 | 15.27 | 153183 | 162242 | 5.91 | 3368.51 | 3431.87 | 1.88 |

## Metrics across suites

### agy

| Metric | Pairs | Native total | Dry total | Difference (%) |
|---|---|---|---|---|
| Uncached input tokens | 15 | 421446 | 470927 | 11.74 |
| Output tokens | 15 | 98560 | 101205 | 2.68 |
| Time (s) | 15 | 767.27 | 1048.67 | 36.67 |
| Cached input tokens (reference) | 15 | 999040 | 1532642 | 53.41 |
| Input tokens (reference) | 15 | 1420486 | 2003569 | 41.05 |
| Total tokens (reference) | 15 | 1519046 | 2104774 | 38.56 |

### claude

| Metric | Pairs | Native total | Dry total | Difference (%) |
|---|---|---|---|---|
| Uncached input tokens | 15 | 130988 | 76780 | -41.38 |
| Output tokens | 15 | 41529 | 40592 | -2.26 |
| Time (s) | 15 | 2366.45 | 1784.25 | -24.60 |
| Cached input tokens (reference) | 15 | 922496 | 439035 | -52.41 |
| Input tokens (reference) | 15 | 1053484 | 515815 | -51.04 |
| Total tokens (reference) | 15 | 1095013 | 556407 | -49.19 |

### codex

| Metric | Pairs | Native total | Dry total | Difference (%) |
|---|---|---|---|---|
| Uncached input tokens | 15 | 216099 | 249107 | 15.27 |
| Output tokens | 15 | 153183 | 162242 | 5.91 |
| Time (s) | 15 | 3368.51 | 3431.87 | 1.88 |
| Cached input tokens (reference) | 15 | 3094365 | 3430697 | 10.87 |
| Input tokens (reference) | 15 | 3310464 | 3679804 | 11.16 |
| Total tokens (reference) | 15 | 3463647 | 3842046 | 10.92 |

## Suite summaries

### agy / humaneval

| Native pass | Dry pass | Pass rate difference (pp) | Both passed | Native only | Dry only | Both failed | Incomplete |
|---|---|---|---|---|---|---|---|
| 5/5 (100.00%) | 5/5 (100.00%) | 0.00 | 5 | 0 | 0 | 0 | 0 |

| Metric | Pairs | Native total | Dry total | Difference (%) |
|---|---|---|---|---|
| Uncached input tokens | 5 | 85996 | 93502 | 8.73 |
| Output tokens | 5 | 5695 | 5512 | -3.21 |
| Time (s) | 5 | 56.98 | 73.69 | 29.32 |
| Cached input tokens (reference) | 5 | 98534 | 135431 | 37.45 |
| Input tokens (reference) | 5 | 184530 | 228933 | 24.06 |
| Total tokens (reference) | 5 | 190225 | 234445 | 23.25 |

### agy / terminal-bench-2.1

| Native pass | Dry pass | Pass rate difference (pp) | Both passed | Native only | Dry only | Both failed | Incomplete |
|---|---|---|---|---|---|---|---|
| 10/10 (100.00%) | 10/10 (100.00%) | 0.00 | 10 | 0 | 0 | 0 | 0 |

| Metric | Pairs | Native total | Dry total | Difference (%) |
|---|---|---|---|---|
| Uncached input tokens | 10 | 335450 | 377425 | 12.51 |
| Output tokens | 10 | 92865 | 95693 | 3.05 |
| Time (s) | 10 | 710.29 | 974.98 | 37.26 |
| Cached input tokens (reference) | 10 | 900506 | 1397211 | 55.16 |
| Input tokens (reference) | 10 | 1235956 | 1774636 | 43.58 |
| Total tokens (reference) | 10 | 1328821 | 1870329 | 40.75 |

### claude / humaneval

| Native pass | Dry pass | Pass rate difference (pp) | Both passed | Native only | Dry only | Both failed | Incomplete |
|---|---|---|---|---|---|---|---|
| 5/5 (100.00%) | 5/5 (100.00%) | 0.00 | 5 | 0 | 0 | 0 | 0 |

| Metric | Pairs | Native total | Dry total | Difference (%) |
|---|---|---|---|---|
| Uncached input tokens | 5 | 25107 | 7402 | -70.52 |
| Output tokens | 5 | 1805 | 2342 | 29.75 |
| Time (s) | 5 | 23.69 | 28.55 | 20.51 |
| Cached input tokens (reference) | 5 | 136485 | 83396 | -38.90 |
| Input tokens (reference) | 5 | 161592 | 90798 | -43.81 |
| Total tokens (reference) | 5 | 163397 | 93140 | -43.00 |

### claude / terminal-bench-2.1

| Native pass | Dry pass | Pass rate difference (pp) | Both passed | Native only | Dry only | Both failed | Incomplete |
|---|---|---|---|---|---|---|---|
| 10/10 (100.00%) | 10/10 (100.00%) | 0.00 | 10 | 0 | 0 | 0 | 0 |

| Metric | Pairs | Native total | Dry total | Difference (%) |
|---|---|---|---|---|
| Uncached input tokens | 10 | 105881 | 69378 | -34.48 |
| Output tokens | 10 | 39724 | 38250 | -3.71 |
| Time (s) | 10 | 2342.76 | 1755.70 | -25.06 |
| Cached input tokens (reference) | 10 | 786011 | 355639 | -54.75 |
| Input tokens (reference) | 10 | 891892 | 425017 | -52.35 |
| Total tokens (reference) | 10 | 931616 | 463267 | -50.27 |

### codex / humaneval

| Native pass | Dry pass | Pass rate difference (pp) | Both passed | Native only | Dry only | Both failed | Incomplete |
|---|---|---|---|---|---|---|---|
| 5/5 (100.00%) | 5/5 (100.00%) | 0.00 | 5 | 0 | 0 | 0 | 0 |

| Metric | Pairs | Native total | Dry total | Difference (%) |
|---|---|---|---|---|
| Uncached input tokens | 5 | 16491 | 14470 | -12.26 |
| Output tokens | 5 | 8725 | 10016 | 14.80 |
| Time (s) | 5 | 182.81 | 210.92 | 15.38 |
| Cached input tokens (reference) | 5 | 152285 | 157796 | 3.62 |
| Input tokens (reference) | 5 | 168776 | 172266 | 2.07 |
| Total tokens (reference) | 5 | 177501 | 182282 | 2.69 |

### codex / terminal-bench-2.1

| Native pass | Dry pass | Pass rate difference (pp) | Both passed | Native only | Dry only | Both failed | Incomplete |
|---|---|---|---|---|---|---|---|
| 10/10 (100.00%) | 10/10 (100.00%) | 0.00 | 10 | 0 | 0 | 0 | 0 |

| Metric | Pairs | Native total | Dry total | Difference (%) |
|---|---|---|---|---|
| Uncached input tokens | 10 | 199608 | 234637 | 17.55 |
| Output tokens | 10 | 144458 | 152226 | 5.38 |
| Time (s) | 10 | 3185.71 | 3220.95 | 1.11 |
| Cached input tokens (reference) | 10 | 2942080 | 3272901 | 11.24 |
| Input tokens (reference) | 10 | 3141688 | 3507538 | 11.65 |
| Total tokens (reference) | 10 | 3286146 | 3659764 | 11.37 |

## Primary trials

### agy / humaneval

| Task | Native result | Dry result | Native uncached input tokens | Dry uncached input tokens | Uncached input tokens difference (%) | Native output tokens | Dry output tokens | Output tokens difference (%) | Native time (s) | Dry time (s) | Time difference (%) | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| HumanEval/0 | passed | passed | 14679 | 17145 | 16.80 | 704 | 783 | 11.22 | 8.56 | 14.03 | 63.89 |  |
| HumanEval/33 | passed | passed | 17059 | 16925 | -0.79 | 966 | 506 | -47.62 | 10.32 | 10.33 | 0.07 |  |
| HumanEval/66 | passed | passed | 19283 | 19460 | 0.92 | 1126 | 1029 | -8.61 | 11.97 | 14.50 | 21.09 |  |
| HumanEval/99 | passed | passed | 17349 | 17273 | -0.44 | 1329 | 840 | -36.79 | 13.81 | 13.51 | -2.12 |  |
| HumanEval/132 | passed | passed | 17626 | 22699 | 28.78 | 1570 | 2354 | 49.94 | 12.32 | 21.32 | 73.04 |  |

### agy / terminal-bench-2.1

| Task | Native result | Dry result | Native uncached input tokens | Dry uncached input tokens | Uncached input tokens difference (%) | Native output tokens | Dry output tokens | Output tokens difference (%) | Native time (s) | Dry time (s) | Time difference (%) | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| cancel-async-tasks | passed | passed | 22518 | 27314 | 21.30 | 6983 | 6831 | -2.18 | 43.62 | 51.70 | 18.52 |  |
| circuit-fibsqrt | passed | passed | 36946 | 39693 | 7.44 | 16559 | 15970 | -3.56 | 90.86 | 86.09 | -5.25 |  |
| distribution-search | passed | passed | 20030 | 23551 | 17.58 | 4003 | 4556 | 13.81 | 26.48 | 40.46 | 52.83 |  |
| large-scale-text-editing | passed | passed | 39746 | 54289 | 36.59 | 9913 | 11626 | 17.28 | 112.99 | 155.44 | 37.57 |  |
| log-summary-date-ranges | passed | passed | 25623 | 31300 | 22.16 | 3097 | 3278 | 5.84 | 22.57 | 33.31 | 47.62 |  |
| multi-source-data-merger | passed | passed | 19884 | 31286 | 57.34 | 4347 | 5157 | 18.63 | 31.66 | 55.56 | 75.48 |  |
| polyglot-c-py | passed | passed | 22222 | 33564 | 51.04 | 4492 | 6376 | 41.94 | 31.82 | 53.15 | 67.05 |  |
| polyglot-rust-c | passed | passed | 24551 | 29124 | 18.63 | 6240 | 5660 | -9.29 | 41.89 | 44.89 | 7.17 |  |
| regex-chess | passed | passed | 98033 | 76435 | -22.03 | 27556 | 24425 | -11.36 | 264.34 | 396.62 | 50.04 |  |
| regex-log | passed | passed | 25897 | 30869 | 19.20 | 9675 | 11814 | 22.11 | 44.08 | 57.76 | 31.04 |  |

### claude / humaneval

| Task | Native result | Dry result | Native uncached input tokens | Dry uncached input tokens | Uncached input tokens difference (%) | Native output tokens | Dry output tokens | Output tokens difference (%) | Native time (s) | Dry time (s) | Time difference (%) | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| HumanEval/0 | passed | passed | 4898 | 1264 | -74.19 | 263 | 287 | 9.13 | 4.33 | 4.39 | 1.39 | Dry dry_cache_split_unavailable |
| HumanEval/33 | passed | passed | 4877 | 1348 | -72.36 | 155 | 364 | 134.84 | 3.47 | 4.77 | 37.44 | Dry dry_cache_split_unavailable |
| HumanEval/66 | passed | passed | 4859 | 1247 | -74.34 | 168 | 246 | 46.43 | 3.65 | 4.03 | 10.35 | Dry dry_cache_split_unavailable |
| HumanEval/99 | passed | passed | 5218 | 1828 | -64.97 | 591 | 744 | 25.89 | 5.68 | 8.36 | 47.21 | Dry dry_cache_split_unavailable |
| HumanEval/132 | passed | passed | 5255 | 1715 | -67.36 | 628 | 701 | 11.62 | 6.56 | 7.00 | 6.70 | Dry dry_cache_split_unavailable |

### claude / terminal-bench-2.1

| Task | Native result | Dry result | Native uncached input tokens | Dry uncached input tokens | Uncached input tokens difference (%) | Native output tokens | Dry output tokens | Output tokens difference (%) | Native time (s) | Dry time (s) | Time difference (%) | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| cancel-async-tasks | passed | passed | 10138 | 11279 | 11.25 | 3555 | 3746 | 5.37 | 29.80 | 30.88 | 3.61 | Dry dry_cache_split_unavailable |
| circuit-fibsqrt | passed | passed | 13118 | 11453 | -12.69 | 4620 | 6185 | 33.87 | 87.08 | 291.29 | 234.52 | Dry dry_cache_split_unavailable |
| distribution-search | passed | passed | 6461 | 3041 | -52.93 | 1878 | 1961 | 4.42 | 136.17 | 22.96 | -83.14 | Dry dry_cache_split_unavailable |
| large-scale-text-editing | passed | passed | 7381 | 3351 | -54.60 | 1809 | 1417 | -21.67 | 48.88 | 57.40 | 17.42 | Dry dry_cache_split_unavailable |
| log-summary-date-ranges | passed | passed | 10015 | 6707 | -33.03 | 1479 | 1634 | 10.48 | 16.12 | 17.59 | 9.10 | Dry dry_cache_split_unavailable |
| multi-source-data-merger | passed | passed | 8159 | 5062 | -37.96 | 2121 | 2237 | 5.47 | 21.28 | 23.88 | 12.24 | Dry dry_cache_split_unavailable |
| polyglot-c-py | passed | passed | 10319 | 4912 | -52.40 | 4867 | 3571 | -26.63 | 56.38 | 34.90 | -38.10 | Dry dry_cache_split_unavailable |
| polyglot-rust-c | passed | passed | 8482 | 4928 | -41.90 | 3975 | 4403 | 10.77 | 66.94 | 36.75 | -45.09 | Dry dry_cache_split_unavailable |
| regex-chess | passed | passed | 24513 | 14863 | -39.37 | 12929 | 10579 | -18.18 | 1856.73 | 1216.20 | -34.50 | Dry dry_cache_split_unavailable |
| regex-log | passed | passed | 7295 | 3782 | -48.16 | 2491 | 2517 | 1.04 | 23.39 | 23.86 | 1.99 | Dry dry_cache_split_unavailable |

### codex / humaneval

| Task | Native result | Dry result | Native uncached input tokens | Dry uncached input tokens | Uncached input tokens difference (%) | Native output tokens | Dry output tokens | Output tokens difference (%) | Native time (s) | Dry time (s) | Time difference (%) | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| HumanEval/0 | passed | passed | 3029 | 2813 | -7.13 | 1517 | 1672 | 10.22 | 32.79 | 34.88 | 6.37 |  |
| HumanEval/33 | passed | passed | 2614 | 2786 | 6.58 | 967 | 1494 | 54.50 | 21.32 | 35.01 | 64.18 |  |
| HumanEval/66 | passed | passed | 3274 | 2588 | -20.95 | 1743 | 1600 | -8.20 | 37.09 | 34.27 | -7.60 |  |
| HumanEval/99 | passed | passed | 3570 | 3132 | -12.27 | 2331 | 1952 | -16.26 | 47.02 | 40.87 | -13.07 |  |
| HumanEval/132 | passed | passed | 4004 | 3151 | -21.30 | 2167 | 3298 | 52.19 | 44.59 | 65.89 | 47.77 |  |

### codex / terminal-bench-2.1

| Task | Native result | Dry result | Native uncached input tokens | Dry uncached input tokens | Uncached input tokens difference (%) | Native output tokens | Dry output tokens | Output tokens difference (%) | Native time (s) | Dry time (s) | Time difference (%) | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| cancel-async-tasks | passed | passed | 23194 | 33657 | 45.11 | 19004 | 21419 | 12.71 | 371.43 | 430.06 | 15.79 |  |
| circuit-fibsqrt | passed | passed | 22909 | 30954 | 35.12 | 16430 | 24189 | 47.22 | 593.14 | 507.75 | -14.40 |  |
| distribution-search | passed | passed | 7615 | 15017 | 97.20 | 5355 | 5375 | 0.37 | 112.17 | 109.13 | -2.70 |  |
| large-scale-text-editing | passed | passed | 20546 | 18522 | -9.85 | 14074 | 13773 | -2.14 | 323.24 | 369.67 | 14.36 |  |
| log-summary-date-ranges | passed | passed | 7718 | 21155 | 174.10 | 3818 | 2643 | -30.78 | 79.84 | 62.15 | -22.16 |  |
| multi-source-data-merger | passed | passed | 9529 | 7959 | -16.48 | 6350 | 5696 | -10.30 | 128.84 | 118.35 | -8.14 |  |
| polyglot-c-py | passed | passed | 29850 | 25389 | -14.94 | 15189 | 16258 | 7.04 | 307.40 | 330.27 | 7.44 |  |
| polyglot-rust-c | passed | passed | 23284 | 27536 | 18.26 | 20475 | 23138 | 13.01 | 413.37 | 482.52 | 16.73 |  |
| regex-chess | passed | passed | 47010 | 46100 | -1.94 | 36798 | 32357 | -12.07 | 720.35 | 668.20 | -7.24 |  |
| regex-log | passed | passed | 7953 | 8348 | 4.97 | 6965 | 7378 | 5.93 | 135.93 | 142.85 | 5.09 |  |

## Reruns

None

## 判讀限制

- 每題每模式只計一次嘗試，單題差異不能下結論。
- 兩種模式都使用乾淨 profile，數字代表經由 Drydock 的影響，不代表相對日常設定的節省。
- 結果只代表選定的題目，換一批題目，差異幅度可能不同。
- 各家的模型和 effort 不同，不能跨家比較總量。
- 快取讀取每多一輪對話就重複計算一次，計價通常也較低，所以快取、輸入與總量只供參考。
- 時間總和易受少數長題影響，應與逐題結果一併判讀。

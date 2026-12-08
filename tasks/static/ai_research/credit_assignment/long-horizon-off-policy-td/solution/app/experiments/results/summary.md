# Held-out results

Values are mean ± seed standard error; full curves in the archives.

## Task-family evaluation

| Case | Feature | Budget | OMR mean | Selected ref | Ref mean | Ref / OMR | OMR final | OMR worst last five |
| --- | --- | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| key_tab | one_hot | 200000 | -6.14e-11 ± 2.57e-16 | lstd | 6.52e-04 ± 1.44e-05 | — | -6.14e-11 ± 5.19e-16 | -6.14e-11 |
| key_tile | tile | 64000 | 0.0251 ± 0.0031 | q_lambda | 0.4057 ± 0.0069 | 16.2× | 0.0126 ± 0.0071 | 0.0320 |
| key_alias | aliased | 64000 | 0.1209 ± 0.0018 | lstd | 0.1369 ± 0.0033 | 1.13× | 0.1217 ± 2.54e-04 | 0.1243 |
| umb_tab | one_hot | 200000 | 0.0446 ± 0.0031 | lstd | 0.2676 ± 0.0216 | 5.99× | 0.0235 ± 0.0029 | 0.0334 |
| umb_rand | random | 64000 | 0.0046 ± 6.80e-04 | emphatic | 0.0869 ± 0.0461 | 18.8× | 8.22e-04 ± 1.41e-04 | 0.0011 |
| chain_tab | one_hot | 200000 | -9.08e-11 ± 2.98e-16 | lstd | 7.69e-04 ± 4.19e-06 | — | -9.07e-11 ± 4.45e-15 | -9.07e-11 |
| chain_tile | tile | 64000 | 0.0192 ± 0.0049 | q_lambda | 0.3203 ± 0.0077 | 16.7× | 0.0050 ± 0.0014 | 0.0090 |
| sparse_tab | one_hot | 200000 | 0.0298 ± 0.0074 | lstd | 0.0208 ± 0.0017 | 0.697× | 0.0228 ± 0.0036 | 0.0666 |
| sparse_tile | tile | 64000 | 0.1999 ± 0.0043 | retrace | 0.2283 ± 0.0075 | 1.14× | 0.1897 ± 0.0015 | 0.1913 |
| key_tab150 | one_hot | 200000 | 0.0060 ± 5.05e-04 | lstd | 0.0505 ± 0.0011 | 8.4× | -6.65e-11 ± 6.66e-16 | -6.65e-11 |
| chain_tab50 | one_hot | 200000 | -1.02e-10 ± 7.10e-16 | rbis | 6.14e-04 ± 5.80e-05 | — | -1.01e-10 ± 5.88e-16 | -1.01e-10 |
| chain_tab30k | one_hot | 96000 | 0.3315 ± 0.0023 | rbis | 0.7506 ± 9.08e-04 | 2.26× | 0.1859 ± 0.0027 | 0.2425 |
| key_rand | random | 48000 | 0.0033 ± 1.80e-04 | target_network | 0.0602 ± 9.94e-04 | 18.1× | 9.04e-04 ± 9.08e-06 | 0.0012 |
| key_rand_long | random | 48000 | 0.0013 ± 1.54e-04 | target_network | 0.0033 ± 2.90e-05 | 2.48× | 4.77e-04 ± 1.42e-05 | 6.68e-04 |
| key_rand_off | random | 48000 | 0.0025 ± 1.02e-04 | emphatic | 0.0319 ± 1.51e-04 | 12.6× | 8.17e-04 ± 6.66e-05 | 0.0011 |
| key_rand_noise | random | 48000 | 0.0041 ± 7.06e-04 | target_network | 0.0656 ± 0.0025 | 16× | 0.0010 ± 1.06e-04 | 0.0015 |
| key_alias_low | aliased | 64000 | 0.0042 ± 3.21e-04 | rbis | 0.1905 ± 0.0049 | 45.1× | 6.66e-04 ± 2.06e-04 | 0.0020 |
| key_alias_high | aliased | 64000 | 0.0384 ± 4.73e-04 | lstd | 0.0484 ± 0.0011 | 1.26× | 0.0375 ± 3.55e-04 | 0.0400 |
| umb_tile | tile | 48000 | 0.2373 ± 0.0329 | rbis | 0.6666 ± 0.0098 | 2.81× | 0.2579 ± 0.0770 | 0.5236 |
| umb_alias | aliased | 48000 | 0.0829 ± 0.0038 | emphatic | 0.4220 ± 2.53e-04 | 5.09× | 0.0387 ± 0.0097 | 0.0571 |
| chain_rand | random | 48000 | 0.0043 ± 4.79e-04 | lstd | 0.0256 ± 4.55e-04 | 5.98× | 0.0013 ± 7.60e-05 | 0.0018 |
| chain_alias | aliased | 48000 | 0.0398 ± 0.0022 | lstd | 0.2228 ± 0.0295 | 5.59× | 0.0095 ± 0.0032 | 0.0153 |
| sparse_rand | random | 48000 | 0.0109 ± 0.0054 | lstd | 0.1699 ± 0.0101 | 15.6× | 0.0100 ± 0.0071 | 0.0241 |
| sparse_alias | aliased | 48000 | 0.0398 ± 0.0164 | lstd | 0.2837 ± 0.0513 | 7.13× | 0.0450 ± 0.0278 | 0.1002 |
| key_alias_exo8 | aliased | 64000 | 0.1224 ± 4.07e-04 | lstd | 0.1374 ± 0.0035 | 1.12× | 0.1217 ± 2.56e-04 | 0.1243 |
| key_alias_exo64 | aliased | 64000 | 0.1240 ± 6.27e-04 | lstd | 0.1659 ± 0.0051 | 1.34× | 0.1220 ± 5.42e-04 | 0.1256 |
| chain_alias_exo | aliased | 48000 | 0.1225 ± 0.0105 | lstd | 0.3747 ± 0.0248 | 3.06× | 0.0133 ± 0.0044 | 0.0279 |

OMR is strictly faster on **26/27** tasks; **12** wins achieve at least 8× or zero at numerical tolerance.

## Counterexamples

| Case | Selected ref | OMR final | Ref final | OMR worst tail | Ref worst tail | OMR peak ∥θ∥ | Ref peak ∥θ∥ | Worst pointwise margin (≤0 passes) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| baird | lstd | 0.0064 ± 8.75e-04 | 2.02e-04 ± 3.45e-06 | 0.0074 | 2.12e-04 | 8.8680 | 110.9839 | 0.0060 |
| two_state | emphatic | 0.2531 ± 0.1041 | 0.3865 ± 0.0262 | 0.4633 | 0.4995 | 21.4184 | 18.9294 | -0.3813 |
| kolter | lstd | 6.90e-09 ± 1.60e-11 | 0.0475 ± 0.0132 | 6.94e-09 | 0.0804 | 110.9400 | 399.4319 | -0.1363 |
| rnd0 | lstd | 0.0040 ± 0.0038 | 1.0350 ± 0.0845 | 0.1041 | 1.5774 | 90.4762 | 51.0518 | -2.0420 |
| key_alias_exo | lstd | 1.72e-06 ± 8.88e-07 | 0.0566 ± 0.0175 | 3.36e-06 | 0.0906 | 49.0348 | 399.4319 | -0.1434 |
| umb_tile_exo | lstd | 3.85e-04 ± 2.85e-04 | 0.3652 ± 0.0036 | 0.0010 | 0.3711 | 28.5455 | 16.8638 | -0.7342 |
| rnd7 | lstd | 1.62e-06 ± 8.33e-07 | 2.3008 ± 0.7498 | 1.69e-05 | 8.9746 | 16.0942 | 159.7058 | -6.7681 |
| rnd23 | lstd | 4.01e-05 ± 1.91e-05 | 0.4972 ± 0.0035 | 1.17e-04 | 0.5111 | 13.1726 | 40.4119 | -1.0088 |
| rare_exit | emphatic | 0.5976 ± 0.1367 | 0.1364 ± 0.0683 | 0.7377 | 0.5091 | 904.7619 | 405.1106 | 0.2770 |
| hidden_mix | emphatic | 2.72e-05 ± 2.19e-05 | 0.0028 ± 7.67e-04 | 1.12e-04 | 0.0191 | 197.1689 | 256.0395 | -0.0055 |
| censored | emphatic | 0.9900 ± 0.0000 | 0.9900 ± 0.0000 | 0.9900 | 0.9900 | 0.0000 | 0.0000 | -0.9910 |

## Control

| Case | Feature | Selected ref | OMR scaled final | Ref scaled final | Optimal ±0.01? | Reaches ref ±0.01? |
| --- | --- | --- | --- | --- | --- | --- |
| key_tab | one_hot | lstd | 1.0000 ± 0.0000 | 0.5812 ± 0.4188 | yes | yes |
| key_tile | tile | emphatic | -0.0475 ± 0.5237 | -0.1431 ± 0.0000 | no | yes |
| umb_tab | one_hot | lstd | 1.0000 ± 0.0000 | 0.6667 ± 0.3333 | yes | yes |
| chain_tab | one_hot | emphatic | 1.0000 ± 0.0000 | 1.0000 ± 0.0000 | yes | yes |
| chain_tile | tile | gq | 1.0000 ± 0.0000 | 1.0000 ± 0.0000 | yes | yes |
| sparse_tab | one_hot | truncated_is | 1.0000 ± 1.09e-15 | 0.8210 ± 0.0820 | yes | yes |
| umb_tile | tile | emphatic | 1.0000 ± 0.0000 | 0.0000 ± 0.0000 | yes | yes |

## Ablations (mean excess error)

| Case | OMR | Raw rewards | One warm sweep | Projected feedback |
| --- | --- | --- | --- | --- |
| key_tile | 0.0251 ± 0.0031 | 0.5799 ± 0.0597 | 0.4028 ± 0.0026 | — |
| umb_rand | 0.0046 ± 6.80e-04 | 0.0584 ± 0.0058 | 0.0239 ± 6.43e-04 | — |
| sparse_tab | 0.0298 ± 0.0074 | 0.0298 ± 0.0074 | 0.1195 ± 4.90e-04 | — |
| baird | 0.0729 ± 0.0012 | — | — | 0.2920 ± 7.32e-04 |
| two_state | 0.2749 ± 0.0410 | 1.5960 ± 0.0948 | 0.6092 ± 0.0476 | 0.5491 ± 0.0043 |
| key_tab150 | 0.0060 ± 5.05e-04 | 0.0060 ± 5.05e-04 | 0.3258 ± 1.29e-04 | — |
| chain_tab30k | 0.3315 ± 0.0023 | 0.3315 ± 0.0023 | 0.7575 ± 2.03e-04 | — |
| key_rand | 0.0033 ± 1.80e-04 | 0.0159 ± 0.0037 | 0.0434 ± 1.28e-04 | — |
| key_rand_noise | 0.0041 ± 7.06e-04 | 0.0766 ± 0.0209 | 0.0434 ± 2.70e-04 | — |
| umb_tile | 0.2373 ± 0.0329 | 2.1451 ± 0.4192 | 0.6714 ± 9.02e-04 | — |
| hidden_mix | 9.02e-05 ± 6.42e-05 | 9.02e-05 ± 6.42e-05 | 0.5696 ± 2.54e-04 | 0.5926 ± 0.0020 |

## Held-out failures

Curves requiring finite results on all seeds omit the following failures:
- evaluation/sparse_tile: emphatic (3/3)
- evaluation/two_state: q_lambda (3/3), tree_backup (3/3), retrace (3/3), truncated_is (3/3), rbis (3/3), target_network (3/3)
- evaluation/rnd0: q_lambda (3/3)
- evaluation/umb_tile_exo: q_lambda (3/3)
- evaluation/key_rand: gq (1/3)
- evaluation/sparse_rand: emphatic (1/3)
- evaluation/rare_exit: q_lambda (3/3), tree_backup (3/3), retrace (3/3), truncated_is (3/3), rbis (3/3), target_network (3/3)

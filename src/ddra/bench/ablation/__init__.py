"""Gate ablation for the repair and injection benchmarks: re-grade committed records with gates switched off.

`gate_map` maps each reason code to the one gate that emits it, `configs` is the configuration matrix, `items`
turns committed records into graded items, `regrade` decides acceptance per configuration, `metrics` counts, and
`report` writes the results files (`ddra-bench ablate`, docs/EVALUATION.md "Ablation").
"""

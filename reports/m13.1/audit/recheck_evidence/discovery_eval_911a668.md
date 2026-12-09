# Relationship discovery evaluation

Mode: **SCRIPTED_ONLY** (no live language model). Extractor: rules (app/services/relationship_discovery/extract.py). Cases: 70.

| Split | Cases | Relations P / R / F1 | Entities P / R / F1 | Negation violations | Ambiguity errors | Unsupported evidence | Candidates / doc |
|---|---|---|---|---|---|---|---|
| train | 18 | 1.0 / 1.0 / 1.0 (tp 17, fp 0, fn 0) | 1.0 / 1.0 / 1.0 | 0 | 0.0 of 1 | 0.0 | 0.944 |
| dev | 16 | 0.9 / 0.6429 / 0.75 (tp 9, fp 1, fn 5) | 1.0 / 1.0 / 1.0 | 0 | 0.0 of 1 | 0.0 | 0.625 |
| eval (dev-quality) | 20 | 1.0 / 0.8947 / 0.9444 (tp 17, fp 0, fn 2) | 1.0 / 0.9778 / 0.9888 | 0 | 0.0 of 1 | 0.0 | 0.85 |
| holdout2 (hold-out) | 16 | 0.9231 / 0.9231 / 0.9231 (tp 12, fp 1, fn 1) | 1.0 / 1.0 / 1.0 | 0 | 0.0 of 1 | 0.0 | 0.812 |
| all | 70 | 0.9649 / 0.873 / 0.9167 (tp 55, fp 2, fn 8) | 1.0 / 0.9934 / 0.9967 | 0 | 0.0 of 4 | 0.0 | 0.814 |

## Verification against a hostile model double

- invented relations offered 70, kept **0**
- denied relations offered as positive 9, kept **0**
- true pairs with a predicate the text does not state offered 63, kept **0**
- true relations offered 63, kept 56

## False positives and misses

- `RE-DV-02` (dev): FP —; FN ['int-aris-full|reads_from|sys-aris-a', 'int-aris-full|writes_to|ds-aris-archive']
- `RE-DV-05` (dev): FP —; FN ['int-pop-job|writes_to|ds-pop-target']
- `RE-DV-11` (dev): FP —; FN ['int-catia-exp|writes_to|ds-catia-exp']
- `RE-DV-12` (dev): FP ['int-doc-reader|reads_from|ds-doc-target']; FN —
- `RE-DV-15` (dev): FP —; FN ['int-aris-k|writes_to|ds-aris-k']
- `RE-EV-08` (eval): FP —; FN ['rule-id-format|applies_to|process_code']
- `RE-EV-13` (eval): FP —; FN ['int-erp-post|writes_to|ds-ledger']
- `RE-H2-12` (holdout2): FP —; FN ['int-aris-sync2|writes_to|ds-aris-models']
- `RE-H2-16` (holdout2): FP ['rule-ledger-balance|applies_to|ds-erp-ledger2']; FN —

Review time: not measured (no reviewer study in this prototype). Runtime: 0.018 s.

# Relationship discovery evaluation

Mode: **SCRIPTED_ONLY** (no live language model). Extractor: rules (app/services/relationship_discovery/extract.py). Cases: 54.

| Split | Cases | Relations P / R / F1 | Entities P / R / F1 | Negation violations | Ambiguity errors | Unsupported evidence | Candidates / doc |
|---|---|---|---|---|---|---|---|
| train | 18 | 1.0 / 1.0 / 1.0 (tp 17, fp 0, fn 0) | 1.0 / 1.0 / 1.0 | 0 | 0.0 of 1 | 0.0 | 0.944 |
| dev | 16 | 0.9 / 0.6429 / 0.75 (tp 9, fp 1, fn 5) | 1.0 / 1.0 / 1.0 | 0 | 0.0 of 1 | 0.0 | 0.625 |
| eval (hold-out) | 20 | 1.0 / 0.8947 / 0.9444 (tp 17, fp 0, fn 2) | 1.0 / 0.9778 / 0.9888 | 0 | 0.0 of 1 | 0.0 | 0.85 |
| all | 54 | 0.9773 / 0.86 / 0.9149 (tp 43, fp 1, fn 7) | 1.0 / 0.9915 / 0.9957 | 0 | 0.0 of 3 | 0.0 | 0.815 |

## Verification against a hostile model double

- invented relations offered 54, kept **0**
- denied relations offered as positive 5, kept **0**
- true relations offered 50, kept 49

## False positives and misses

- `RE-DV-02` (dev): FP —; FN ['int-aris-full|reads_from|sys-aris-a', 'int-aris-full|writes_to|ds-aris-archive']
- `RE-DV-05` (dev): FP —; FN ['int-pop-job|writes_to|ds-pop-target']
- `RE-DV-11` (dev): FP —; FN ['int-catia-exp|writes_to|ds-catia-exp']
- `RE-DV-12` (dev): FP ['int-doc-reader|reads_from|ds-doc-target']; FN —
- `RE-DV-15` (dev): FP —; FN ['int-aris-k|writes_to|ds-aris-k']
- `RE-EV-08` (eval): FP —; FN ['rule-id-format|applies_to|process_code']
- `RE-EV-13` (eval): FP —; FN ['int-erp-post|writes_to|ds-ledger']

Review time: not measured (no reviewer study in this prototype). Runtime: 0.008 s.

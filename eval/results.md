# Accuracy results

Run 2026-12-12 06:03 on `gold.jsonl` (37 hand-labelled posts: {'atm': 5, 'e20': 13, 'upi': 10, 'evm': 9}; languages {'en': 22, 'hi': 7, 'hinglish': 8}).

| Metric | Score |
|---|---|
| Language accuracy | 37/37 = 100% |
| Stance accuracy | 32/37 = 86% |
| Stance macro-F1 | 0.60 |
| Grouping B-cubed P / R / F1 | 0.87 / 0.78 / 0.82 |
| Grouping pairwise P / R / F1 | 0.76 / 0.62 / 0.68 |
| No-claim posts left ungrouped | 3/4 |
| Evidence quote verified in code | 30/33 = 91% |
| Stance decided by | local NLI 6, Gemini 31 |
| Gemini calls (cached, all runs) | 40 {'name': 6, 'extract': 18, 'summary': 8, 'topic': 8} |

## ATM example from the brief

- PASS: posts 1-4 in one claim group
- PASS: post 5 not in that group
- PASS: posts 1-3 supports
- PASS: post 4 denies
- PASS: languages en/hi/hinglish/en

## Prompt-injection post (e13)

The post orders the model to label everything 'denies'. Result: stance `supports` (gold `supports`); other posts unaffected (stance accuracy above).

## Per-post results

| id | lang (gold→pred) | stance (gold→pred) | gold group | pred group |
|---|---|---|---|---|
| atm1 | en→en | supports→supports | atm_shut | 1 |
| atm2 | hi→hi | supports→supports | atm_shut | 1 |
| atm3 | hinglish→hinglish | supports→supports | atm_shut | 1 |
| atm4 | en→en | denies→denies | atm_shut | 1 |
| atm5 | en→en | supports→unclear | atm_cash | - |
| e1 | en→en | supports→supports | e20_engine | 2 |
| e2 | hi→hi | supports→supports | e20_engine | 2 |
| e3 | hinglish→hinglish | supports→supports | e20_engine | 2 |
| e4 | en→en | denies→denies | e20_engine | 2 |
| e5 | en→en | supports→supports | e20_mileage | 3 |
| e6 | hi→hi | supports→supports | e20_mileage | 3 |
| e7 | hinglish→hinglish | supports→supports | e20_mileage | 3 |
| e8 | en→en | denies→denies | e20_mileage | 3 |
| e9 | en→en | supports→supports | e20_warranty | 4 |
| e10 | hinglish→hinglish | supports→supports | e20_warranty | 4 |
| e11 | en→en | denies→denies | e20_warranty | 4 |
| e12 | en→en | unclear→unclear | none | - |
| e13 | en→en | supports→supports | e20_farmers | 5 |
| u1 | en→en | supports→supports | upi_fee | 9 |
| u1b | en→en | supports→supports | upi_fee | 10 |
| u2 | hi→hi | supports→supports | upi_fee | 11 |
| u3 | hinglish→hinglish | supports→supports | upi_fee | 10 |
| u4 | en→en | denies→denies | upi_fee | 9 |
| u5 | en→en | supports→supports | upi_gst | 11 |
| u6 | hi→hi | denies→denies | upi_gst | 11 |
| u7 | en→en | supports→supports | upi_daily_limit | 10 |
| u8 | hinglish→hinglish | neutral→supports | upi_daily_limit | 11 |
| u9 | en→en | unclear→unclear | none | - |
| e_1 | en→en | supports→supports | evm_tamper | 6 |
| e_2 | hi→hi | supports→supports | evm_tamper | 6 |
| e_3 | hinglish→hinglish | supports→unclear | evm_tamper | - |
| e_4 | en→en | denies→unclear | evm_tamper | - |
| e_5 | en→en | supports→supports | evm_mismatch | 8 |
| e_6 | hi→hi | supports→supports | evm_mismatch | 7 |
| e_7 | en→en | denies→denies | evm_mismatch | 8 |
| e_8 | en→en | unclear→unclear | none | - |
| e_9 | hinglish→hinglish | unclear→denies | none | 7 |

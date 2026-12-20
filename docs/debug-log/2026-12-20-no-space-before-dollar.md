---
date: 2026-12-20
platform: shared
environment: Sabich (Rolling) v2.6 to v6.51, sherpa-onnx offline transducer
component: desktop/hebrish/engine.py, android/core/.../Transcriber.kt
affected: "desktop <= 1.055, android <= 1.042"
fixed_in: "unreleased (next desktop and Android releases)"
status: fixed
---

# No space before a dollar amount ("let's say$400")

## Symptom
The amount is formatted correctly, but is often glued to the word before: `say$400`, `under$200`, `$100,$150`.

## Cause
The model's BPE vocabulary (`tokens.txt`) has `$`, `€` and `£` only as bare pieces; there is no `▁$`. Ordinary
words carry their space in their first piece, but an amount needs a separate `▁` token before the sign, and
greedy decoding sometimes skips it. The app joins pieces as they come, so the space is missing.

## How it was found
- `grep '[$€£]' tokens.txt` (v6.51): `$ 888`, `£ 895`, `€ 919`, and a lone `▁ 819`.
- Maintainer's desktop history: 27 glued amounts from 2026-11-02 to 2026-12-20, alongside many correct ones
  from the same model versions, so it is intermittent and not new in one release.

## Ruled out
- Training text: the prompts have over 12,000 correctly spaced amounts; the only glued ones are `CA$`, `HK$`.
- App code: the decode paths only strip the ends and replace `<unk>`.

Inferred, not replayed: no affected take had kept audio, so the skipped `▁` was not seen in a token dump.

## Fix
`engine.space_currency` / `Transcriber.spaceCurrency` add the space after a letter or `,.;:!?`, on every decode
path (`model_text` / `modelText`). `US$`, `CA$`, `AU$`, `NZ$`, `HK$`, `SG$` stay whole. A sign after a digit is
left alone (`10$`). The rule never looks past the sign, so streaming text still only appends.
Checked by `test_space_before_a_currency_sign` and `CurrencySpaceTest`.

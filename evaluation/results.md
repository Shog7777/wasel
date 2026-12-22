# Evaluation results

Model: `gemini-3.5-flash-lite` (via generativelanguage.googleapis.com). Run on 2026-12-22. The labels were written by me before the run, and the test sets are small.

## 1. Triage: does the chat go to a person when it should?

- 36 customer messages (Arabic dialect and English).
- Handoff decision right: **36/36**.
- Needed a person but was not handed off: **0** of 14.
- Handed off without need: **0**.
- Topic right (shipment, policy, person, other): 36/36.

## 2. Answers: are the facts right?

- 22 questions about four test shipments and the policies.
- Every check passed (facts, language, handoff): **21/22**.
- Facts right: 21/22. Language right: 22/22. Handoff right: 22/22.

| Question | Reply | Failed |
|---|---|---|
| كم سعر الشحن من الرياض للدمام لو الوزن 8 كيلو؟ | هلا بك يا الغالي، سعر الشحن بين المدن الرئيسية مثل الرياض والدمام هو 25 ريال للشحنات حتى 5 كجم، وكل كيلو إضافي بـ 3 ريال وشامل ضريبة القيمة المضافة. | facts_ok |

## 3. Operations agent: right next step?

- 12 shipments (late, stuck, failed delivery).
- Action I would accept: **12/12** (the model's own choice; 0 answers could not be read and went to the rule-based fallback, counted as wrong).
- Writer guard: 0 of 12 drafted emails were replaced by the template (the model added a number that was not in the facts, or returned bad JSON).

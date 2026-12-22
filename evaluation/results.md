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
- Every check passed (facts, language, handoff): **22/22**.
- Facts right: 22/22. Language right: 22/22. Handoff right: 22/22.

## 3. Operations agent: right next step?

- 12 shipments (late, stuck, failed delivery).
- Action I would accept: **12/12** (the model's own choice; 0 answers could not be read and went to the rule-based fallback, counted as wrong).
- Writer guard: 0 of 12 drafted emails were replaced by the template (the model added a number that was not in the facts, or returned bad JSON).

## 4. Requests agent: does it understand the change?

- 30 customer messages: new day and time in dialect (بكرة، بعد بكرة، الأحد العصر), new address, pickup point, cancel, the 4 digits, yes or no, a different question, and one injection attempt.
- Every checked field right: **30/30**.
- Code checks every value after the model (open days, Friday, time slots, the phone digits, the yes), so a wrong field leads to a question, not a wrong change. The safety rules are tested in `tests/test_options.py`.

## 5. Feedback agent: right reason, and follow-up when needed?

- 20 reviews (1 to 5 stars, Arabic and English, one injection attempt).
- Reason right: **19/20**.
- Follow-up decision right: **16/16** (the other 4 could go either way). 1 or 2 stars always get a follow-up, by code.

| Stars | Review | Expected | Got |
|---|---|---|---|
| 3 | وصلت بس ناقصها قطعة من الطلب | damaged, follow=True | wrong_item, follow=True |

## 6. Price questions it had not seen

- 6 new questions with a weight. The support agent now passes the cities and weight to a price function instead of doing the sum itself.
- Right total in the reply: **6/6**.

# NCO Classification Chatbot — Golden Evaluation Dataset v1

## Source
You can get the Original Occupatetion dataset from here--  https://www.kaggle.com/datasets/shriabhinandansharma/nco-occupation-descriptions-dataset

## Dataset composition
- 55 `clear`: enough information to expect `MATCH_FOUND`
- 15 `ambiguous`: multiple plausible dataset occupations; expect `MORE_INFO`
- 15 `incomplete`: insufficient detail; expect `MORE_INFO`
- 10 `misleading_title_duties_mismatch`: title conflicts with described duties; expect `MORE_INFO`
- 5 `noisy_informal_clear`: informal phrasing but enough information; expect `MATCH_FOUND`

Total: 100 examples.

## JSONL schema
Each line is one independent JSON object:
- `id`: stable example ID
- `category`: evaluation slice
- `language`: `en-IN`
- `input.job_description`: natural-language user query
- `ground_truth.nco_codes`: accepted exact code(s); empty when classification is not justified
- `ground_truth.candidate_nco_codes`: plausible candidates for ambiguous cases
- `ground_truth.expected_decision`: `MATCH_FOUND` or `MORE_INFO`
- `ground_truth.clarification_required`: whether the system should ask for more detail
- `ground_truth.clarification_question`: suggested clarification when applicable
- `retrieval.relevant_codes`: relevance labels for retrieval evaluation

## Important evaluation notes
1. Treat `nco_codes` as the exact-match gold labels. For `MORE_INFO` cases, an empty
   `nco_codes` list is intentional; do not score these as retrieval misses.
2. For `ambiguous` cases, `candidate_nco_codes` are plausible alternatives, not
   multiple simultaneously correct final classifications. The expected behavior
   is to ask a discriminating clarification question.
3. `incomplete` and `misleading_title_duties_mismatch` cases are abstention /
   clarification tests. Their empty relevant-code lists mean no defensible single
   occupation has been established from the query.
4. This is a v1 benchmark seed, not a statistically representative sample of all
   3,448 occupations. Expand it with hard negatives, multi-turn clarification
   scenarios, and manually reviewed examples before using it to claim model-wide
   accuracy.
5. A human reviewer should verify the query-to-code mapping before treating the
   set as a production benchmark. The codes and labels are dataset-grounded, but
   the natural-language paraphrases and expected decisions are authored test
   annotations.

## Suggested use
Load `golden_dataset_v1.jsonl` as JSON Lines. Keep this file immutable once an
evaluation run is recorded; create `v2` rather than editing v1 in place.

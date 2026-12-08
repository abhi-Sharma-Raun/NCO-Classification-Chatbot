# NCO Conversational Evaluation Dataset v1

## Format

The dataset is JSONL: one complete conversation per line.

- `id`: unique conversation ID.
- `pair_group_id`: shared occupational-pair group. Keep all rows with the same group together when creating train/dev/test splits.
- `scenario_variant`: conversational pattern.
- `category`: evaluation category.
- `language`: `en-IN`.
- `conversation`: ordered user messages only. The chatbot under test must generate its own assistant responses.
- `ground_truth.checkpoints`: one expected state after each user message, keyed by `after_user_turn`.
- `ground_truth.expected_final_decision`: expected final Analyzer decision.
- `ground_truth.nco_codes` / `occupation_titles`: expected final classification, empty when the conversation should remain unresolved.
- `source.occupation_records`: source-grounded occupation code/title/description excerpts for candidate roles.

## Categories

- `clarification_resolution`: one clarification resolves the initial ambiguity.
- `multi_step_clarification`: an initially vague answer is followed by enough detail to resolve the case.
- `correction_and_revision`: the user adds or corrects a key detail.
- `terse_contextual_followup`: a short follow-up must be interpreted using prior context.
- `multi_role_primary_duty_unresolved`: user reports both roles without identifying a primary one; do not force a code.
- `unresolved_after_clarification`: user cannot provide the distinguishing information; remain in `MORE_INFO`.
- `insufficient_occupational_information`: broad designation/workplace only; do not invent candidate occupations.

## Counts

- 100 conversations
- 25 grounded occupation-pair groups plus 5 no-candidate information-deficit groups
- 85 resolved conversations (`MATCH_FOUND`)
- 15 unresolved conversations (`MORE_INFO`)
- 2–3 user messages per conversation; maximum is 3

## Important evaluation guidance

1. Run each conversation sequentially in a fresh chatbot session.
2. After every user message, compare the chatbot's current decision and candidate/final codes with the matching checkpoint.
3. For `MORE_INFO`, evaluate clarification quality semantically; do not require exact wording.
4. For `MATCH_FOUND`, compare final NCO codes exactly and verify code/title consistency against the occupation catalog.
5. Do not treat an unresolved example as a failure merely because it has no final code. Guessing a code in those cases should be penalized.
6. The same occupational pair appears in multiple conversational variants. Do not randomly split rows across benchmark partitions; split by `pair_group_id` to avoid leakage.
7. The code/title references are validated against the supplied 3,448-row `EmbeddingsV-0.2.csv`. The scenario labels, candidate-pair suitability and expected conversation decisions are draft annotations and should receive human review before being treated as a final benchmark.

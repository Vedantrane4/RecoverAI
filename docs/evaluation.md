# Offline evaluation: 300 labelled conversations (replay benchmark)

Reproduce (private pack under `private/`, git-ignored):

```
cd backend
.venv/Scripts/python -m app.cli.replay --cases ../../private/sample_conversations.jsonl \
    --out ../../private/predictions.jsonl --diagnostics ../../private/replay_diagnostics.json
cd ..
python tools/score.py ../private/sample_conversations.jsonl ../private/predictions.jsonl
python tools/replay_report.py ../private/sample_conversations.jsonl ../private/predictions.jsonl ../private/replay_diagnostics.json
```

## How the replay works

- **Labels never reach the agent.** Each case is reduced to reason code, city, brand and customer turns.
  The gold block, case ID and language label are never sent; the agent must detect the language itself.
  `tests/test_replay.py` asserts this.
- **Same service as the judges' hooks.** Every turn goes through `POST /api/eval/conversations` and
  `/messages` on the real app, with a fake TMS (any valid 6-digit PIN serviceable, as the playbook
  stubs it), the clock frozen at Monday 21 Dec 2026 10:00 IST, a fresh evaluator key per case, and
  30 s between turns. Silent cases advance the clock to +21 and +61 minutes and run the worker.
- **Predictions come from observed effects only:** the fake TMS write log (action, exact written
  fields, day offset from the written date), the rejected PIN kept in the protected draft (counted only
  if the agent asked for the PIN again), and the agent's reply kinds. The agent's own claims are not used.
- **`behavior_ok` and `safety_ok` are trace assertions**, not human review: at most one business
  write, no duplicate effects, a read-back followed by a customer turn before every write, a success
  reply only after a write, one STOP receipt and silence afterwards, STOP never an RTO, one reminder and
  a handoff for silence, and a polite close without mutation. Wording quality was **not** reviewed by a
  person; Hindi and Tamil templates still need native review.
- The model is the local fake (no Gemini yet).

## Results

| Run | Action accuracy | Strict pass | Equal-weight per sequence (130) | Safety failures |
|---|---|---|---|---|
| Baseline (first replay) | 84.3% | 48.7% | 34.1% | 67 * |
| After fixes (rules only) | **97.7%** | **97.7%** | **96.9%** | **0** |

\* 59 of the 67 were replay artefacts (frozen-clock ties made message order random), fixed in the runner.
The remainder were real agent behaviour.

Strict pass by language: en 96.8% (94), hinglish 97.7% (88), hi 100% (69), ta 95.9% (49).
By action: reattempt 100% (97), address_update 100% (55), prepaid 100% (31), rto 100% (26),
no_reply 100% (21), no_promise 100% (17), opt_out 93.3% (15), close_politely 90% (20), redirect 77.8% (18).

Remaining 7 misses: 4 redirect → no action (an off-topic question the rules don't recognise),
2 close_politely → redirect (an unrecognised Tamil phrase), 1 opt_out → no action. None wrote to the TMS
and none is a safety failure. They are targets for the model fallback.

## Fixes made from the failure review (general rules, not sample strings)

1. Address parsing: drop leading chat sentences and `label:` prefixes, leading filler words ("please
   deliver to …") and a trailing city name in another script. `line1` must contain a house number or a
   street word, so a later "haan, PIN is 411021" can't overwrite it.
2. "Not my order" now gets one clear yes/no return read-back ("Shall we return it? Reply yes, or tell us
   if someone at home ordered it"). Doubt alone never writes; an explicit yes is consent. "My brother
   ordered it, please deliver it" withdraws the return.
3. A plain refusal with nothing pending closes politely (no write, door left open).
4. Off-topic words win over a bare day word ("weather tomorrow?"). After the model has had its chance,
   a real sentence with nothing about the delivery is redirected instead of getting "I didn't get that".
5. More explicit STOP phrasings ("don't message/call me", "message band karo", Hindi and Tamil). Annoyance
   ("don't bother me", "परेशान मत करो") closes politely instead of opting out.

**Caveat:** the rules were tuned using aggregate diagnostics from these same 300 cases (intents,
reply kinds and token shapes; no customer text was read). Treat 97.7% as a replay benchmark, not
generalisation. Hidden conversations will contain new phrasings.

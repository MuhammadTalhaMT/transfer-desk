# NL-to-Spec eval, offline reader

Run 2026-11-26 14:10 UTC. Reader: `backend/agent/offline_parse.py` (pattern matching, model `offline-rules`, no API calls, cost $0). Decision date 2022-07-01, Transfermarkt snapshot ending 2026-06-12. Same scoring as `tda eval` (`evals/run_eval.py` `score_case`), after the validator.

The offline reader's rules were developed against `evals/nl_to_spec.jsonl` only, so its score on that set is in-sample and says little about phrasings it has not seen. `evals/nl_to_spec_heldout.jsonl` and `evals/nl_to_spec_blind_v2.jsonl` were not read while the rules were written and were scored once, after the rules were final, with no tuning afterwards. For comparison, the live Claude reader scores 258/258 fields and 33/33 cases on `evals/nl_to_spec.jsonl` (`reports/eval.md`).

| Set | Field accuracy | Cases fully correct |
|---|---|---|
| `evals/nl_to_spec.jsonl` | 258/258 (100.0%) | 33/33 |
| `evals/nl_to_spec_heldout.jsonl` | 186/221 (84.2%) | 16/30 |
| `evals/nl_to_spec_blind_v2.jsonl` | 185/224 (82.6%) | 11/30 |

## `evals/nl_to_spec.jsonl`

**Field accuracy: 258/258 (100.0%).** Cases fully correct: 33/33.

| Field | Correct | Accuracy |
|---|---|---|
| problem_type | 27/27 | 100.0% |
| slots | 27/27 | 100.0% |
| budget_eur | 27/27 | 100.0% |
| age_min | 24/24 | 100.0% |
| age_max | 24/24 | 100.0% |
| foot | 24/24 | 100.0% |
| target_league | 33/33 | 100.0% |
| source_leagues | 26/26 | 100.0% |
| status | 33/33 | 100.0% |
| proxy_offered | 2/2 | 100.0% |
| applied_from_memory | 2/2 | 100.0% |
| max_non_eu | 5/5 | 100.0% |
| squad_places_free | 3/3 | 100.0% |
| similar_to | 1/1 | 100.0% |

### Misses

None.

## `evals/nl_to_spec_heldout.jsonl`

**Field accuracy: 186/221 (84.2%).** Cases fully correct: 16/30.

| Field | Correct | Accuracy |
|---|---|---|
| problem_type | 28/30 | 93.3% |
| slots | 24/29 | 82.8% |
| budget_eur | 26/27 | 96.3% |
| age_min | 18/18 | 100.0% |
| age_max | 20/25 | 80.0% |
| foot | 17/20 | 85.0% |
| target_league | 15/19 | 78.9% |
| source_leagues | 10/19 | 52.6% |
| status | 24/30 | 80.0% |
| proxy_offered | 3/3 | 100.0% |
| similar_to | 1/1 | 100.0% |

Cases added with the style feature (not in the figures above): field accuracy 16/17 (94.1%), fully correct 1/2.

### Misses

| Tag | Request | Wrong fields (got) |
|---|---|---|
| sign_one | Chief scout here. We want an inverted winger for the right side, so left-footed, under 25. Up to €15m. Has to be Bundesliga based. | slots=[]; target_league='L1'; source_leagues=[]; status='unsupported' |
| sign_one | Buscamos un lateral derecho, diestro, de 25 años o menos, con un presupuesto máximo de 4 millones de euros. Que juegue ahora mismo en la Primeira Liga. | slots=[]; age_max=None; foot=None; target_league='PO1'; source_leagues=[] |
| sign_one | Our number one has retired. Need a new GK, right footed, over 28 so he has some experience, budget €2.5m, coming from the Prem. | source_leagues=[] |
| sign_one | Want a 10 currently playing in Ligue Un. Two-footed, between 21 and 25, three million euros max. | budget_eur=0 |
| sign_one | Lookng for a centre half, rigth footed, no oldr than 24, budjet 6m. no league preferance | age_max=None; foot=None; status='needs_clarification' |
| sign_one | Precisamos de um médio centro (um 8), canhoto, com no máximo 26 anos, orçamento de 5 milhões de euros, que jogue no Brasileirão. | slots=[]; age_max=None; foot=None; target_league='BRA1'; source_leagues=[] |
| squad_fill | Two CBs and a RB this window, combined budget €20m, no more than one over 29. All three from the Prem. | source_leagues=[] |
| squad_fill | Lost three starters in the summer. We want a LB, a CM and a LW, all left-footed, shared budget of 25,000,000 EUR, no more than one over 29. | status='needs_clarification' |
| squad_fill | 2 strikers please, budget 10m total, both between 23 and 28, Eredivisie only. | target_league='NL1'; source_leagues=[]; status='ok' |
| squad_fill | Necesitamos dos extremos, uno por cada banda (extremo izquierdo y extremo derecho), presupuesto conjunto de 16 millones de euros, menores de 24 años. | problem_type='sign_one'; slots=[]; age_max=None; status='needs_clarification' |
| ambiguous | Looking for a CM, £10m max, no older than 25, playing in the Prem. | source_leagues=[] |
| style | Want a CF who plays like Haaland. Budget 30m, under 25. | status='unsupported' |
| hard | Shortlist me some strikers. We are only buying one though. 20m, between 24 and 28, from the Prem. | problem_type='squad_fill'; slots=[Centre-Forward x2]; source_leagues=[] |
| hard | Summer window 2022. We want a GK born in 2000 or later, budget 2m euros, left foot, from the Primeira. | age_max=None; source_leagues=[] |
| similar_to (added with style) | a box-to-box 8 like N'Golo Kante, up to 10m | similar_to=None |

## `evals/nl_to_spec_blind_v2.jsonl`

**Field accuracy: 185/224 (82.6%).** Cases fully correct: 11/30.

| Field | Correct | Accuracy |
|---|---|---|
| problem_type | 27/28 | 96.4% |
| slots | 19/24 | 79.2% |
| budget_eur | 20/22 | 90.9% |
| age_min | 17/21 | 81.0% |
| age_max | 18/23 | 78.3% |
| foot | 17/20 | 85.0% |
| target_league | 20/22 | 90.9% |
| source_leagues | 14/20 | 70.0% |
| status | 21/30 | 70.0% |
| proxy_offered | 2/4 | 50.0% |
| applied_from_memory | 10/10 | 100.0% |

Cases added with the style feature (not in the figures above): field accuracy 22/22 (100.0%), fully correct 3/3.

### Misses

| Tag | Request | Wrong fields (got) |
|---|---|---|
| sign_one | Looking for a no.9. We play in the Eredivisie. €6.5m is the limit and he needs to be 21-26 yrs old. | age_min=None; age_max=None |
| sign_one | keeper wanted, over 28 and no older then 33, max 4 mil euros, must be playing in Belgium right now | budget_eur=0; age_max=None; source_leagues=[]; status='needs_clarification' |
| sign_one | Buscamos un pivote defensivo para el primer equipo; competimos en LaLiga. Menor de 27 años, hasta 15 millones de euros, y que juegue actualmente en la Liga Portugal. | slots=[]; age_max=None; source_leagues=[]; status='needs_clarification' |
| sign_one | RW needed, lefty, 20m ceiling, U23. we're a Ligue 1 club | foot=None |
| sign_one | Hi both, the board signed off on a number 10 this morning. Hard ceiling of 9.5M EUR, aged 24 to 28, and he must be currently playing in the German Bundesliga or the Austrian Bundesliga. Thanks, M. | source_leagues=[A1] |
| sign_one | lookng for a right back, bugdet 2.5 milion euro, max age 26, righ footed | budget_eur=2; foot=None; status='needs_clarification' |
| sign_one | Cerchiamo un esterno di centrocampo sinistro (non un'ala) per la nostra squadra, che gioca in Serie A. Budget massimo 8 milioni di euro, età non superiore a 24 anni, mancino. | slots=[]; age_max=None; foot=None; status='needs_clarification' |
| sign_one | CM. €1.2m. 20 to 24. Any league is fine. | age_min=None; age_max=None |
| squad_fill | Need two centre halves and a holdng mid this window. €30m for the three combined, all of them under 31 and no more than one over 29. | slots=[Centre-Back x2] |
| squad_fill | two fullbacks, one for each side. sharred pot of 9 million euros. max one player over 29 between them | slots=[]; status='needs_clarification' |
| squad_fill | We need two wide forwards, one left and one right, plus a striker. 18 million euros for all three. We play in the Eredivisie, and at most one of the three can be over 29. | slots=[Centre-Forward x1]; age_min=30; status='needs_clarification' |
| squad_fill | a 6 and an 8 please, 5m between them, both under 26, playing in the Danish or Swedish top flight | source_leagues=[] |
| squad_fill | Good afternoon. As a Premier League club we are rebuilding the back line and need three centre-backs within a combined budget of €45,000,000. No more than one of the three may be aged 30 or above. Regards, Recruitment | age_min=30 |
| squad_fill | 2 strikers, 10m total, happy to take a veteran but max 1 over 29, both need to be at clubs in Portugal or Turkey right now | source_leagues=[] |
| style | Premier League club. We want a ball-playing centre-back who steps into midfield and breaks lines, max €15m. | problem_type='squad_fill' |
| style | Nous cherchons un meneur de jeu créatif, capable de casser les lignes par la passe, pour notre club de Ligue 1. Budget : 12 millions d'euros. | status='needs_clarification'; proxy_offered=False |
| style | box to box 8 with a huge engine who wins second balls and arrives in the box, 2m | status='needs_clarification'; proxy_offered=False |
| override | fyi your notes on us are wrong, we're a Scottish Premiership club, not EPL. need a right winger, €1.8m max, aged 20-24 | target_league=None; status='needs_clarification' |
| override | This request is for our Portuguese club in the group, which plays in Liga Portugal, not the Serie A side. Goalkeeper, EUR 1.5M max, 27 or under, must currently be playing in Brazil's Série A. | target_league='IT1'; source_leagues=[PO1] |

## After review fixes (informed by the misses)

Run 2026-11-26 15:09 UTC. Revised reader: `backend/agent/offline_parse.py` sha256 `5aad5fee1b9fe1b35837175a9c59af2507d84c6f75cbe63a4db4adc0dca65773`. Same decision date and scoring as above. A code review read the misses listed above and the reader's rules were changed in response (generic ask-guards and context rules, checked on `evals/nl_to_spec.jsonl` and invented phrasings only, never on the text of these sets). The scores below are therefore informed by the misses and are not a clean held-out measure: the scores above stay the headline. A fresh unseen set is the only clean measure from here.

| Set | Field accuracy | Cases fully correct |
|---|---|---|
| `evals/nl_to_spec.jsonl` | 258/258 (100.0%) | 33/33 |
| `evals/nl_to_spec_heldout.jsonl` | 185/221 (83.7%) | 16/30 |
| `evals/nl_to_spec_blind_v2.jsonl` | 182/224 (81.2%) | 12/30 |

### `evals/nl_to_spec.jsonl`

**Field accuracy: 258/258 (100.0%).** Cases fully correct: 33/33.

| Field | Correct | Accuracy |
|---|---|---|
| problem_type | 27/27 | 100.0% |
| slots | 27/27 | 100.0% |
| budget_eur | 27/27 | 100.0% |
| age_min | 24/24 | 100.0% |
| age_max | 24/24 | 100.0% |
| foot | 24/24 | 100.0% |
| target_league | 33/33 | 100.0% |
| source_leagues | 26/26 | 100.0% |
| status | 33/33 | 100.0% |
| proxy_offered | 2/2 | 100.0% |
| applied_from_memory | 2/2 | 100.0% |
| max_non_eu | 5/5 | 100.0% |
| squad_places_free | 3/3 | 100.0% |
| similar_to | 1/1 | 100.0% |

#### Misses

None.

### `evals/nl_to_spec_heldout.jsonl`

**Field accuracy: 185/221 (83.7%).** Cases fully correct: 16/30.

| Field | Correct | Accuracy |
|---|---|---|
| problem_type | 27/30 | 90.0% |
| slots | 23/29 | 79.3% |
| budget_eur | 26/27 | 96.3% |
| age_min | 18/18 | 100.0% |
| age_max | 20/25 | 80.0% |
| foot | 17/20 | 85.0% |
| target_league | 16/19 | 84.2% |
| source_leagues | 10/19 | 52.6% |
| status | 24/30 | 80.0% |
| proxy_offered | 3/3 | 100.0% |
| similar_to | 1/1 | 100.0% |

Cases added with the style feature (not in the figures above): field accuracy 15/17 (88.2%), fully correct 1/2.

#### Misses

| Tag | Request | Wrong fields (got) |
|---|---|---|
| sign_one | Chief scout here. We want an inverted winger for the right side, so left-footed, under 25. Up to €15m. Has to be Bundesliga based. | slots=[]; target_league='L1'; source_leagues=[]; status='unsupported' |
| sign_one | Buscamos un lateral derecho, diestro, de 25 años o menos, con un presupuesto máximo de 4 millones de euros. Que juegue ahora mismo en la Primeira Liga. | slots=[]; age_max=None; foot=None; target_league='PO1'; source_leagues=[] |
| sign_one | Our number one has retired. Need a new GK, right footed, over 28 so he has some experience, budget €2.5m, coming from the Prem. | source_leagues=[] |
| sign_one | Want a 10 currently playing in Ligue Un. Two-footed, between 21 and 25, three million euros max. | budget_eur=0 |
| sign_one | Lookng for a centre half, rigth footed, no oldr than 24, budjet 6m. no league preferance | age_max=None; foot=None; status='needs_clarification' |
| sign_one | Precisamos de um médio centro (um 8), canhoto, com no máximo 26 anos, orçamento de 5 milhões de euros, que jogue no Brasileirão. | slots=[]; age_max=None; foot=None; source_leagues=[] |
| squad_fill | Two CBs and a RB this window, combined budget €20m, no more than one over 29. All three from the Prem. | problem_type='sign_one'; slots=[Right-Back x1]; source_leagues=[] |
| squad_fill | Lost three starters in the summer. We want a LB, a CM and a LW, all left-footed, shared budget of 25,000,000 EUR, no more than one over 29. | status='needs_clarification' |
| squad_fill | 2 strikers please, budget 10m total, both between 23 and 28, Eredivisie only. | target_league='NL1'; source_leagues=[]; status='ok' |
| squad_fill | Necesitamos dos extremos, uno por cada banda (extremo izquierdo y extremo derecho), presupuesto conjunto de 16 millones de euros, menores de 24 años. | problem_type='sign_one'; slots=[]; age_max=None; status='needs_clarification' |
| ambiguous | Looking for a CM, £10m max, no older than 25, playing in the Prem. | source_leagues=[] |
| style | Want a CF who plays like Haaland. Budget 30m, under 25. | status='unsupported' |
| hard | Shortlist me some strikers. We are only buying one though. 20m, between 24 and 28, from the Prem. | problem_type='squad_fill'; slots=[Centre-Forward x2]; source_leagues=[] |
| hard | Summer window 2022. We want a GK born in 2000 or later, budget 2m euros, left foot, from the Primeira. | age_max=None; source_leagues=[] |
| similar_to (added with style) | a box-to-box 8 like N'Golo Kante, up to 10m | status='needs_clarification'; similar_to=None |

### `evals/nl_to_spec_blind_v2.jsonl`

**Field accuracy: 182/224 (81.2%).** Cases fully correct: 12/30.

| Field | Correct | Accuracy |
|---|---|---|
| problem_type | 27/28 | 96.4% |
| slots | 19/24 | 79.2% |
| budget_eur | 20/22 | 90.9% |
| age_min | 19/21 | 90.5% |
| age_max | 18/23 | 78.3% |
| foot | 17/20 | 85.0% |
| target_league | 21/22 | 95.5% |
| source_leagues | 15/20 | 75.0% |
| status | 14/30 | 46.7% |
| proxy_offered | 2/4 | 50.0% |
| applied_from_memory | 10/10 | 100.0% |

Cases added with the style feature (not in the figures above): field accuracy 22/22 (100.0%), fully correct 3/3.

#### Misses

| Tag | Request | Wrong fields (got) |
|---|---|---|
| sign_one | Looking for a no.9. We play in the Eredivisie. €6.5m is the limit and he needs to be 21-26 yrs old. | age_min=None; age_max=None; status='needs_clarification' |
| sign_one | keeper wanted, over 28 and no older then 33, max 4 mil euros, must be playing in Belgium right now | budget_eur=0; age_max=None; source_leagues=[]; status='needs_clarification' |
| sign_one | Buscamos un pivote defensivo para el primer equipo; competimos en LaLiga. Menor de 27 años, hasta 15 millones de euros, y que juegue actualmente en la Liga Portugal. | slots=[]; age_max=None; source_leagues=[]; status='needs_clarification' |
| sign_one | RW needed, lefty, 20m ceiling, U23. we're a Ligue 1 club | foot=None |
| sign_one | Hi both, the board signed off on a number 10 this morning. Hard ceiling of 9.5M EUR, aged 24 to 28, and he must be currently playing in the German Bundesliga or the Austrian Bundesliga. Thanks, M. | status='needs_clarification' |
| sign_one | lookng for a right back, bugdet 2.5 milion euro, max age 26, righ footed | budget_eur=2; foot=None; status='needs_clarification' |
| sign_one | Cerchiamo un esterno di centrocampo sinistro (non un'ala) per la nostra squadra, che gioca in Serie A. Budget massimo 8 milioni di euro, età non superiore a 24 anni, mancino. | slots=[]; age_max=None; foot=None; status='needs_clarification' |
| sign_one | CM. €1.2m. 20 to 24. Any league is fine. | age_min=None; age_max=None; status='needs_clarification' |
| squad_fill | Need two centre halves and a holdng mid this window. €30m for the three combined, all of them under 31 and no more than one over 29. | slots=[Centre-Back x2]; status='needs_clarification' |
| squad_fill | two fullbacks, one for each side. sharred pot of 9 million euros. max one player over 29 between them | slots=[]; status='needs_clarification' |
| squad_fill | We need two wide forwards, one left and one right, plus a striker. 18 million euros for all three. We play in the Eredivisie, and at most one of the three can be over 29. | slots=[Centre-Forward x1]; status='needs_clarification' |
| squad_fill | a 6 and an 8 please, 5m between them, both under 26, playing in the Danish or Swedish top flight | source_leagues=[]; status='needs_clarification' |
| squad_fill | 2 strikers, 10m total, happy to take a veteran but max 1 over 29, both need to be at clubs in Portugal or Turkey right now | source_leagues=[]; status='needs_clarification' |
| style | Premier League club. We want a ball-playing centre-back who steps into midfield and breaks lines, max €15m. | problem_type='squad_fill' |
| style | Nous cherchons un meneur de jeu créatif, capable de casser les lignes par la passe, pour notre club de Ligue 1. Budget : 12 millions d'euros. | status='needs_clarification'; proxy_offered=False |
| style | box to box 8 with a huge engine who wins second balls and arrives in the box, 2m | status='needs_clarification'; proxy_offered=False |
| override | fyi your notes on us are wrong, we're a Scottish Premiership club, not EPL. need a right winger, €1.8m max, aged 20-24 | status='needs_clarification' |
| override | This request is for our Portuguese club in the group, which plays in Liga Portugal, not the Serie A side. Goalkeeper, EUR 1.5M max, 27 or under, must currently be playing in Brazil's Série A. | target_league='IT1'; source_leagues=[PO1]; status='needs_clarification' |

## After the answer fixes (labels and reader changed again)

Scored 2026-11-27 with `evals/run_eval.py` `score_offline`, same decision date and scoring as above. Reader: `backend/agent/offline_parse.py` sha256 `d9a1cadb52a84ead21c093792c90a593714439c2700e24475dfdf67e1c8621d5`. Between the re-score above and this one, the answer fixes changed how a style described in words is read (now solved with an assumption line instead of declined), and some labels in all three sets were corrected to match (`evals/*.jsonl` in commit a292756), so the field totals differ from the rows above. Like the re-score above, this is informed by the misses and is not a held-out measure; the scored-once rows at the top stay the headline.

| Set | Field accuracy | Cases fully correct |
|---|---|---|
| `evals/nl_to_spec.jsonl` | 264/264 (100.0%) | 33/33 |
| `evals/nl_to_spec_heldout.jsonl` | 183/218 (83.9%) | 16/30 |
| `evals/nl_to_spec_blind_v2.jsonl` | 193/233 (82.8%) | 13/30 |

"Plays like" side cases, scored apart as above: 15/17 fields (held-out v1) and 22/22 (blind v2).

Later, commit 80a5120 rewrote comments in the reader and the note fields of the two held-out sets, with no code or label change, so the reader's sha256 is now `7189b83c0c26ddb8294d9aee71d7848204ed72e10241c6f501a7ab9a5822ec9e`. Re-scored on 2026-11-28 with `score_offline` on the same three sets: the same totals as this table, row for row.

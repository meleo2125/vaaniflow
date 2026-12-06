# Noise test, 6 Dec 2026 (synthetic, proxy only)

Method: Edge TTS voices read the first demo line (en-IN Prabhat in Roman Hinglish, hi-IN Madhur in Devanagari).
`scripts/noise_mix.py` mixed each at a set SNR with pink noise, TTS babble (two voices, overlapped) or both ("crowd").
`scripts/replay.py` streamed it in real time to the deployed `/ws/rep` as a voice-preview session (16 kHz, 20 ms frames,
a `noise` event, then `speech_end` 700 ms after the last word). One session per row, no order confirmed. Raw output, nothing graded.

Target draft for the line: SKU-ATTA-10 x8 + SKU-PARLEG-12 x10 = 5760.

| voice | noise_snr | heard (transcript.user) | draft lines, total | agent said | first audio ms |
|---|---|---|---|---|---|
| order_hi | clean_inf | शर्मा जी के यहां आठ बैग 10 किलो आटा और 10 केस पार्ले जी लिख दो। | [['SKU-ATTA-10', 8]] 3360 | Parle-G ka naam dobara bataiye? | 521 |
| order_en | pink_10 | शर्मा जी के यहां एक बैग 10 किलो आटा और 10 केस पार्ले जी लिख दो। | [['SKU-ATTA-10', 1]] 420 | Parle-G ka naam fir se bataiye, nahi mil raha hai. | 574 |
| order_en | pink_5 | शर्मा जी के यहां एक बैग 10 किलो आटा और 10 केस पार्ले जी लिख दो। | [['SKU-ATTA-10', 1]] 420 | Parle-G ka naam ek baar phir batana? | 447 |
| order_en | pink_0 | शर्मा जी के यहां एक बैग 10 किलो आटा। और 10 केस पार्ले जी लिख दो। | [['SKU-ATTA-10', 1]] 420 | Sorry, Parle-G ka product name fir se bolna? | 545 |
| order_en | babble_10 | शर्मा जी के यहां एक बैग 10 किलो आटा और 10 केस पार्ले जी लिख दो। | [['SKU-ATTA-10', 1]] 420 | Parle-G ka naam ek baar phir se batana? | 2659 |
| order_en | babble_5 | शर्मा जी के यहां एक बैग 10 किलो आटा और 10 केस पार्ले जी लिख लो। | [['SKU-ATTA-10', 1]] 420 | - | 467 |
| order_en | babble_0 | भैया, 2 किलो चीनी और 4 किलो आटा और 10 kg पार्ले-जी। | [] 0 | Kaunsa aata chahiye - 10 kg, 20 kg, ya 5 kg? Aur Parle-G ke kitne case | 2758 |
| order_en | crowd_10 | शर्मा जी के यहां एक बैग 10 किलो आटा और 10 केस पार्ले जी लिख दो। | [['SKU-ATTA-10', 1]] 420 | Parle-G ka naam dobara batana? | 2547 |
| order_en | crowd_5 | शर्मा जी के यहां एक बैग 10 किलो आटा और 10 केस पार्ले-जी लिख दो। | [['SKU-ATTA-10', 1], ['SKU-PARLEG-12', 10]] 2820 | Please repeat the Parle-G product and quantity. | 2713 |
| order_en | crowd_0 | शर्मा जी के यहां एक बैग डास किलो आटा और टेन केस पार्ले जी लिख लो। | [['SKU-ATTA-10', 1]] 420 | Please Parle-G biscuits ka quantity batayein. | 2609 |
| order_hi | crowd_10 | शर्मा जी के यहां आठ बैग 10 किलो आटा और 10 केस पार्ले जी लिख दो। | [['SKU-ATTA-10', 8]] 3360 | Parle-G ka naam ek baar phir se batana? | 470 |
| order_hi | crowd_5 | शर्मा जी के यहां आठ बैग 10 किलो आटा और 10 केस पार्ले जी लिख दो। | [['SKU-ATTA-10', 8], ['SKU-PARLEG-12', 10]] 5760 | Parle-G biscuit aur quantity phir se batana, clear nahi hua. | 2742 |
| order_hi | crowd_0 | शर्मा जी के यहां पांच बैग 10 किलो आटा और 10 केस पार्ले जी। | [['SKU-ATTA-10', 5], ['SKU-PARLEG-12', 10]] 4500 | Awaaz clear nahi aayi, Parle-G ki quantity aur product dobara bolna? | 2793 |
| order_en | clean_inf | शर्मा जी के यहां एक बैग 10 किलो आटा और 10 केस पार्ले जी लिख दो। | [['SKU-ATTA-10', 1]] 420 | Parle-G ka naam ek baar phir se batana? | 461 |

Limits: TTS speech is cleaner and more regular than a person; a YouTube bed is not these noises; one run per row, so
differences between rows are not statistically meaningful. This is not an accuracy measurement and is not used in the deck.

## Why Parle-G was asked again, even on clean audio
Trace of the clean English run: the model sent both lines with ids (`SKU-ATTA-10`, `SKU-PARLEG-12`), heard words
"Parle G", while the transcript it was given was Devanagari "पार्ले जी". The engine accepts an id only when the heard
words are found in the rep's last turns (compared as sound-alike forms). "Parle G" folds to `prl g`, "पार्ले जी" to
`prl j`, so the line was rejected as not found and the agent asked for the name again. Reproduced offline with the exact
tool call. This is not noise related: it happens whenever the recogniser writes the brand in Devanagari.

Fix (uncommitted, not deployed): `lexicon.letter_names` in `packs/distributor_orders/pack.yaml` maps the spoken letter G to
"ji" when heard words and transcript are compared (`slate._forms`); test in `tests/test_slate_dead_ends.py`. Full suite:
1,024 passed, 122 skipped, 1 failed (`test_dev_api::test_demo_approval_lets_a_visitor_act_as_the_owner_on_the_demo_screen`
touches real Firestore and fails the same without this change).

## After the fix (revision vaaniflow-00029-5ps, same files, one run each)
| voice | noise_snr | draft lines, total | first audio ms |
|---|---|---|---|
| order_hi | clean | atta 8 + Parle-G 10, 5,760 | 577 |
| order_hi | crowd 5 dB | atta 8 + Parle-G 10, 5,760 | 3,039 |
| order_en | clean | atta 1 + Parle-G 10, 2,820 | 615 |
| order_en | crowd 10 dB | atta 1 + Parle-G 10, 2,820 | 2,626 |
| order_en | pink 5 dB | atta 1 + Parle-G 10, 2,820 | 589 |

Parle-G is now added every time. The English-voice file is still heard as "एक बैग" (one bag); the Hindi voice reads the same
quantity as 8 in every run including crowd at 5 dB. Quantity from that TTS voice is a synthetic-voice problem, not measured on people.
Babble and crowd noise delay the first audio to about 2.6 to 3 s while pink noise does not; cause not investigated.

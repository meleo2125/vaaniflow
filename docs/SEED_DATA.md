# Seed data

Synthetic only. Files live in `seed/` and are loaded by `scripts/seed.py` (emulator locally, real Firestore with `--project`). `POST /api/seed/reset` re-runs it.
All numbers below are the source of truth for the golden path. Do not change them without updating `DEMO_SCRIPT.md` and `TEST_PLAN.md`.

## Parties
| ID | Name | Role | Notes |
|---|---|---|---|
| R-01 | Ravi Kumar | Field rep | Hinglish |
| O-01 | Anand Mehta | Distributor owner | Approver, WhatsApp number from env `OWNER_WHATSAPP` |
| D-01 | Imran Shaikh | Driver | Second pack |

## Customers (`seed/customers.json`)
| ID | Name | Aliases (spoken) | Route | Area | Limit | Outstanding | Status | Language |
|---|---|---|---|---|---|---|---|---|
| C-001 | Sharma General Store | Sharma ji, Sharma, शर्मा जी, Sharma store | 4 | SV Road | 40000 | 33600 | active | hi |
| C-002 | Sharma Kirana | Sharma kirana, Sharma Kirana Bhandar | 7 | Station Road | 25000 | 4000 | active | hi |
| C-003 | Gupta Provision | Gupta ji, Gupta, गुप्ता जी | 4 | SV Road | 60000 | 12000 | active | hi |
| C-004 | Verma Mart | Verma ji, Verma, वर्मा | 4 | SV Road | 30000 | 0 | active | hi |
| C-005 | Khan Stores | Khan bhai, Khan, खान | 4 | Market Yard | 20000 | 21000 | **on_hold** | hi |
| C-006 | Murugan Stores | Murugan anna, Murugan, முருகன் | 9 | Gandhi Nagar | 35000 | 8000 | active | ta |
| C-007 | Patel Traders | Patel ji, Patel, पटेल | 4 | Market Yard | 80000 | 52000 | active | hi |
| C-008 | Joshi Super Market | Joshi ji, Joshi | 7 | Station Road | 45000 | 15000 | active | hi |

Each customer also has an `address` (one line, synthetic) in `seed/customers.json`. SV Road holds C-001, C-003 and C-004; Station Road C-002 and C-008; Market Yard C-005 and C-007; Gandhi Nagar C-006. "SV Road wale Sharma ji" is C-001; "Station Road wale Sharma" is C-002. Orders in the seed carry the session `seed-history` and never count as visited today.

Ambiguity test: "Sharma" alone matches C-001 and C-002. C-001 is on Ravi's route today (route 4), C-002 is not, so route-aware ranking should pick C-001 but still ask if the spoken form is only "Sharma" (score gap under 0.1 after route boost: ask).
`avg_line_qty_by_sku` for C-001: `SKU-ATTA-10: 18`, `SKU-PARLEG-12: 8`, `SKU-RICE-25: 6`.
Ravi's route today: 4. Customer `whatsapp` field: masked placeholder in the doc; real test number from env.

## SKUs (`seed/skus.json`)
| ID | Name | Unit | Price | Stock | Reserved | Aliases |
|---|---|---|---|---|---|---|
| SKU-ATTA-10 | Atta 10 kg bag | bag | 420 | 200 | 0 | atta, aata, आटा, 10 kilo atta, godhuma maavu |
| SKU-ATTA-5 | Atta 5 kg bag | bag | 220 | 120 | 0 | chhota atta, 5 kilo atta |
| SKU-ATTA-20 | Atta 20 kg bag | bag | 820 | 100 | 0 | bada atta, 20 kilo atta |
| SKU-PARLEG-12 | Parle-G biscuits (12 packs) | case | 240 | 80 | 0 | Parle-G, parle ji, parle, पारले जी |
| SKU-RICE-25 | Rice 25 kg bag | bag | 1350 | 40 | 0 | chawal, rice, चावल |
| SKU-DAL-5 | Toor dal 5 kg bag | bag | 640 | 60 | 0 | dal, toor dal, अरहर |
| SKU-OIL-1 | Sunflower oil 1 L (12 pouch case) | case | 1380 | 35 | 0 | tel, oil, तेल |
| SKU-TEA-250 | Tea 250 g (24 pack case) | case | 1560 | 28 | 0 | chai, chai patti, tea, चाय |
| SKU-SOAP-4 | Bath soap (4 pack, 48 case) | case | 960 | 50 | 0 | sabun, soap, साबुन |
| SKU-MAGGI-12 | Instant noodles (12 pack case) | case | 156 | 6 | 0 | noodles, Maggi-style, noodle |
| SKU-SALT-1 | Salt 1 kg (25 pack bag) | bag | 375 | 90 | 0 | namak, salt, नमक |
| SKU-OLD-BISC | Old brand biscuits | case | 200 | 12 | 0 | old biscuits. `status: discontinued`, `substitute_sku_id: SKU-PARLEG-12` |

SKU-MAGGI-12 has stock 6 on purpose (for the out-of-stock test).

## Golden path numbers (must be exact)
- 20 bag atta (8,400) + 10 case Parle-G (2,400) = 10,800 -> projected 44,400 > 40,000 -> T2
- corrected to 25 bag atta (10,500) + 10 case Parle-G (2,400) = **12,900** -> projected **46,500** -> `CREDIT_LIMIT_EXCEEDED`, T2
- Stock after commit: atta 175, Parle-G 70. Outstanding after commit: 46,500.

## Orders history
Ten confirmed orders in `seed/orders.json` (mostly C-001, C-003, C-007), all older than 24 hours (`hours_ago` field, `seed.py` converts it to `created_at = now - hours_ago`), so history and the `/erp` Orders page look alive. History orders do not change the seeded stock or outstanding figures.
No order for C-001 in the last 30 minutes (otherwise P-DUP fires in the golden path). After every demo take, call `/api/seed/reset`.

## Deliveries (second pack, `seed/deliveries.json`)
Lines are in `seed/deliveries.json`. A-0903 expects only part cash (rest on credit), good for the D-COD-LOW demo.

| Order | Customer | Driver | Total | COD expected | Status |
|---|---|---|---|---|---|
| A-0901 | C-003 Gupta | D-01 | 7,400 | 7,400 | assigned |
| A-0902 | C-004 Verma | D-01 | 3,420 | 3,420 | assigned |
| A-0903 | C-007 Patel | D-01 | 15,360 | 5,000 | assigned |

## Voice test set
`seed/voice_test_set.json`: 40 utterances with expected `{customer_id, lines[]}`. Compose it as follows (so accuracy is measurable, see TEST_PLAN.md):
- 15 clean Hinglish orders, 5 with a correction, 5 with numbers in Hindi words ("bees bag", "pachchis"), 5 with brand/alias variants,
- 5 Tamil-English orders (only if X2), 5 noisy versions of the above (mix bazaar noise at 10 dB SNR via `scripts/noise_mix.py`).
Generate audio with a TTS voice for repeatability, and record 10 real ones yourselves for the demo-quality check.

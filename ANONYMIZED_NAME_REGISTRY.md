# Anonymized Name Registry

Use this registry to prevent fake ticker and fake company name collisions before the final centralized anonymization step.

## Reserved Ranges

| Owner | Reserved fake tickers |
| --- | --- |
| Scott | `SX01`-`SX08` |
| Member 2 | `SX09`-`SX16` |
| Member 3 | `SX17`-`SX24` |
| Member 4 | `SX25`-`SX32` |

## Scott Reserved Names

| Real ticker | Real company | Fake ticker | Fake company |
| --- | --- | --- | --- |
| PM | Philip Morris | `SX01` | Veyra Consumer Holdings |
| PEP | PepsiCo | `SX02` | Northvale Foods Group |
| TJX | TJX Companies | `SX03` | Ridgeway Retail Group |
| BLK | BlackRock | `SX04` | Ardent Global Capital |
| HBAN | Huntington Bank | `SX05` | Lakebridge Bancorp |
| AMZN | Amazon | `SX06` | Cloudmere Commerce & Infrastructure |
| GOOGL | Alphabet / Google | `SX07` | Asterion Digital Networks |
| CL | Colgate | `SX08` | Banyan Consumer Products |

## Rules

- Do not reuse `SX01`-`SX08`.
- Other team members should reserve non-overlapping fake ticker ranges.
- Fake company names must be unique.
- Fake tickers must be unique.
- Final identity replacement should happen centrally across all companies.

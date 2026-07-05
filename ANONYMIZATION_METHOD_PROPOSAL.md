# Anonymization Method Proposal

This is a method proposal only. Do not implement numeric anonymization in Stage 1.

1. Use one fixed fake ticker and fake company name per company.
2. Leave dates unchanged.
3. Leave sector and industry labels unchanged.
4. Apply one stable company-level price multiplier to OHLC and adjusted close prices.
5. Apply one stable company-level volume multiplier to volume and volume-like fields.
6. Apply one stable company-level shares multiplier to share-count fields.
7. Apply one stable company-level fundamentals multiplier to financial statement dollar values.
8. Apply one consistent per-share multiplier to per-share fields.
9. Do not blindly scale ratios or percentages. Leave them unchanged, bucket them, or recompute them from consistently transformed components.
10. Replace real tickers and company names in text fields with the assigned fake ticker and fake company name.
11. Generate all scales from one seed and save them in a private mapping file.
12. Run final anonymization centrally across all 32 companies, not separately by each teammate.

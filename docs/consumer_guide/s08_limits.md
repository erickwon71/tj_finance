---
section: s08_limits
ord: 80
title: Known gaps
---
- Some attachment-only amendments (`[첨부정정]`, about 200 final filings from 2014 on) are not loaded; values come from the other filings of the same period, so a correction made only in the attached statements may be missing.
- Data before 2014 is thinner and less verified than 2014 and later (older report formats). Treat pre-2014 values with more caution. The first verified year moves back as the loading campaign proceeds; `SELECT version FROM load_status WHERE item = 'verified_from'` returns the current one.
- Foreign companies (stock_code starting with 9) are excluded.
- Delisted companies keep their history (`corporations.is_active = false`), but not every delisted company ever listed is present.
- Financial-sector firms use a different account structure (see s05).
- Quarterly values: Q2 and Q4 are not reported separately; they exist only as discrete values in `std_financials_calendar` (CQ2, CQ4), derived by differencing.
- `shares_out` (standard tables) is filled for nearly all FY and H1 rows from 2015. Q1/Q3 coverage falls from 2022 (about 57% in 2026), mostly because many quarterly reports omit the share table. 2014 and earlier are not loaded (NULL).
- Do not patch data locally. Report suspected errors to the tj_finance owner with the rcept_no and cell.

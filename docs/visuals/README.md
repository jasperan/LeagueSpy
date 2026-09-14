# Competitive match-review graphics

## Capture notes

Actual Pillow output from `src.sample_data`: weekly rankings, match scoreboard, and daily summary. Icon/splash downloads were mocked to return None; champion artwork is intentionally absent. No scraping, Discord publishing, Riot CDN, Oracle, or inference was invoked.

Web captures use Chromium at 1440 × 1080 (desktop) and 390 × 1080 (mobile), with reduced motion enabled. Screenshots are real rendered interfaces, not image-generated UI mockups. Raster renderer examples retain their native dimensions.

## Verification — 2026-09-14

`PYTHONPATH=. python -m pytest tests/test_daily_summary.py tests/test_rankings.py tests/test_match_image.py -q` passed 25 tests (24 baseline plus a long-name truncation regression), using the project's environment. Scoring and match-stat calculations are unchanged. Ranking bars now show the labeled power score on a 0–100 scale.

Only the existing visual surfaces were changed. The screenshots are not evidence of end-to-end service availability, accessibility certification, or production performance.

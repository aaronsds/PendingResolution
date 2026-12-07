# Lessons from resolved questions
# Every forecast prompt includes the bullet lines below (lines starting with "- ").
# Edit freely: add a lesson when a resolved question teaches something. Keep each one short.
# Sources: Metaculus "Advice from Bot Makers (Summer 2026)" and "FutureEval Summer 2026 Results"
# notebooks, plus our own resolved questions.

- Read the number from the resolution source itself (the page, dataset, docket or file the question names) before anything else; bots that did this beat the rest by 10-18 points a question.
- Deadlines usually slip: legislation, court dates, launches and official "expected this week" claims happen later than insiders say. Bots that lost the most were too quick to believe things would happen; check that a Yes really needs only the status quo to continue.
- For a running number (price, yield, poll, index) with a short horizon, centre on today's value and size the range by how much it usually moves over that horizon, not by its long-run history.
- Don't assume a sudden jump in a series will revert. When your latest data point is stale, widen toward the long-run spread.
- Numeric ranges: losses came mostly from ranges that were too narrow; a miss outside your 10-90 range costs far more than a slightly wide range.
- Separate what is known from what is rumoured; one unverified report is not evidence of an outcome.

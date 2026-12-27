# Lessons from resolved questions
# Every forecast prompt includes the bullet lines below (lines starting with "- ").
# Edit freely: add a lesson when a resolved question teaches something. Keep each one short.
# Sources: Metaculus "Advice from Bot Makers (Summer 2026)" and "FutureEval Summer 2026 Results"
# notebooks, plus our own resolved questions.

- Read the number from the resolution source itself (the page, dataset, docket or file the question names) before anything else; bots that did this beat the rest by 10-18 points a question.
- Check your lean both ways. Our first 31 resolved yes/no questions (Dec 2026) showed the bot too low on things that DID happen (39% average on Yes outcomes) and too high on near-certain-looking events that failed (G20 Miami consensus declaration: said 85%, resolved No). Routine scheduled events (an extension, a data release, a regular count passing a low bar) usually happen; one-off agreements needing many parties to sign usually slip or fail. Ask which kind this is before applying "the status quo".
- For a running number (price, yield, poll, index) with a short horizon, centre on today's value and size the range by how much it usually moves over that horizon, not by its long-run history.
- Don't assume a sudden jump in a series will revert. When your latest data point is stale, widen toward the long-run spread.
- Numeric ranges: losses came mostly from ranges that were too narrow; a miss outside your 10-90 range costs far more than a slightly wide range.
- Separate what is known from what is rumoured; one unverified report is not evidence of an outcome.

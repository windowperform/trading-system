## UI Controls
- Add price filter controls in `templates/screener.html`: operator select (`none`, `greater than`, `less than`, `between`), one numeric input for threshold, and a second numeric input shown only for `between`.
- Place controls next to existing screener inputs and wire them into the `Run Screener` flow.

## Client-Side Filtering
- Implement `passesPriceFilter(stock)` in the page script to evaluate `stock.ltp` against the selected operator and thresholds (inclusive for `between`).
- Validate inputs; if invalid or `none`, skip filtering.

## ORB Sorting (Recent First)
- Non-live ORB: after filtering `data.stocks`, sort by `time` descending (convert `HH:MM` to minutes) and render.
- Live ORB: keep existing rows; for each new breakout returned, if it passes the price filter and is unseen (`symbol|type|time` key), insert the row at the top (`afterbegin`) so the most recent is always on top.

## Non-ORB Behavior
- Apply the same price filter to non-ORB screeners; render the filtered list (no time sorting required as `time` is absent).

## State Management
- Maintain `seenBreakouts` set for live ORB to deduplicate.
- On `Run Screener` click or when toggling filter operator/values, clear previous table and reset `seenBreakouts` to reapply filters from scratch.

## Edge Cases
- If filter excludes all rows, show the existing "No stocks found" message only for non-live runs; in live mode, do not clear existing rows.
- Handle missing or non-numeric `ltp` gracefully; skip items failing validation.

## Verification
- Manual test: run ORB with `Live` on, set filters (`> 1000`, `< 500`, `between 300 and 800`) and confirm only matching rows append, newest on top.
- Non-live: confirm full render respects filters and ORB sorted by time desc.

## Code Touch Points
- `templates/screener.html`: add UI controls and JS helpers; update render loop to apply filter and ORB ordering.
- No backend changes required; API contract stays the same (`symbol`, `type`, `time`, `ltp`, `volume`).
# Officer review sessions (T-13)

People run these sessions; agents only prepare the material. They decide E-HUM-01 and E-HUM-02.

## Blind review (E-HUM-01), about 90 minutes

1. Make the pack: `python scripts/review_pack.py --data DIR --backtest FILE --model DIR --data-end DATE --out pack`.
2. Print `sheet.html`, one copy per officer. Keep `answers.csv` to yourself.
3. Officers work alone, without discussion. For each case: *Would you act? Is the reason actionable, unclear or wrong?*
4. **Pass:** at least 70% of reasons are rated actionable, and none is factually wrong. Check every *wrong* against the
   records before you count it.

A synthetic pack is good for rehearsing the session. Only a pack made from DBE's own past loans, inside DBE, counts.

## Usability (E-HUM-02), about 60 minutes

1. Two or three officers each get an account and a full weekly list. Show them nothing except the sign-in page.
2. Ask them to review every loan and record a decision. Do not help. Note questions, errors and the time per loan.
3. **Pass:** each finishes unaided, and the median review takes under five minutes per loan.

## Record

| Officer | Date | Reasons actionable | Reasons wrong | Median minutes per loan | Finished unaided |
|---|---|---|---|---|---|
| | | | | | |

Signed for DBE: ____________________  Date: ____________

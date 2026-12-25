# Run MizanAI each week

## The weekly routine

1. **Administrator:** open **Imports**, choose the five CSV files and the date they describe, and press *Import batch*.
2. Read the result.
   - *In use:* the batch was accepted. Scoring starts by itself and usually ends within a minute.
   - *Rejected:* over 2% of rows are defective. Nothing changed and the last good batch is still in use. Download the
     defect list, send it to whoever makes the export, and import a corrected file.
3. Check that the batch says *Scored*. If it says *Failed*, read the message, fix the cause and see "Score again" below.
4. **Officers:** open **Weekly list** and work from the top.

Importing the same files twice does nothing. The date must not be in the future or much later than the export:
if ten or more instalments fell due after the last recorded payment, over 14 days earlier, scoring is refused, because
payments made since would look missed.

## What the defects mean

| Code | Meaning |
|---|---|
| Missing paid at | A payment has no payment date |
| Negative amount | An amount is below zero |
| Orphan loan | The row's loan is not in `loans.csv` |
| Recorded before paid | The recording date is earlier than the payment date |
| Duplicate payment | An identical copy of an earlier row; the first copy is kept |
| Invalid value | A date, number or code cannot be read |
| Unknown instalment | The payment's instalment is not in the schedule |
| Duplicate key | The same loan or instalment appears twice |

Defective rows are set aside, never corrected. A loan that lost a row carries a warning on the list and on its page,
because a payment that was left out can look like a missed one.

## Useful commands

Run these in the installation folder.

| Task | Command |
|---|---|
| Is it running? | `docker compose ps` |
| Messages | `docker compose logs --tail 100 web worker` |
| Score again | `docker compose run --rm tool weekly --as-of 2025-03-31` |
| Prove a past run | `docker compose run --rm tool reproduce --run 12` |
| Stop, start | `docker compose stop`, `docker compose up -d` |

## Reading the list

- Rank and score put loans in order. They are not a probability of default.
- *Too little history* means fewer than three instalments were due. The risk is unknown, not low.
- A decision cannot be edited. To correct one, record a new decision and choose the entry it corrects.

## Models

The credit-risk lead approves a model on **Models**. *Roll back* returns to the model that was active before it.
**The list does not change by itself.** Run `weekly --as-of DATE` with the date of the latest list; the list then shows the
restored model's scores.

## Not in this release

No list limit, no hiding of *not a concern* loans, no drift monitoring, no alert when a job fails, no single sign-on.
These belong to R2. Until then, look at **Imports** after each run.

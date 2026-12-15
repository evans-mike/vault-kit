# Retrieval check

`python tools/retrieval_check.py` asks one thing: does a question a person would type find the note it should?

## What it measures

- It ranks every live note (not the inbox or the archive) against each question, using only what a searcher
  reads before opening a note: the name, `summary`, `keys` and `topics`. Never the body.
- With the guidance zone on, every guidance document is a row too: its name, `summary`, `keys` and `topics` if
  present, and its `type` and `title` words (a document has no `keys`, so the title and summary carry it). A
  `superseded` or `withdrawn` document is not searchable, like the archive. A document named like a live note
  is not added. With the zone off nothing changes.
- It measures the index, not a model. The ranker is keyword matching weighted by rarity, so the result is
  repeatable. It does not say how a language model would answer.
- A failure means the row lacks the words people ask with. The report lists them. Fix the summary, keys or
  topics, never the question.

## Writing questions

- Questions live in `<vault>/_meta/retrieval-questions.json`, in your vault and never in this kit. Each is
  `{"q": "...", "expect": ["Note Name"], "top": 3}`; `top` is optional and overrides `--top` for that question.
- Write them blind: a fresh agent sees only a note's body, with its title and links removed, and writes the
  question a person would ask. Sample across kinds of note in proportion to the vault.
- Add a question whenever a real search misses a note. Re-run after rewriting summaries.
- After a rename, update the file by hand, or rename the note and grep the questions file for the old name.
  An expected name that is neither a live note nor a searchable document (a retired one included) is a data
  error (exit 2), not a miss. `expect` may name a document.

## Running it

    python tools/retrieval_check.py [--vault PATH] [--profile FILE] [--questions FILE] [--top N] [--min R] [-v]

| Exit | Meaning |
|---|---|
| 0 | The pass rate is at least `--min` (default 1.0) |
| 1 | The pass rate fell short |
| 2 | It could not run: bad profile, no vault, no live notes, a bad questions file or an expected name that is neither a live note nor a searchable document |

- A question passes when an expected note ranks in the top N (default 3). A tie counts against the note.
- The output shows each failure, a pass rate line and the mean reciprocal rank. `-v` lists the passes with rank.
- It runs when asked, is not part of the commit gate and does not read the profile's `checks.retrieval` flag.

## The sample

`examples/sample-vault/` holds ten notes and ten questions, including one worded the way a person asks and one
with `top` set. Try `python tools/retrieval_check.py --vault examples/sample-vault -v`.

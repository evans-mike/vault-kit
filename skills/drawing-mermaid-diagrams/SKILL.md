---
name: drawing-mermaid-diagrams
description: Use when writing or revising a document or note that describes a data flow, lineage, system hand-offs, a sequence of calls, a state lifecycle, or tables and their keys; when a Mermaid block shows "Parse error", "Expecting ... got 'NEWLINE'", or renders blank in Obsidian or a wiki; or when a diagram's text is too small to read in Obsidian.
---

# Drawing Mermaid Diagrams

A picture of the moving parts beats a paragraph of them. Draw a Mermaid diagram wherever the content has a shape, and call no diagram done until the parse check passes.

## Setup

- Kit tools are at `<kit>/tools/`. `<kit>` is the `VAULT_KIT_HOME` environment variable, else `kit:` in `~/.config/vault-kit/config.yml`.
- The checker is `<kit>/tools/check_mermaid.mjs` (see [check-mermaid.md](check-mermaid.md) for its dependencies).
- Diagrams go in the vault's notes or documents. Find the vault by the order in the kit's `docs/profiles.md` ("Finding the vault"); read zone folder names from `<vault>/.vault-kit.yml`, never assume them. The skill works the same in light and strict profiles.

## Pick the diagram

| The content is... | Use | Notes |
|---|---|---|
| Systems or tables passing data, current vs target state | `flowchart LR`, or `TB` once more than about five nodes sit in a row | One diagram per state. Solid arrows = exists. Dotted (`-.->`, `-.-`) = proposed or pending. Say so in one line under it. |
| Calls over time, request/response, retries, a pipeline's stages | `sequenceDiagram` | Put rules and derivations in `Note over X:` |
| Tables, keys and cardinality, or a nested hierarchy | `erDiagram` | Keys and key fields only. Add an `**Assumption:**` bullet saying it is a subset, and cite the source it came from. |
| A record's lifecycle (status values) | `stateDiagram-v2` | |
| A handful of items that share attributes | a table, not a diagram | |

Keep each diagram to about 15 nodes. Split by state or by layer rather than cram.

## Keep it readable in Obsidian

Obsidian has no built-in zoom for Mermaid. It scales the SVG to the pane width, so the wider the diagram, the smaller the text. Height only scrolls. Fix width first, in this order:

| # | Fix | How | Caveat |
|---|---|---|---|
| 1 | Make it narrower | `flowchart TB` instead of `LR` once more than about five nodes sit in a row. Split into two or three diagrams. Shorten labels and move detail into a table: long labels widen nodes more than the node count does. | None. The diagram stays code and pastes elsewhere. Use this first. |
| 2 | Render at natural size | Make `%%{init: {'flowchart': {'useMaxWidth': false}}}%%` the first line of the block. It may need sideways scrolling. | The parser accepts it. Obsidian honoring it is unverified. A wiki's Mermaid macro may be older and ignore or reject the `%%` line, so use it only in a diagram that stays in the vault. Re-run the check. |
| 3 | Add a zoom plugin | An Obsidian community plugin that adds zoom and drag to Mermaid blocks. | Names and upkeep not checked. |
| 4 | Export an image | Render with the Mermaid CLI into the document's assets folder. | Last resort. An image cannot be diffed or edited, so the code stays the source of truth. |

Before reporting a diagram done, count the boxes across. Reshape it if there are more than about five.

**Width budget, measured on one 58-diagram vault; re-measure on yours.** Render each diagram, read the SVG `viewBox` width; text scale in a 700px pane is about `700 / width`.

| Diagram | What sets the width | Fix |
|---|---|---|
| `flowchart` | Boxes in the widest rank, and the longest label line | `TB`, and wrap labels with `<br/>` at about 25 characters. Boxes nothing links to can share one node |
| `sequenceDiagram` | Each participant costs at least 200px: 3 fit at full size, 4 are about 850px, 5 about 1050px, 6 about 1250px. Long messages and notes widen it further | Keep to 4. Fold a lifeline that only starts or ends the flow into a `Note over`, or draw one diagram per role. Wrap messages with `<br/>` |
| `erDiagram` | Entity boxes sit side by side by rank. Long attribute comments and relationship labels widen boxes and gaps | Keep keys and a few columns, move comments and row counts into a table, label links with one short word, and split by subject area into 3 entities across or fewer |
| `stateDiagram-v2` | The number of states in a rank, and edge label length | Split by phase, with a boundary state repeated in both halves |

Say "Part 1 of 3, ..." in a plain line before each part of a split, so the pieces read as one model.

## Syntax that breaks rendering

| Trap | Breaks because | Write instead |
|---|---|---|
| `;` in `sequenceDiagram` message or note text | Ends the statement there (flowchart and ER labels tolerate it) | `#59;`, or reword with a comma |
| `<` `>` `&lt;` `&gt;` in text | Parsed as markup, and HTML entities contain `;` | `#lt;` `#gt;`, or `{source}` style placeholders |
| `\|` or `#` in text | Edge-label delimiter, entity start | `#124;`, `#35;` |
| Unquoted label with `( ) [ ] { } / :` | Read as shape syntax | Quote it: `A["Data Store (DS)"]`, `-->\|"daily load"\|` |
| Lowercase `end` as a node id | Reserved word | `End`, or `endNode["end"]` |
| Spaces in an `erDiagram` entity or attribute name | Not allowed | `ORDER_LINE`, then `string LineNumber PK "comment"` |

## erDiagram shape

```mermaid
erDiagram
  ORDER ||--o{ ORDER_LINE : "has"
  ORDER {
    string OrderNumber PK
    string SourceCode PK
    string CustomerID FK
  }
  ORDER_LINE {
    string LineNumber PK
    string OrderNumber FK
    decimal Amount "per transaction"
  }
```

Cardinality: `||` exactly one, `|o` zero or one, `|{` one or more, `o{` zero or more.

## Check before you call it done

Run `node <kit>/tools/check_mermaid.mjs <file.md> [more.md ...]` on every file you touched.

- It runs the real Mermaid 11 parser over every block and exits 1 on any failure; exit 2 means its packages are missing (see [check-mermaid.md](check-mermaid.md)).
- Fix, then re-run until it reports 0 failed, and report that count when calling a diagram done.
- Run it after every edit that touches a diagram. A find-and-replace across a file can break entities in other blocks.
- If it cannot run, say so and name the blocks left unchecked.
- A wiki renders Mermaid only where it has a Mermaid macro, which may be older than 11. Name the sections that hold diagrams when handing a page over.

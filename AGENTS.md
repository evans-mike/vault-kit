# Repository guidelines

This repository is the shareable core of a note-vault system. Treat everything in it as public.

## Never commit

- Notes, journal entries, memory files or any content from a real vault.
- Names, systems, paths, ticket keys or addresses that identify an employer or a person. The deny list that catches them lives outside the repository (`~/.config/vault-kit/deny.txt`); `tools/leak_scan.py` enforces it from the pre-commit hook.
- Credentials of any kind, or personal data.

If the hook refuses a commit, fix the file. Never use `--no-verify`, and never loosen the scan to get a commit through.

## Layout

- `docs/`: the structure, the note contract, the profile schema and the extraction plan.
- `profiles/`: example profiles, read and validated by `tools/vault_profile.py` (see `docs/profiles.md`).
- `templates/`: note templates.
- `tools/`: scripts and their tests. Each script has a test file beside it.
- `skills/`: agent skills, once extracted (see `docs/extraction-plan.md`).
- `.githooks/`: this repository's own git hooks.

## Working rules

- Run `python -m unittest discover -s tools -p "test_*.py"` before committing.
- Extract from the private tooling a piece at a time, scrub it, add or port its tests, and update the status table in `docs/extraction-plan.md` in the same commit.
- American spelling. Bullets and tables over paragraphs.
- One commit per piece, with a plain sentence for its subject.
- Run `git pull` before every `git push`, in every session and tool. Other sessions commit to `origin/main` on a schedule, so a push without a pull is rejected or overwrites their work. Resolve a conflict by reading both sides; never force-push.
- Commit by name (`git commit --only -- <paths>`), never `git add -A`: another session's uncommitted files may sit in the same tree.

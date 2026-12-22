# CLAUDE.md

Guidance for Claude when working in this repository. What the tool does and how it is used: README.md.

## Tests

`python -m pytest` (setup: `pip install -r requirements-dev.txt`). Layout: `tests/test_<part>.py`, shared fixtures in `tests/conftest.py`.

- **Every code change comes with tests.** New feature: tests for it. Bug fix: first a test that fails because of the bug, then the fix. Run the whole suite before calling the work done, and report the result.
- Never weaken or delete a test just to make it pass. If behavior changed on purpose, update the test and say so.
- `xfail(strict=True, reason="KNOWN BUG: ...")` marks a known, unfixed bug. When it is fixed the suite fails until the mark is removed.
- `conftest.py` gives every test its own files, settings, history and dups folder. Keep it that way: no test may read or change the real `config.json`, `history.db` or dups folder.
- The app must keep running on Windows and Linux with the standard library only; pytest is for the tests, not the app.
- This tool moves and deletes files. Test every action from the command line (`dedup.main`) or the web server, including what happens when it fails halfway.

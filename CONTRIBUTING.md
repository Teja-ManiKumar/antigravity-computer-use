# Contributing

Issues and pull requests are welcome. This is a small, single-purpose Windows plugin, so keeping changes focused and readable matters more than adding extra abstractions.

## Before opening a PR

1. Keep tool names under 30 characters so qualified names with the `computer-use-win` server prefix stay safely under Antigravity's limit.
2. Don't commit `mcp_config.json`, `.venv/`, `__pycache__/`, or any `actions.jsonl` logs. Use `mcp_config.example.json` if the MCP config shape changes.
3. Run the relevant checks from `server/` on an unlocked Windows desktop (one at a time, since a few share the real mouse):

```powershell
.\.venv\Scripts\python.exe -B .\tests\verify_stdio.py
.\.venv\Scripts\python.exe -B .\tests\verify_mouse.py
.\.venv\Scripts\python.exe -B .\tests\verify_ink.py
.\.venv\Scripts\python.exe -B .\tests\verify_interrupt.py
.\.venv\Scripts\python.exe -B .\tests\verify_recovery.py
.\.venv\Scripts\python.exe -B .\tests\verify_calculator.py --mouse
```

4. If you add a new action or parameter, keep `rules/AGENTS.md` and `skills/computer-use/SKILL.md` in sync with `server/server.py`, and don't silently weaken emergency-stop, password-redaction, or foreground/hit-test guards.

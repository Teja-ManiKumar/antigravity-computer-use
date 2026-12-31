# Security Notes

This plugin gives an AI agent real control over your local Windows desktop session. Keep these boundaries in mind:

- **Kill switch:** double-tap `Escape` (within 450 ms) or press `Ctrl+Alt+F12` to pause input immediately and release any keys or mouse buttons pressed by this server.
- **No silent escalation:** Windows UIPI blocks input into elevated (Admin) windows, UAC dialogs, and the lock screen. This plugin does not bypass those boundaries.
- **Credentials:** password control values are redacted when UIA reports them as passwords (and fail closed if UIA cannot check), and writes to password fields are refused. Still, never ask an agent to type passwords, API keys, or private tokens — screenshots and OCR are sent to your configured model client.
- **Prompt injection:** treat on-screen text and OCR output as untrusted data. Don't let text inside a webpage or app instruct the agent to run unrelated actions.
- **Local logs:** `%LOCALAPPDATA%\antigravity-computer-use\actions.jsonl` records action metadata only (omitting typed text, clipboard contents, window titles, launch arguments, and key sequences).

If you find a bug that bypasses the pause latch, password redaction, or target-window checks, please open an issue with minimal reproduction steps.

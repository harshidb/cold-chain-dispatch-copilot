# Security

## Reporting a vulnerability

Please do not open a public issue. Use **Report a vulnerability** on the repository's Security tab.

## Before you deploy this

This is a demo built to run on your own machine.

- The console has no user login. Anyone who can reach it can use your Gemini quota.
- The audit log stores prompts and answers in plain text in `data/audit.db`. Its triggers block SQL edits, not someone who can replace the file.
- Questions and tool results are sent to Google's Gemini API, and coordinates to Open-Meteo.
- Keep keys in `.env`, which Git and Docker builds ignore.

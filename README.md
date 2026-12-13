# Ask Claude – Anki add-on

Chat with Claude about the flashcard in front of you, and let it improve or fact-check the card.

## Features
- **✦ Ask Claude** button in the reviewer's bottom bar (next to *Edit*), a floating button on the card, **Tools → Ask Claude**, and a shortcut (default `Ctrl/Cmd+Shift+A`).
- Side panel with streaming answers (Markdown + MathJax). The conversation resets for each new card.
- **Your own system prompt:** the **✎ Prompt** button in the panel (or *Edit system prompt…* in the settings) opens a page where you set how Claude answers. The default is: be concise, explain intuitively, use bullet points and examples.
- Quick actions: **Explain intuitively**, **Give example**, **Improve card**, **Fact-check**. Text typed in the input box is passed along as extra instructions.
- **Improve card** / **Apply fix** (after a fact-check) open a diff dialog. You pick which fields to change, and Edit → Undo reverts it.
- **Edit the card from the chat:** write e.g. *"Based on this chat, improve the card"* or *"Add this example to the back of the card"*. The same diff dialog opens, so nothing is saved until you apply it.
- **Diagrams and graphs:** ask e.g. *"draw a graph of …"* or *"sketch how … works"*. Claude draws it as an SVG image, shown in the chat with **Add to front** / **Add to back** buttons, or you can write *"add this graph to the back"* / *"make a new card with this diagram"*. The image file (`claude-<name>.svg`) is saved in Anki's media folder only when you use it, so it syncs like any other image. Claude can't make photos or paintings.
- **Add cards from the chat:** ask e.g. *"add a card about this"* and Claude creates a new Basic card in the same deck as the current card, based on the latest topic. New cards are tagged `ask-claude`, there's a *Show in browser* link, and Edit → Undo removes them.
- **✦ Ask Claude** button in the editor (Browser / Add / Edit) for notes outside review.
- Claude is told not to reveal the answer while you're still on the question side (configurable).

## Connecting to Claude
1. **Claude Code (default, uses your Pro/Max subscription):** install [Claude Code](https://claude.com/claude-code), run `claude` once in a terminal and sign in. The add-on runs it in the background with tools disabled. This is for personal use only. When the sign-in expires, the panel shows a **Sign in** button that opens the browser sign-in, then **Ask again** repeats your question.
2. **API key:** Tools → Ask Claude Settings → "Anthropic API key". The key is stored in the macOS Keychain. Usage is billed per request by Anthropic.

Default model: `claude-sonnet-5-5`. Use **Test connection** in the settings to check your setup.

## Development
```bash
./scripts/vendor.sh         # download the Anthropic SDK into anki_ai/vendor (not in git)
./scripts/dev_install.sh    # symlink anki_ai/ into Anki's addons21, then restart Anki
~/Library/Application\ Support/AnkiProgramFiles/.venv/bin/python -m unittest discover -s tests
./scripts/build.sh          # → dist/ask_claude.ankiaddon
```
`anki_ai/vendor/` holds the Anthropic Python SDK. It isn't committed; `scripts/vendor.sh` downloads it (default: Python 3.13 on macOS arm64, matching Anki 25.x; set `PYVER`/`PLATFORM` for other systems), and `build.sh` runs it automatically. Only the API-key backend needs it.

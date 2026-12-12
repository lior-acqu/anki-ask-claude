Settings are easier to change via **Tools → Ask Claude Settings…**, but you can edit them here too.

- `backend`: `"cli"` uses your locally installed Claude Code (signed in with your Claude Pro/Max plan). `"api"` uses an Anthropic API key (pay as you go, stored in the macOS Keychain).
- `model`: default `claude-sonnet-5-5`. Others: `claude-opus-5-5`, `claude-haiku-5-5`.
- `effort`: `low`, `medium`, `high` (API backend only; more effort = slower but more careful).
- `claude_path`: full path to the `claude` binary if it isn't found automatically.
- `shortcut`: keyboard shortcut that toggles the panel.
- `reveal_answer_on_question_side`: if `false`, Claude is told not to give away the answer while you're still on the question side.
- `show_in_card_buttons`: show the floating "Ask Claude" button and quick actions on the card.
- `system_prompt`: your own instructions for how Claude answers (style, length, format). Empty = the built-in default. Easier to edit with the "✎ Prompt" button in the panel.
- `reply_language`: e.g. `"German"`. Empty = same language as your question.
- `panel_width`: initial width of the side panel in pixels.

"""Unit tests for the Anki-independent parts. Run: python3 -m unittest discover tests"""

import json
import os
import sys
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# Import submodules without running anki_ai/__init__.py (which needs Anki).
import importlib.util
import types

pkg = types.ModuleType("anki_ai")
pkg.__path__ = [os.path.join(ROOT, "anki_ai")]
sys.modules["anki_ai"] = pkg

from anki_ai import context, prompts, render  # noqa: E402
from anki_ai.backends import claude_cli  # noqa: E402


class HtmlToText(unittest.TestCase):
    def test_strips_tags_keeps_breaks_and_media(self):
        s = 'Hello<br>World <b>bold</b> &amp; <img src="a.png"> [sound:x.mp3]<ul><li>one</li><li>two</li></ul>'
        out = context.html_to_text(s)
        self.assertIn("Hello\nWorld bold & [image: a.png] [audio: x.mp3]", out)
        self.assertIn("• one", out)
        self.assertNotIn("<", out)

    def test_empty(self):
        self.assertEqual(context.html_to_text(""), "")


class CardContextRender(unittest.TestCase):
    def make(self, side):
        return context.CardContext(
            note_type="Basic", fields={"Front": "What is 2+2?", "Back": "4"}, deck="Math",
            tags=["arith"], question="What is 2+2?", answer="What is 2+2?<hr>4", side=side,
        )

    def test_question_side_hides_back(self):
        out = self.make("question").render(reveal_answer=False)
        self.assertNotIn("Card back", out)
        self.assertIn("do not reveal", out)
        self.assertIn("[Front]", out)

    def test_answer_side_shows_back(self):
        out = self.make("answer").render(reveal_answer=False)
        self.assertIn("Card back", out)
        self.assertNotIn("do not reveal", out)


class Improvement(unittest.TestCase):
    names = ["Front", "Back"]

    def test_parse_plain_json(self):
        r = prompts.parse_improvement(json.dumps({"fields": [{"name": "Back", "value": "Four"}], "rationale": "x"}), self.names)
        self.assertEqual(r.fields, {"Back": "Four"})

    def test_parse_fenced_with_prose_and_unknown_field(self):
        text = 'Sure!\n```json\n{"fields": [{"name": "Nope", "value": "a"}, {"name": "Front", "value": "Q"}], "rationale": "r"}\n```'
        r = prompts.parse_improvement(text, self.names)
        self.assertEqual(r.fields, {"Front": "Q"})

    def test_parse_dict_form(self):
        r = prompts.parse_improvement('{"fields": {"Front": "Q"}, "rationale": ""}', self.names)
        self.assertEqual(r.fields, {"Front": "Q"})

    def test_invalid(self):
        with self.assertRaises(prompts.ImprovementParseError):
            prompts.parse_improvement("no json here", self.names)

    def test_schema_enum_and_request(self):
        s = prompts.improve_schema(self.names)
        self.assertEqual(s["properties"]["fields"]["items"]["properties"]["name"]["enum"], self.names)
        req = prompts.improve_request(self.names, "add an example")
        self.assertIn('"Front"', req)
        self.assertIn("{{c1::", req)
        self.assertIn("add an example", req)

    def test_quick_actions(self):
        self.assertEqual([a.label for a in prompts.QUICK_ACTIONS],
                         ["Explain intuitively", "Give example", "Improve card", "Fact-check"])
        self.assertTrue(prompts.factcheck_found_issues("- ❌ wrong"))
        self.assertFalse(prompts.factcheck_found_issues("- ✅ fine"))


class NewCards(unittest.TestCase):
    def test_single_card_with_latex_and_multiline_back(self):
        text = (
            "Sure, I'll add a card about the chain rule.\n\n"
            "```anki-card\nFront: What is the derivative of \\(f(g(x))\\)?\n"
            "Back: \\(f'(g(x)) \\cdot g'(x)\\)\nby the chain rule\n```\n"
        )
        visible, cards = prompts.extract_new_cards(text)
        self.assertEqual(visible, "Sure, I'll add a card about the chain rule.")
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0].front, r"What is the derivative of \(f(g(x))\)?")
        self.assertEqual(cards[0].back, r"\(f'(g(x)) \cdot g'(x)\)<br>by the chain rule")

    def test_several_cards_and_html_kept(self):
        text = "```anki-card\nFront: A\nBack: <ul>\n<li>x</li>\n</ul>\nfront: B\nback: 2\n```"
        visible, cards = prompts.extract_new_cards(text)
        self.assertEqual(visible, "")
        self.assertEqual([(c.front, c.back) for c in cards], [("A", "<ul>\n<li>x</li>\n</ul>"), ("B", "2")])

    def test_streaming_block_hidden_without_card(self):
        visible, cards = prompts.extract_new_cards("Adding it.\n```anki-card\nFront: half")
        self.assertEqual(visible, "Adding it.")
        self.assertEqual(cards, [])

    def test_plain_reply_untouched(self):
        visible, cards = prompts.extract_new_cards("Just an answer with ```python\ncode\n```")
        self.assertIn("```python", visible)
        self.assertEqual(cards, [])

    def test_system_prompt_mentions_format(self):
        self.assertIn("```anki-card", prompts.system_prompt())
        self.assertIn("```anki-edit", prompts.system_prompt())
        self.assertNotIn("anki-edit", prompts.system_prompt(chat=False))


SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50" width="100" height="50"><rect width="100" height="50" fill="white"/><text x="5" y="20">x²</text></svg>'


class Diagrams(unittest.TestCase):
    def test_extract_names_and_hide(self):
        text = f"Here is the graph.\n```anki-svg name=Median vs Mean!\n{SVG}\n```\nDone."
        diagrams, problems = prompts.extract_diagrams(text)
        self.assertEqual(problems, [])
        self.assertEqual(diagrams[0].filename, "claude-median.svg")
        self.assertEqual(diagrams[0].svg, SVG)
        self.assertEqual(prompts.hide_blocks(text), "Here is the graph.\n\nDone.")

    def test_slug_and_default_name(self):
        self.assertEqual(prompts.diagram_filename("Median vs Mean!"), "claude-median-vs-mean.svg")
        diagrams, _ = prompts.extract_diagrams(f"```anki-svg\n{SVG}\n```")
        self.assertEqual(diagrams[0].filename, "claude-diagram-1.svg")

    def test_streaming_shows_drawing_placeholder(self):
        self.assertEqual(prompts.hide_blocks("Sure.\n```anki-svg name=a\n<svg viewBox"), "Sure.\n\n*Drawing…*")
        self.assertEqual(prompts.extract_diagrams("```anki-svg name=a\n<svg")[1], ["a drawing was cut off before it was finished"])

    def test_scripts_handlers_and_external_links_removed(self):
        bad = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10" onload="alert(1)">'
               '<script>alert(2)</script><foreignObject><div>x</div></foreignObject>'
               '<image href="https://evil.example/x.png"/><a href="#ok"><rect onclick="x()" width="1" height="1"/></a></svg>')
        clean = prompts.clean_svg(bad)
        for gone in ("onload", "script", "alert", "foreignObject", "evil", "onclick"):
            self.assertNotIn(gone, clean)
        self.assertIn('href="#ok"', clean)

    def test_invalid_svg_reported(self):
        diagrams, problems = prompts.extract_diagrams("```anki-svg name=x\n<svg><g></svg>\n```")
        self.assertEqual(diagrams, [])
        self.assertIn("claude-x.svg", problems[0])
        with self.assertRaises(prompts.DiagramError):
            prompts.clean_svg("no drawing")

    def test_missing_namespace_added(self):
        self.assertIn('xmlns="http://www.w3.org/2000/svg"', prompts.clean_svg('<svg viewBox="0 0 1 1"></svg>'))

    def test_prompt_explains_format(self):
        self.assertIn("```anki-svg", prompts.system_prompt())
        self.assertNotIn("anki-svg", prompts.system_prompt(chat=False))


class ReviewDiff(unittest.TestCase):
    def diff(self, old, new, images=None):
        from anki_ai.improve import word_diff_html
        return word_diff_html(old, new, images)

    def test_formula_is_one_token(self):
        old = r"Kausalität \(x_1(t)=x_2(t)\) gilt in der Formulierung"
        new = r"Kausalität \(x_1(t)=x_2(t)\) gilt hier"
        out = self.diff(old, new)
        self.assertIn(r'<span class="math">\(x_1(t)=x_2(t)\)</span>', out)  # unchanged and whole
        self.assertIn('<span class="del">in der Formulierung</span>', out)
        self.assertIn('<span class="ins">hier</span>', out)

    def test_changed_formula_replaced_whole(self):
        out = self.diff(r"\(a<b\)", r"\(a\le b\)")
        self.assertIn(r'<span class="del"><span class="math">\(a&lt;b\)</span></span>', out)
        self.assertIn(r'<span class="ins"><span class="math">\(a\le b\)</span></span>', out)

    def test_display_math_and_images(self):
        out = self.diff("x", 'x<br>\\[E=mc^2\\]<br><img src="claude-g.svg">', {"claude-g.svg": "<svg/>"})
        self.assertIn(r'<span class="math">\[E=mc^2\]</span>', out)
        self.assertIn('src="data:image/svg+xml;base64,', out)
        self.assertIn('<img src="median.png"', self.diff('<img src="median.png">', ""))


class SystemPromptStyle(unittest.TestCase):
    def test_default_style_when_empty(self):
        for empty in ("", "   ", None):
            self.assertIn(prompts.DEFAULT_STYLE, prompts.system_prompt(style=empty))

    def test_custom_style_replaces_default_and_fixed_rules_stay(self):
        p = prompts.system_prompt(style="Answer like a pirate.", language="German")
        self.assertIn("Answer like a pirate.", p)
        self.assertNotIn(prompts.DEFAULT_STYLE, p)
        for fixed in ("LaTeX", "```anki-card", "```anki-edit", "Always reply in German."):
            self.assertIn(fixed, p)
        # The user's style comes before the card formats, which must win on conflicts.
        self.assertLess(p.index("pirate"), p.index("```anki-edit"))

    def test_improve_flow_has_no_style(self):
        self.assertNotIn("pirate", prompts.system_prompt(chat=False, style="Answer like a pirate."))


class ChatEdits(unittest.TestCase):
    fields = {"Front": "Derivative of x^2?", "Back": "2x"}

    def test_edit_one_field_keeps_latex_and_hides_block(self):
        text = "Adding the example.\n```anki-edit\n[[Field: back]]\n2x<br>e.g. \\(\\frac{d}{dx}3^2\\)\n[[End]]\n```\n"
        edits, bad = prompts.extract_edits(text, self.fields)
        self.assertEqual(edits, {"Back": "2x<br>e.g. \\(\\frac{d}{dx}3^2\\)"})
        self.assertFalse(bad)
        self.assertEqual(prompts.hide_blocks(text), "Adding the example.")

    def test_several_fields_and_code_fence_inside_value(self):
        text = "```anki-edit\n[[Field: Front]]\nQ\n[[Field: Back]]\n<pre>```py\nx\n```</pre>\n[[End]]\n```"
        edits, bad = prompts.extract_edits(text, self.fields)
        self.assertEqual(edits, {"Front": "Q", "Back": "<pre>```py<br>x<br>```</pre>"})
        self.assertFalse(bad)

    def test_cut_off_edit_is_never_used(self):
        text = "Sure.\n```anki-edit\n[[Field: Back]]\n2x, because"
        self.assertEqual(prompts.extract_edits(text, self.fields), ({}, True))
        self.assertEqual(prompts.hide_blocks(text), "Sure.")

    def test_unknown_and_unchanged_fields(self):
        text = "```anki-edit\n[[Field: Nope]]\na\n[[Field: Back]]\n2x\n[[End]]\n```"
        self.assertEqual(prompts.extract_edits(text, self.fields), ({}, True))

    def test_plain_lines_become_breaks(self):
        text = "```anki-edit\n[[Field: Back]]\n2x\nmore\n[[End]]\n```"
        self.assertEqual(prompts.extract_edits(text, self.fields)[0], {"Back": "2x<br>more"})

    def test_edit_and_new_card_together(self):
        text = "Both.\n```anki-card\nFront: A\nBack: B\n```\n```anki-edit\n[[Field: Back]]\n3\n[[End]]\n```"
        self.assertEqual(len(prompts.extract_new_cards(text)[1]), 1)
        self.assertEqual(prompts.extract_edits(text, self.fields), ({"Back": "3"}, False))
        self.assertEqual(prompts.hide_blocks(text), "Both.")

    def test_ordinary_reply(self):
        self.assertEqual(prompts.extract_edits("Just text", self.fields), ({}, False))


class CliStream(unittest.TestCase):
    def test_partial_messages(self):
        p = claude_cli.StreamParser()
        lines = [
            {"type": "system", "subtype": "init"},
            {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hel"}}},
            {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "hmm"}}},
            {"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "lo"}}},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "Hello"}]}},
            {"type": "result", "subtype": "success", "is_error": False, "result": "Hello"},
        ]
        deltas = [d for l in lines for d in p.feed(json.dumps(l))]
        self.assertEqual(deltas, ["Hel", "lo"])
        self.assertEqual(p.text, "Hello")
        self.assertIsNone(p.error)

    def test_no_partials_falls_back_to_assistant_message(self):
        p = claude_cli.StreamParser()
        deltas = list(p.feed(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "Hi"}]}})))
        self.assertEqual(deltas, ["Hi"])

    def test_error_result(self):
        p = claude_cli.StreamParser()
        p.feed(json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": "Not logged in · Please run /login"}))
        self.assertIn("Not logged in", p.error)
        self.assertIsInstance(claude_cli._make_error(p.error), claude_cli.NotSignedIn)
        self.assertNotIsInstance(claude_cli._make_error("usage limit reached"), claude_cli.NotSignedIn)

    def test_garbage_lines_ignored(self):
        p = claude_cli.StreamParser()
        self.assertEqual(list(p.feed("not json")), [])

    def test_flatten(self):
        msgs = [{"role": "user", "content": "A"}, {"role": "assistant", "content": "B"}, {"role": "user", "content": "C"}]
        out = claude_cli.flatten_conversation(msgs)
        self.assertIn("A", out)
        self.assertIn("B", out)
        self.assertTrue(out.rstrip().endswith("C"))
        self.assertEqual(claude_cli.flatten_conversation(msgs[:1]), "A")

    def test_fake_cli_end_to_end(self):
        """Runs the backend against a fake `claude` script to exercise the subprocess plumbing."""
        import tempfile
        d = tempfile.mkdtemp()
        fake = os.path.join(d, "claude")
        with open(fake, "w") as f:
            f.write("#!/bin/sh\n"
                    "cat > /dev/null\n"
                    "echo '{\"type\":\"stream_event\",\"event\":{\"type\":\"content_block_delta\",\"delta\":{\"type\":\"text_delta\",\"text\":\"Hi \"}}}'\n"
                    "echo '{\"type\":\"stream_event\",\"event\":{\"type\":\"content_block_delta\",\"delta\":{\"type\":\"text_delta\",\"text\":\"there\"}}}'\n"
                    "echo '{\"type\":\"result\",\"subtype\":\"success\",\"is_error\":false,\"result\":\"Hi there\"}'\n")
        os.chmod(fake, 0o755)
        b = claude_cli.ClaudeCliBackend("claude-sonnet-5-5", fake)
        got = []
        text = b.stream("sys", [{"role": "user", "content": "q"}], got.append, threading.Event())
        self.assertEqual(text, "Hi there")
        self.assertEqual(got, ["Hi ", "there"])

    def _fake(self, body):
        import tempfile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        fake = os.path.join(tmp.name, "claude")
        with open(fake, "w") as f:
            f.write("#!/bin/sh\n" + body)
        os.chmod(fake, 0o755)
        return claude_cli.ClaudeCliBackend("m", fake)

    def test_expired_sign_in_is_an_error_not_a_reply(self):
        """Claude Code 2.1 sends the failure as a synthetic assistant message plus an error result."""
        msg = "Failed to authenticate: this login reached its time limit. Run `claude auth login` to sign in again"
        lines = [
            {"type": "assistant", "message": {"model": "<synthetic>", "content": [{"type": "text", "text": msg}]}},
            {"type": "result", "subtype": "success", "is_error": True, "result": msg},
        ]
        b = self._fake("cat > /dev/null\ncat <<'END'\n" + "\n".join(map(json.dumps, lines)) + "\nEND\nexit 1\n")
        got = []
        with self.assertRaises(claude_cli.NotSignedIn):
            b.stream("s", [{"role": "user", "content": "q"}], got.append, threading.Event())
        self.assertEqual(got, [])

    def test_sign_in_success_failure_cancel_timeout(self):
        ok = self._fake('[ "$1 $2 $3" = "auth login --claudeai" ] || exit 1\n')
        ok.sign_in(threading.Event())
        with self.assertRaises(claude_cli.NotSignedIn):
            self._fake("exit 1\n").sign_in(threading.Event())
        cancelled = threading.Event()
        cancelled.set()
        with self.assertRaises(claude_cli.Cancelled):
            self._fake("exec sleep 30\n").sign_in(cancelled)
        with self.assertRaises(claude_cli.NotSignedIn):
            self._fake("exec sleep 30\n").sign_in(threading.Event(), timeout=0.3)

    def test_fake_cli_drops_unknown_flag(self):
        import tempfile
        d = tempfile.mkdtemp()
        fake = os.path.join(d, "claude")
        with open(fake, "w") as f:
            f.write("#!/bin/sh\n"
                    "for a in \"$@\"; do if [ \"$a\" = \"--tools\" ]; then echo \"error: unknown option '--tools'\" >&2; exit 1; fi; done\n"
                    "cat > /dev/null\n"
                    "echo '{\"type\":\"assistant\",\"message\":{\"content\":[{\"type\":\"text\",\"text\":\"ok\"}]}}'\n")
        os.chmod(fake, 0o755)
        b = claude_cli.ClaudeCliBackend("m", fake)
        self.assertEqual(b.stream("s", [{"role": "user", "content": "q"}], lambda _: None, threading.Event()), "ok")
        self.assertIn("--tools", b._dropped_flags)


@unittest.skipIf(importlib.util.find_spec("markdown") is None, "markdown not installed (it ships with Anki)")
class Render(unittest.TestCase):
    def test_math_survives_markdown(self):
        out = render.markdown_to_html(r"**Mean** is \(\mu_1 = \frac{a_1}{n}\) and $x_2$ and $$a*b$$")
        self.assertIn(r"\(\mu_1 = \frac{a_1}{n}\)", out)
        self.assertIn(r"\(x_2\)", out)
        self.assertIn(r"\[a*b\]", out)
        self.assertIn("<strong>Mean</strong>", out)

    def test_prices_are_not_math(self):
        out = render.markdown_to_html("It costs $5 and $10 total.")
        self.assertNotIn(r"\(", out)


if __name__ == "__main__":
    unittest.main()

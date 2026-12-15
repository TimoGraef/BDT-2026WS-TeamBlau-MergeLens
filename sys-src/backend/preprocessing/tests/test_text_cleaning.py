import unittest

from text_cleaning import clean_text


class TestTextCleaning(unittest.TestCase):

    def test_missing_text(self):
        self.assertEqual(clean_text(None), "")

    def test_empty_text(self):
        self.assertEqual(clean_text(""), "")

    def test_html_comments(self):
        text = "<!-- Template instruction -->Fix login bug"
        self.assertEqual(clean_text(text), "Fix login bug")

    def test_multiline_comments(self):
        text = "<!-- First line\nSecond line -->Fix bug"
        self.assertEqual(clean_text(text), "Fix bug")

    def test_whitespace(self):
        text = "  Fix login bug   "
        self.assertEqual(clean_text(text), "Fix login bug")

    def test_line_endings(self):
        text = "First line\r\nSecond line"
        self.assertEqual(
            clean_text(text),
            "First line\nSecond line"
        )

    def test_empty_lines(self):
        text = "First paragraph\n\n\n\nSecond paragraph"
        self.assertEqual(
            clean_text(text),
            "First paragraph\n\nSecond paragraph"
        )

    def test_unicode(self):
        self.assertEqual(clean_text("Cafe\u0301"), "Café")

    def test_preserve_markdown(self):
        text = "## Changes\n- Fixed `login()`\n- [x] Tests"
        self.assertEqual(clean_text(text), text)

    def test_preserve_code(self):
        text = "```python\nif True:\n    print('Hello')\n```"
        self.assertEqual(clean_text(text), text)

    def test_control_characters(self):
        self.assertEqual(clean_text("Fix\x00 bug\x07"), "Fix bug")

    def test_preserve_unicode_symbols(self):
        text = "Fix café 🚀 — src/api/user.py"
        self.assertEqual(clean_text(text), text)

    def test_preserve_fenced_code(self):
        text = "```html\n<!-- meaningful comment -->\n\n\n<div>test</div>\n```"
        self.assertEqual(clean_text(text), text)

    def test_preserve_inline_code(self):
        text = "Use `<!-- example -->` in the template"
        self.assertEqual(clean_text(text), text)

    def test_preserve_indented_code(self):
        self.assertEqual(clean_text("    print('hello')"), "    print('hello')")

    def test_comment_between_words(self):
        self.assertEqual(clean_text("Fix<!-- template -->bug"), "Fix bug")

    def test_markdown_hard_break(self):
        text = "First line  \nSecond line"
        self.assertEqual(clean_text(text), text)

    def test_whitespace_only(self):
        self.assertEqual(clean_text("  \n\t"), "")

    def test_idempotence(self):
        text = "  Fix bug\r\n\n\n<!-- template -->\n`foo()`  "
        self.assertEqual(clean_text(clean_text(text)), clean_text(text))


if __name__ == "__main__":
    unittest.main()
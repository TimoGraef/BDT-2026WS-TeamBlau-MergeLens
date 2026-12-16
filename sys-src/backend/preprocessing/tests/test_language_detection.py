"""Unit tests for PR language detection."""

import unittest
from unittest.mock import patch

import polars as pl

from language_detection import (
    LanguageDetectionConfig,
    extract_language_text,
    has_sufficient_text,
    detect_pr_language,
    filter_by_language,
)


class TestLanguageDetection(unittest.TestCase):

    def test_missing_text(self):

        result = detect_pr_language(None, None)

        self.assertEqual(result, "insufficient_text")

    def test_empty_text(self):

        result = detect_pr_language("", "")

        self.assertEqual(result, "insufficient_text")

    def test_short_text(self):

        result = detect_pr_language("Fix bug", "")

        self.assertEqual(result, "insufficient_text")

    def test_version_number(self):

        result = detect_pr_language("v2.1.0", None)

        self.assertEqual(result, "insufficient_text")

    def test_remove_urls(self):

        result = extract_language_text(
            "Fix bug https://github.com/example/project"
        )

        self.assertEqual(result, "Fix bug")

    def test_remove_inline_code(self):

        result = extract_language_text(
            "Fix `getUserById()` function"
        )

        self.assertEqual(result, "Fix function")

    def test_remove_code_blocks(self):

        result = extract_language_text(
            "Fix bug\n```python\nprint('hello')\n```"
        )

        self.assertEqual(result, "Fix bug")

    def test_remove_file_paths(self):

        result = extract_language_text(
            "Update src/backend/main.py"
        )

        self.assertEqual(result, "Update")

    def test_remove_technical_identifiers(self):

        result = extract_language_text(
            "Fix getUserById user_account API"
        )

        self.assertEqual(result, "Fix")

    def test_preserve_unicode_letters(self):

        result = extract_language_text(
            "Änderung für die Benutzeroberfläche"
        )

        self.assertEqual(
            result,
            "Änderung für die Benutzeroberfläche",
        )

    def test_cjk_text_evidence(self):

        result = has_sufficient_text(
            "修复用户无法正常登录系统的问题",
            LanguageDetectionConfig(),
        )

        self.assertTrue(result)

    def test_configurable_thresholds(self):

        config = LanguageDetectionConfig(
            min_alpha_chars=3,
            min_words=1,
        )

        self.assertTrue(
            has_sufficient_text("Fix", config)
        )

    def test_english_text(self):

        result = detect_pr_language(
            "Fix user authentication",
            "This change resolves an issue that prevents "
            "users from logging into their accounts.",
        )

        self.assertEqual(result, "english")

    def test_german_text(self):

        result = detect_pr_language(
            "Fehler bei der Anmeldung beheben",
            "Diese Änderung behebt einen Fehler, "
            "der die Anmeldung der Benutzer verhindert.",
        )

        self.assertEqual(result, "non_english")

    def test_french_text(self):

        result = detect_pr_language(
            "Correction du problème de connexion",
            "Cette modification permet aux utilisateurs "
            "de se connecter correctement à leur compte.",
        )

        self.assertEqual(result, "non_english")

    @patch("language_detection.classify_text")
    def test_mixed_language_retained(self, mock_classify):

        mock_classify.side_effect = [
            "non_english",
            "english",
            "non_english",
        ]

        result = detect_pr_language(
            "Fix the authentication problem",
            "Diese Änderung behebt einen Fehler.",
        )

        self.assertEqual(result, "uncertain")


class TestLanguageFiltering(unittest.TestCase):

    def setUp(self):

        self.data = pl.DataFrame(
            {
                "pr_id": [1, 2, 3, 4, 5],
                "title": [
                    "English example",
                    "German example",
                    "Uncertain example",
                    "",
                    None,
                ],
                "description": [
                    "Description one",
                    "Description two",
                    None,
                    "",
                    None,
                ],
                "merged": [
                    True, False, True, False, True,
                ],
            },
            schema={
                "pr_id": pl.Int64,
                "title": pl.String,
                "description": pl.String,
                "merged": pl.Boolean,
            },
        )

    @patch("language_detection.detect_pr_language")
    def test_filtering(self, mock_detect):

        mock_detect.side_effect = [
            "english",
            "non_english",
            "uncertain",
            "insufficient_text",
            "insufficient_text",
        ]

        filtered, statistics = filter_by_language(self.data)

        self.assertEqual(
            filtered["pr_id"].to_list(),
            [1, 3, 4, 5],
        )

        self.assertEqual(
            statistics,
            {
                "input_records": 5,
                "english": 1,
                "non_english": 1,
                "uncertain": 1,
                "insufficient_text": 2,
                "remaining_records": 4,
            },
        )

    def test_missing_column(self):

        data = self.data.drop("description")

        with self.assertRaises(ValueError):
            filter_by_language(data)

    def test_invalid_column_type(self):

        data = self.data.with_columns(
            pl.lit(123).alias("title")
        )

        with self.assertRaises(ValueError):
            filter_by_language(data)

    def test_empty_dataframe(self):

        data = self.data.head(0)

        filtered, statistics = filter_by_language(data)

        self.assertEqual(filtered.height, 0)
        self.assertEqual(statistics["input_records"], 0)
        self.assertEqual(statistics["remaining_records"], 0)

    @patch("language_detection.detect_pr_language")
    def test_preserve_original_data(self, mock_detect):

        mock_detect.return_value = "english"

        original = self.data.clone()

        filtered, _ = filter_by_language(self.data)

        self.assertTrue(self.data.equals(original))
        self.assertTrue(filtered.equals(original))

    @patch("language_detection.detect_pr_language")
    def test_all_records_excluded(self, mock_detect):

        mock_detect.return_value = "non_english"

        filtered, statistics = filter_by_language(self.data)

        self.assertEqual(filtered.height, 0)
        self.assertEqual(statistics["non_english"], 5)


if __name__ == "__main__":
    unittest.main()
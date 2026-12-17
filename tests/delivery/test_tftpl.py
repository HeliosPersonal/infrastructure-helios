import os
import shutil
import tempfile
import unittest

import tftpl


class RenderTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="tftpl-test-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def _render(self, text, variables):
        path = os.path.join(self.dir, "fixture.alloy.tftpl")
        with open(path, "w") as fh:
            fh.write(text)
        return tftpl.render(path, variables)

    def test_replaces_each_placeholder(self):
        self.assertEqual(self._render('a = "${x}" b = "${y}"', {"x": "1", "y": "2"}),
                         'a = "1" b = "2"')

    def test_repeated_placeholder_replaced_everywhere(self):
        self.assertEqual(self._render("${x}-${x}", {"x": "v"}), "v-v")

    def test_non_string_value_rendered_as_text(self):
        self.assertEqual(self._render("q=${n}", {"n": 3}), "q=3")

    def test_double_dollar_brace_renders_as_literal_placeholder(self):
        self.assertEqual(self._render("$${x}", {}), "${x}")

    def test_escape_does_not_consume_a_real_placeholder(self):
        self.assertEqual(self._render("$${x} ${y}", {"y": "Y"}), "${x} Y")

    def test_dollar_without_brace_is_left_alone(self):
        self.assertEqual(self._render("cost $5 and $$x and $x", {}), "cost $5 and $$x and $x")

    def test_plain_text_without_variables_is_unchanged(self):
        self.assertEqual(self._render("plain text\n", {}), "plain text\n")

    def test_inserted_value_is_not_reinterpreted(self):
        self.assertEqual(self._render("${x}", {"x": "${y}"}), "${y}")
        self.assertEqual(self._render("${x}", {"x": "$${y}"}), "$${y}")

    def test_placeholder_without_value_raises_keyerror(self):
        with self.assertRaises(KeyError) as cm:
            self._render("${x}", {})
        self.assertIn("x", str(cm.exception))

    def test_second_missing_placeholder_raises_keyerror(self):
        with self.assertRaises(KeyError):
            self._render("${x} ${y}", {"x": "1"})

    def test_supplied_variable_not_in_template_raises_valueerror(self):
        with self.assertRaises(ValueError) as cm:
            self._render("${x}", {"x": "1", "extra": "2"})
        self.assertIn("extra", str(cm.exception))

    def test_variable_only_in_escaped_form_counts_as_unused(self):
        with self.assertRaises(ValueError):
            self._render("$${x}", {"x": "1"})

    def test_unused_variable_with_empty_template_raises_valueerror(self):
        with self.assertRaises(ValueError):
            self._render("", {"x": "1"})


if __name__ == "__main__":
    unittest.main()

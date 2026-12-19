import os
import re
import unittest

MODULE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "terraform", "openobserve-config")

SECRET_VARIABLES = ("openobserve_username", "openobserve_password", "telegram_bot_token")
TOKEN_LITERAL = re.compile(r"\bbot\d{6,}:[A-Za-z0-9_-]{20,}")
INFISICAL_NAMES = (
    "OPENOBSERVE_ROOT_USER_EMAIL", "OPENOBSERVE_ROOT_USER_PASSWORD",
    "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")


def _read(name):
    with open(os.path.join(MODULE, name), encoding="utf-8") as fh:
        return fh.read()


class OpenObserveConfigSecretsTests(unittest.TestCase):
    def test_secret_variables_are_sensitive_and_have_no_default(self):
        text = _read("variables.tf")
        for name in SECRET_VARIABLES:
            with self.subTest(variable=name):
                block = re.search(r'variable\s+"%s"\s*\{(.*?)\n\}' % name, text, re.S)
                self.assertIsNotNone(block, "variable %s is missing" % name)
                self.assertRegex(block.group(1), r"sensitive\s*=\s*true")
                self.assertNotRegex(block.group(1), r"(?m)^\s*default\s*=")

    def test_chat_id_has_no_default(self):
        block = re.search(r'variable\s+"telegram_chat_id"\s*\{(.*?)\n\}', _read("variables.tf"), re.S)
        self.assertIsNotNone(block)
        self.assertNotRegex(block.group(1), r"(?m)^\s*default\s*=")

    def test_token_and_chat_id_are_validated(self):
        text = _read("variables.tf")
        token = re.search(r'variable\s+"telegram_bot_token"\s*\{(.*?)\n\}', text, re.S).group(1)
        chat = re.search(r'variable\s+"telegram_chat_id"\s*\{(.*?)\n\}', text, re.S).group(1)
        self.assertIn("validation", token)
        self.assertIn("validation", chat)
        self.assertIn("[0-9]{6,}", token)

    def test_no_secret_literal_in_the_module(self):
        for name in sorted(os.listdir(MODULE)):
            if name.endswith((".tf", ".sh", ".md")):
                with self.subTest(file=name):
                    self.assertIsNone(TOKEN_LITERAL.search(_read(name)), "%s holds a Telegram token" % name)

    def test_no_tfvars_or_state_in_the_module(self):
        for name in os.listdir(MODULE):
            self.assertFalse(name.endswith((".tfvars", ".tfstate", ".tfplan")), name)

    def test_wrapper_reads_every_secret_from_infisical(self):
        script = _read("tf.sh")
        self.assertIn("infisical run", script)
        self.assertIn("/openobserve-config", script)
        self.assertIn("INFISICAL_DOMAIN", script)  # the project is on the EU cloud
        code = "\n".join(l for l in script.splitlines() if not l.lstrip().startswith("#"))
        self.assertEqual(code.count("infisical run"), 1)
        for name in INFISICAL_NAMES:
            with self.subTest(secret=name):
                self.assertIn(name, script)
        for name in SECRET_VARIABLES + ("telegram_chat_id",):
            self.assertIn("TF_VAR_%s" % name, script)
        self.assertNotIn("kubectl -n monitoring get secret", script)
        self.assertTrue(os.access(os.path.join(MODULE, "tf.sh"), os.X_OK))

    def test_readme_documents_the_infisical_paths(self):
        readme = _read("README.md")
        for name in INFISICAL_NAMES:
            with self.subTest(secret=name):
                self.assertIn(name, readme)
        self.assertNotIn("export TF_VAR_", readme)


if __name__ == "__main__":
    unittest.main()

"""Tests for vault_sensitive.py, the vault write guard's scanner.

Run: python -m unittest discover -s tools -p "test_*.py"
"""
import unittest

import vault_sensitive as vs

PAT = "dapi" + "0123456789abcdef" * 2
JWT = ".".join(["eyJ" + "a" * 12, "b" * 12, "c" * 12])


def rules(text, **kwargs):
    """Returns the sorted rule names found in `text`."""
    return sorted({f.rule for f in vs.scan(text, **kwargs)})


class TestRules(unittest.TestCase):
    def test_databricks_token_and_jwt_are_found(self):
        self.assertEqual(rules(f"token {PAT}\nand {JWT}"), ["databricks-pat", "jwt"])

    def test_password_assignment_is_found_but_a_placeholder_is_not(self):
        self.assertEqual(rules("password = Sup3rSecret!"), ["conn-secret"])
        self.assertEqual(rules("password = <your password>"), [])
        self.assertEqual(rules("client_secret: ${CLIENT_SECRET}"), [])

    def test_ssn_and_card_are_found_only_in_their_shapes(self):
        self.assertEqual(rules("ssn 123-45-6789"), ["ssn"])
        self.assertEqual(rules("visa 4111 1111 1111 1111"), ["card"])
        self.assertEqual(rules("job id 4111111111111112"), [])

    def test_counts_ids_and_money_are_never_flagged(self):
        self.assertEqual(rules("warehouse_prod has 1,234,567 rows; job 927301847561; cost 4500000"), [])


def b64(text):
    import base64
    return base64.b64encode(text.encode()).decode()


class TestCredentialShapes(unittest.TestCase):
    def test_json_and_markdown_keys_are_found(self):
        for text in ('"password": "hunter22"', '"client_secret": "abcDEF123xyz"', "'api_key': 'abc123xyz789'",
                     "**password**: Hunter22x", "**password:** Hunter22x", '{"db": {"pwd" : "hunter22"}}'):
            with self.subTest(text=text):
                self.assertEqual(rules(text), ["conn-secret"])

    def test_values_the_old_exemption_let_through_are_found(self):
        for text in ("password = Summerhouse", 'password = "correct horse battery"', "password = pa$$w0rd!",
                     "password = Abc(123)[x]", "password = {Abc123x}", "password = 50%Sunny", "password=Summerhouse,"):
            with self.subTest(text=text):
                self.assertEqual(rules(text), ["conn-secret"])

    def test_more_keywords_are_found(self):
        for text in ("secret = a1b2c3d4e5", "token: ab12cd34ef56", "auth_token=Zq81xPlmnb", "AUTH-TOKEN: Zq81xPlmnb",
                     "private_key: Zq81xPlmnbQ==", "https://user:Summerhouse@host/x"):
            with self.subTest(text=text):
                self.assertEqual(rules(text), ["conn-secret"])

    def test_explicit_placeholders_and_references_are_not_found(self):
        for text in ("password = <your-password>", 'password = "<your password>"', "password: ${DB_PASSWORD}",
                     "password = $DB_PASSWORD", "password = %DB_PASS%", "password = {{ db_password }}", "password = changeme",
                     "password = xxxxxxxx", "password = your-password-here", "client_secret = AZURE_CLIENT_SECRET",
                     "client_secret: kv-client-secret", "password: stored in Key Vault", "**Client secret**: stored in Key Vault",
                     "token: expires in 1h", 'password = os.environ["X"]', "password = get_password()",
                     "password = settings.db.password", "secret: [REDACTED]", "secret: <redacted>",
                     '"token": "3fa85f64-5717-4562-b3fc-2c963f66afa6"', 'password=credential["token"],', '"private-key": "a private key",', '{token: math.log(1 + len(rows))}', "password: required", "token = Bearer"):
            with self.subTest(text=text):
                self.assertEqual(rules(text), [])

    def test_vendor_tokens_are_found(self):
        cases = {
            "github-token": ["ghp" + "_" + "a1B2" * 9, "github" + "_pat_" + "A1b2C3d4E5f6G7h8I9j0K1_" + "x" * 20],
            "slack-token": ["xox" + "b-123456789012-abcdefABCDEF1234"],
            "stripe-key": ["sk" + "_live_" + "a1B2c3D4e5F6g7H8i9"],
            "google-api-key": ["AI" + "za" + "SyA1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q"],
            "aws-key": ["AS" + "IA" + "ABCDEFGHIJKLMNOP", "AK" + "IA" + "ABCDEFGHIJKLMNOP"],
            "private-key": ["-----BEGIN PGP PRIVATE KEY" + " BLOCK-----"],
            "basic-auth": ["Authorization: Basic " + b64("svc:Hunter22"), "-H 'Authorization: Basic " + b64("svc:Hunter22") + "'"],
            "conn-secret": ["AccountKey=" + "A1b2C3d4" * 11 + "==", "SharedAccessKey=" + "A1b2C3d4" * 6],
            "ado-pat": ["pat = " + "a2b3c4d5e6f7" * 4 + "a2b3", 'token: "' + "a2b3c4d5e6f7" * 4 + 'a2b3"'],
        }
        for rule, texts in cases.items():
            for text in texts:
                with self.subTest(rule=rule, text=text[:12]):
                    self.assertIn(rule, rules(text))

    def test_look_alikes_are_not_found(self):
        for text in ("Authorization: Basic <base64 of user:pass>", "Authorization: Basic " + b64("nocolonhereatall"),
                     "ghp_ prefix is used by GitHub", "sk_live_ keys start with sk", "xoxb- tokens", "AIza keys",
                     "pat = " + "abcdefgh" * 6 + "abcd"):
            with self.subTest(text=text):
                self.assertEqual(rules(text), [])


class TestScanSpeed(unittest.TestCase):
    """A 160 KB input of any shape must scan well inside the hook's deadline."""

    def test_adversarial_inputs_scan_in_linear_time(self):
        import time
        size = 160_000
        shapes = {
            "scheme": "a." * (size // 2), "jwt": "eyJ-" * (size // 4), "jwt-dots": "eyJ" + "a" * 20 + "." * 1 + "b." * (size // 2),
            "url": "a://b:" * (size // 6), "url-no-slash": "a://" + "b:" * (size // 2), "bearer": "Bearer " * (size // 7),
            "bearer-token": "Bearer " + "a" * size, "keyword": "password=\"" * (size // 10), "keyword-sp": "token" + " " * size,
            "markdown": "**password**" * (size // 12), "email": "a@" * (size // 2), "email-dots": "x@" + "a." * (size // 2) + "-",
            "digits": "1 " * (size // 2), "pat": "pat=" + "a2" * (size // 2), "basic": "Authorization: Basic " + "A" * size,
            "vendor": "ghp_xoxb-AIza_github_pat_sk_live_" * (size // 36), "basic-many": "Authorization: Basic " * (size // 21),
            "pem": "-----BEGIN " * (size // 11), "accountkey": "AccountKey=" * (size // 11), "quotes": "'password': '" * (size // 13),
            "secret-words": "secret: " * (size // 8), "asia": "ASIA" * (size // 4), "star": "*" * size,
            "sas": "&sig=" * (size // 5), "dashes": "-" * size, "words": "password " * (size // 9),
        }
        for name, text in shapes.items():
            with self.subTest(shape=name):
                start = time.perf_counter()
                vs.scan(text)
                self.assertLess(time.perf_counter() - start, 2.0)


class TestEmails(unittest.TestCase):
    def test_company_addresses_are_allowed(self):
        self.assertEqual(rules("ask jane.doe@example.com or team@example.org"), [])

    def test_subdomains_of_an_allowed_domain_are_allowed(self):
        self.assertEqual(rules("noreply@mail.example.com"), [])

    def test_a_look_alike_domain_is_not_allowed(self):
        self.assertEqual(rules("jane@evilexample.com"), ["email"])

    def test_a_personal_address_is_found(self):
        self.assertEqual(rules("write to jane.doe@gmail.com"), ["email"])

    def test_url_userinfo_is_a_host_not_a_person(self):
        self.assertEqual(rules("clone https://org@dev.azure.com/org/_git/x"), [])

    def test_a_missing_allowlist_allows_nothing(self):
        self.assertEqual(rules("jane@example.com", allow=(set(), set())), ["email"])


class TestBaseline(unittest.TestCase):
    def test_a_finding_already_in_the_file_is_not_new(self):
        before = "contact jane@gmail.com"
        after = before + "\nand more text"
        self.assertEqual(vs.new_findings(after, vs.keys(vs.scan(before))), [])

    def test_a_second_address_is_new(self):
        before = "contact jane@gmail.com"
        after = before + "\nand joe@gmail.com"
        found = vs.new_findings(after, vs.keys(vs.scan(before)))
        self.assertEqual([f.rule for f in found], ["email"])
        self.assertEqual(found[0].line, 2)


class TestDescribe(unittest.TestCase):
    def test_a_description_names_rule_place_and_length_but_never_the_value(self):
        finding = vs.scan(f"line one\ntoken {PAT}")[0]
        text = vs.describe(finding, "notes/x.md")
        self.assertIn("notes/x.md line 2", text)
        self.assertIn("a Databricks personal access token", text)
        self.assertNotIn(PAT, text)
        self.assertNotIn("0123456789abcdef", text)

    def test_digit_rules_are_measured_in_digits(self):
        finding = vs.scan("ssn 123-45-6789")[0]
        self.assertIn("(9 digits)", vs.describe(finding, "a.md"))


if __name__ == "__main__":
    unittest.main()

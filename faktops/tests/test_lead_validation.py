import unittest
from app import validated


class LeadValidationTests(unittest.TestCase):
    def test_site_contact_and_consent(self):
        for contact in ("@example_user", "+7 (900) 123-45-67", "89001234567"):
            with self.subTest(contact=contact):
                result = validated({"contact": contact, "consent": "yes", "site_url": "example.ru"})
                self.assertEqual(result["contact"], contact)
                self.assertEqual(result["site_url"], "https://example.ru")
                self.assertEqual(result["email"], "")
                self.assertEqual(result["company"], "")
                self.assertEqual(result["scenario"], "")
                self.assertEqual(result["systems"], "")
                self.assertEqual(result["note"], "")

    def test_invalid_contact(self):
        for contact in ("", "abc", "123", "@bad", "name@example", "name@example.ru", "1234567890123456"):
            with self.subTest(contact=contact), self.assertRaises(ValueError):
                validated({"contact": contact, "consent": "yes", "site_url": "example.ru"})

    def test_consent_required(self):
        with self.assertRaises(ValueError):
            validated({"contact": "@example_user", "site_url": "example.ru"})

    def test_site_required_and_invalid(self):
        for value in ("", "localhost", "http://127.0.0.1", "http://private.local", "ftp://example.ru", "https://user:pass@example.ru", "https://example.ru:8080"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validated({"contact": "@example_user", "consent": "yes", "site_url": value})
        with self.assertRaises(ValueError):
            validated({"contact": "@example_user", "consent": "yes"})

    def test_normalize_site_origin(self):
        data = {"contact": "@example_user", "consent": "yes", "site_url": "https://Example.ru/catalog?ref=123"}
        self.assertEqual(validated(data)["site_url"], "https://example.ru")
        data["site_url"] = "пример.рф"
        self.assertEqual(validated(data)["site_url"], "https://xn--e1afmkfd.xn--p1ai")

    def test_email_address_stored_separately(self):
        for email, expected in (
            ("info@example.ru", "info@example.ru"),
            (" Sales+pilot@Example.RU ", "Sales+pilot@example.ru"),
            ("first.last@sub.example.com", "first.last@sub.example.com"),
        ):
            with self.subTest(email=email):
                result = validated({"contact": "@example_user", "consent": "yes", "site_url": email})
                self.assertEqual(result["email"], expected)
                self.assertEqual(result["site_url"], "")

    def test_invalid_email_address(self):
        for value in ("@example.ru", "a..b@example.ru", "a@example", "a@-example.ru", "a@example..ru", "a@exa mple.ru", "a" * 65 + "@example.ru"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validated({"contact": "@example_user", "consent": "yes", "site_url": value})

    def test_url_with_at_in_path_remains_url(self):
        result = validated({"contact": "@example_user", "consent": "yes", "site_url": "https://example.ru/@news"})
        self.assertEqual(result["site_url"], "https://example.ru")
        self.assertEqual(result["email"], "")

    def test_optional_fields_preserved(self):
        result = validated({"contact": "@example_user", "consent": "yes", "site_url": "example.ru", "company": "Example", "scenario": "Контроль звонков", "systems": "1С"})
        self.assertEqual(result["company"], "Example")
        self.assertEqual(result["scenario"], "Контроль звонков")
        self.assertEqual(result["systems"], "1С")


if __name__ == "__main__":
    unittest.main()

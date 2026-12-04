import unittest
from app import validated


class LeadValidationTests(unittest.TestCase):
    def test_only_contact_and_consent(self):
        for contact in ("name@example.ru", "@example_user", "+7 (900) 123-45-67", "89001234567"):
            with self.subTest(contact=contact):
                result = validated({"contact": contact, "consent": "yes"})
                self.assertEqual(result["contact"], contact)
                self.assertEqual(result["company"], "")
                self.assertEqual(result["scenario"], "")
                self.assertEqual(result["systems"], "")
                self.assertEqual(result["note"], "")

    def test_invalid_contact(self):
        for contact in ("", "abc", "123", "@bad", "name@example", "1234567890123456"):
            with self.subTest(contact=contact), self.assertRaises(ValueError):
                validated({"contact": contact, "consent": "yes"})

    def test_consent_required(self):
        with self.assertRaises(ValueError):
            validated({"contact": "name@example.ru"})

    def test_optional_fields_preserved(self):
        result = validated({"contact": "@example_user", "consent": "yes", "company": "Example", "scenario": "Контроль звонков", "systems": "1С"})
        self.assertEqual(result["company"], "Example")
        self.assertEqual(result["scenario"], "Контроль звонков")
        self.assertEqual(result["systems"], "1С")


if __name__ == "__main__":
    unittest.main()

import unittest
from utils.passwords import hash_password, verify_password


class PasswordTests(unittest.TestCase):
    def test_hash_and_verify(self):
        encoded = hash_password("a-strong-test-password")
        self.assertTrue(verify_password("a-strong-test-password", encoded))
        self.assertFalse(verify_password("wrong-password", encoded))

    def test_rejects_short_password(self):
        with self.assertRaises(ValueError):
            hash_password("short")


if __name__ == "__main__":
    unittest.main()

import unittest
from canary import status

class TestCanary(unittest.TestCase):
    def test_status(self):
        self.assertEqual(status(), "GREEN")

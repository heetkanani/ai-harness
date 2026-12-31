import unittest

from cart import cheapest, total


class CartTest(unittest.TestCase):
    def test_total(self):
        self.assertEqual(total([20, 30]), 50)

    def test_discount_is_a_percentage(self):
        self.assertEqual(total([100, 100], discount=10), 180)

    def test_cheapest(self):
        self.assertEqual(cheapest([30, 20]), 20)


if __name__ == "__main__":
    unittest.main()

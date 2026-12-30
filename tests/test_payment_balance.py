"""Regression tests for rent installments and outstanding balances."""
import unittest

from db.payment_balance import calculate_balance


class TestRentBalance(unittest.TestCase):
    def test_no_payments(self):
        balance = calculate_balance(1_000_000, [])
        self.assertEqual(balance.received, 0)
        self.assertEqual(balance.outstanding, 1_000_000)

    def test_partial_payment(self):
        balance = calculate_balance(1_000_000, [{"status": "paid", "amount": 200_000}])
        self.assertEqual(balance.received, 200_000)
        self.assertEqual(balance.outstanding, 800_000)

    def test_multiple_installments(self):
        balance = calculate_balance(1_000_000, [
            {"status": "paid", "amount": 200_000},
            {"status": "paid", "amount": 800_000},
        ])
        self.assertEqual(balance.received, 1_000_000)
        self.assertEqual(balance.outstanding, 0)

    def test_ignore_pending_records(self):
        balance = calculate_balance(1_000_000, [
            {"status": "paid", "amount": 200_000},
            {"status": "pending", "amount": 800_000},
        ])
        self.assertEqual(balance.outstanding, 800_000)

    def test_overpayment_does_not_offset_another_lease(self):
        first = calculate_balance(1_000_000, [{"status": "paid", "amount": 1_200_000}])
        second = calculate_balance(1_000_000, [{"status": "paid", "amount": 800_000}])
        self.assertEqual(first.received + second.received, 2_000_000)
        self.assertEqual(first.outstanding + second.outstanding, 200_000)

"""
Unit tests for email builder and notifier.
"""

import unittest
from notifier.email_builder import build_email_content
from tests.test_filters import create_sample_itinerary


class TestNotifier(unittest.TestCase):
    def test_build_email_with_top_deals(self):
        itin_top = create_sample_itinerary(total_price=720.0)
        itin_regular = create_sample_itinerary(total_price=780.0)

        subject, html, text = build_email_content([itin_top, itin_regular])

        self.assertIn("TOP-DEAL", subject)
        self.assertIn("720", subject)

        # Check badges and prices in HTML
        self.assertIn("TOP-DEAL &le; 750", html)
        self.assertIn("DEAL &le; 800", html)
        self.assertIn("720.00", html)
        self.assertIn("780.00", html)

        # Check booking links
        self.assertIn("Google Flights", html)

        # Check text body
        self.assertIn("[TOP-DEAL <= 750€]", text)
        self.assertIn("720.00 €", text)

    def test_build_email_empty_status(self):
        subject, html, text = build_email_content([], is_status_update=True)

        self.assertIn("Noch keine Flüge unter", subject)
        self.assertIn("330–360 Tage", html)
        self.assertIn("330 bis 360 Tage", text)


if __name__ == "__main__":
    unittest.main()

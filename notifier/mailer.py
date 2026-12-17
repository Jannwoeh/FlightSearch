"""
Mailer module. Sends HTML/Plaintext emails via SMTP or logs if SMTP is disabled.
"""

from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import logging
import smtplib
from typing import List, Optional

from config import config, SearchConfig
from database.models import Itinerary
from notifier.email_builder import build_email_content

logger = logging.getLogger(__name__)


class FlightMailer:
    def __init__(self, cfg: SearchConfig = config):
        self.cfg = cfg

    def send_deals_notification(
        self,
        deals: List[Itinerary],
        is_dry_run: bool = False,
    ) -> bool:
        """
        Sends email notification for matching flight deals.
        If SMTP is disabled or in dry-run mode, logs the email output without sending.
        """
        if not deals and not self.cfg.send_status_email_if_empty:
            logger.info("No deals to notify and send_status_email_if_empty is False. Skipping email.")
            return False

        subject, html_body, text_body = build_email_content(deals, is_status_update=(len(deals) == 0))

        if not self.cfg.smtp_enabled or is_dry_run:
            logger.info(f"[SIMULATED EMAIL] To: {self.cfg.smtp_to}")
            logger.info(f"[SIMULATED EMAIL] Subject: {subject}")
            logger.info(f"[SIMULATED EMAIL Body Preview]:\n{text_body[:800]}...\n")
            return True

        # Live SMTP sending
        if not self.cfg.smtp_user or not self.cfg.smtp_password:
            logger.error("SMTP is enabled, but SMTP_USER or SMTP_PASSWORD is not configured.")
            return False

        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = self.cfg.smtp_from
        msg["To"] = self.cfg.smtp_to

        # Attach text and html parts
        part1 = MIMEText(text_body, "plain", "utf-8")
        part2 = MIMEText(html_body, "html", "utf-8")
        msg.attach(part1)
        msg.attach(part2)

        try:
            logger.info(f"Connecting to SMTP server {self.cfg.smtp_host}:{self.cfg.smtp_port}...")
            with smtplib.SMTP(self.cfg.smtp_host, self.cfg.smtp_port, timeout=30) as server:
                server.ehlo()
                server.starttls()
                server.ehlo()
                server.login(self.cfg.smtp_user, self.cfg.smtp_password)
                server.sendmail(self.cfg.smtp_from, [self.cfg.smtp_to], msg.as_string())
            logger.info(f"Successfully sent flight notification email to {self.cfg.smtp_to}!")
            return True
        except Exception as e:
            logger.error(f"Failed to send email via SMTP: {e}")
            return False

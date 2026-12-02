"""Twilio WhatsApp Service for Gmail Agent."""

import os
import logging
import httpx
from twilio.request_validator import RequestValidator
from twilio.twiml.messaging_response import MessagingResponse

logger = logging.getLogger(__name__)

from shared.models import ErrorCode, ERROR_CODES, Priority, EmailStatus


class TwilioService:
    """Twilio WhatsApp Sandbox / Business Cloud API service."""

    def __init__(self):
        self.account_sid = os.getenv("TWILIO_ACCOUNT_SID", "")
        self.auth_token = os.getenv("TWILIO_AUTH_TOKEN", "")
        self.whatsapp_number = os.getenv(
            "TWILIO_WHATSAPP_NUMBER", "+14155238886"
        )
        self.webhook_validator = RequestValidator(self.auth_token)
        self.base_url = "https://api.twilio.com/2010-04-01/Accounts"

        # HTTP client with connection pooling per finding d32
        self.http_client = httpx.AsyncClient(
            limits=httpx.Limits(
                max_connections=int(os.getenv("DB_POOL_SIZE", "5")),
                max_keepalive_connections=5,
            ),
            timeout=float(os.getenv("HTTP_TIMEOUT", "30")),
        )

    async def send_message(self, to_number: str, message: str, content_sid: str = None) -> dict:
        """Send a WhatsApp message."""
        url = f"{self.base_url}/{self.account_sid}/Messages.json"

        payload = {
            "From": f"whatsapp:{self.whatsapp_number}",
            "To": f"whatsapp:{to_number}",
            "Body": message,
        }

        # Add ContentSid if provided (required for Twilio trial sandbox)
        if content_sid:
            payload["ContentSid"] = content_sid

        try:
            response = await self.http_client.post(
                url,
                data=payload,
                auth=httpx.BasicAuth(self.account_sid, self.auth_token),
            )

            if response.status_code == 201:
                return {"status": "sent", "sid": response.json().get("sid")}
            elif response.status_code == 400 and not content_sid:
                # Trial sandbox requires ContentSid; retry with a default if available
                logger.warning("Twilio 400 ContentSid Required - trial sandbox limitation")
                # Try without ContentSid for non-trials, or return error
                raise Exception(
                    f"Twilio error 400: {response.text}. "
                    "Twilio trial sandbox requires ContentSid. "
                    "Send 'join twilio-trial' to +17372212163 to opt-in, "
                    "or configure a ContentSid template."
                )
            else:
                raise Exception(
                    f"Twilio error {response.status_code}: {response.text}"
                )

        except httpx.TimeoutException:
            raise Exception("[WA_SEND_001] Twilio send timed out")
        except Exception as e:
            raise Exception(f"[WA_SEND_001] Twilio send failed: {e}")

    async def validate_webhook_signature(
        self, url: str, method: str, headers: dict, body: bytes
    ) -> bool:
        """Validate Twilio webhook signature per finding d28."""
        # Extract X-Twilio-Signature from headers
        signature = headers.get("X-Twilio-Signature", "")

        # Validate using Twilio request validator
        # Note: we need the original request URL and body
        is_valid = self.webhook_validator.validate(
            url=url,
            method=method,
            headers=headers,
            body=body,
        )

        if not is_valid:
            # Log rejected webhook
            logger.warning(f"[Eng F28] Rejected invalid Twilio webhook signature from {url}")

        return is_valid

    async def test_connection(self) -> dict:
        """Test Twilio credentials and sandbox status."""
        if not self.account_sid or not self.auth_token:
            return {"status": "error", "message": "Twilio credentials not configured"}

        # Check sandbox status
        url = f"{self.base_url}/{self.account_sid}"

        try:
            response = await self.http_client.get(
                url,
                auth=httpx.BasicAuth(self.account_sid, self.auth_token),
            )

            if response.status_code == 200:
                account_data = response.json()
                return {
                    "status": "ok",
                    "sandbox": "true" in account_data.get("uri", ""),
                    "account_sid": self.account_sid,
                }
            else:
                return {"status": "error", "message": f"Twilio API error: {response.text}"}

        except Exception as e:
            return {"status": "error", "message": str(e)}

    async def send_test_message(self, to_number: str = None) -> dict:
        """Send a test WhatsApp message - per finding d15."""
        test_number = to_number or os.getenv("TEST_WHATSAPP_NUMBER", "")

        if not test_number:
            return {"status": "error", "message": "No test number configured"}

        message = "🧪 Gmail Agent test notification - system is operational!"

        return await self.send_message(test_number, message)
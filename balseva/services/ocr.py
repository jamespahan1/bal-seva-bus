"""Fuel bill / odometer extraction behind a provider interface.

Default provider: Claude vision via the Anthropic SDK with structured JSON output.
The API key is read from the ANTHROPIC_API_KEY environment variable only (never stored in the DB).
With no key, or on any API error, extraction returns an empty result with a message and the
form falls back to manual entry. Tests replace the provider; they never call the real API."""
from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass, field

from flask import current_app

BILL_FIELDS = ["pump_name", "bill_no", "date", "fuel_type", "litres", "rate", "amount"]
ODOMETER_FIELDS = ["odometer_km"]

BILL_PROMPT = (
    "This is a photo of a fuel pump bill from India. Extract: pump_name, bill_no (invoice/receipt number), "
    "date (as YYYY-MM-DD), fuel_type (Diesel, Petrol, CNG), litres (quantity/volume), rate (price per litre) and "
    "amount (total amount paid, in rupees). Write numbers without currency symbols or thousands separators. "
    "If a field is not readable, return an empty string and confidence 0. Confidence is 0 to 1."
)
ODOMETER_PROMPT = (
    "This is a photo of a vehicle odometer. Extract odometer_km: the total distance reading in km as digits only "
    "(ignore the trip meter). If unreadable, return an empty string and confidence 0. Confidence is 0 to 1."
)


@dataclass
class Extraction:
    fields: dict = field(default_factory=dict)  # name -> {"value": str, "confidence": float}
    provider: str = "none"
    error: str | None = None

    def value(self, name):
        return (self.fields.get(name) or {}).get("value") or ""

    def confidence(self, name):
        return float((self.fields.get(name) or {}).get("confidence") or 0)


def _schema(names):
    return {
        "type": "object",
        "properties": {n: {"type": "object", "properties": {"value": {"type": "string"},
                                                            "confidence": {"type": "number"}},
                           "required": ["value", "confidence"], "additionalProperties": False} for n in names},
        "required": list(names),
        "additionalProperties": False,
    }


class OcrProvider:
    name = "none"

    def extract(self, data: bytes, media_type: str, kind: str) -> Extraction:
        raise NotImplementedError


class NoProvider(OcrProvider):
    def __init__(self, reason):
        self.reason = reason

    def extract(self, data, media_type, kind):
        return Extraction(provider="none", error=self.reason)


class ClaudeVisionProvider(OcrProvider):
    name = "claude"

    def __init__(self, api_key: str, model: str):
        import anthropic
        self.anthropic = anthropic
        self.client = anthropic.Anthropic(api_key=api_key, timeout=45.0, max_retries=1)
        self.model = model

    def extract(self, data, media_type, kind):
        names = BILL_FIELDS if kind == "bill" else ODOMETER_FIELDS
        b64 = base64.standard_b64encode(data).decode("ascii")
        if media_type == "application/pdf":
            block = {"type": "document", "source": {"type": "base64", "media_type": media_type, "data": b64}}
        else:
            block = {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": b64}}
        try:
            response = self.client.messages.create(
                model=self.model,
                max_tokens=2048,
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": _schema(names)}},
                messages=[{"role": "user", "content": [block, {"type": "text",
                                                               "text": BILL_PROMPT if kind == "bill" else ODOMETER_PROMPT}]}],
            )
        except self.anthropic.APIConnectionError:
            return Extraction(provider=self.name, error="Could not reach the OCR service; enter the values manually.")
        except self.anthropic.RateLimitError:
            return Extraction(provider=self.name, error="OCR service is busy; enter the values manually.")
        except self.anthropic.APIStatusError as exc:
            return Extraction(provider=self.name, error=f"OCR failed ({exc.status_code}); enter the values manually.")
        if response.stop_reason == "refusal":
            return Extraction(provider=self.name, error="OCR declined this image; enter the values manually.")
        text = next((b.text for b in response.content if b.type == "text"), "")
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return Extraction(provider=self.name, error="OCR returned an unreadable result; enter the values manually.")
        return Extraction(fields={n: parsed.get(n, {"value": "", "confidence": 0}) for n in names}, provider=self.name)


_override = None


def set_provider(provider: OcrProvider | None):
    """For tests: force a provider (None = back to configuration)."""
    global _override
    _override = provider


def get_provider() -> OcrProvider:
    if _override is not None:
        return _override
    if current_app.config.get("OCR_PROVIDER", "claude") == "none":
        return NoProvider("OCR is switched off; enter the values manually.")
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        return NoProvider("OCR is not set up (no ANTHROPIC_API_KEY); enter the values manually.")
    return ClaudeVisionProvider(key, current_app.config.get("OCR_MODEL", "claude-haiku-5-5"))

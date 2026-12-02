import re

from django.core.exceptions import ValidationError

IEC_RE = re.compile(r"^[A-Z0-9]{10}$")
GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")


def validate_iec(value):
    """Format check only (10 alphanumeric characters). Authenticity against the
    DGFT register is NOT verified - that is a future integration."""
    if value and not IEC_RE.match(value.strip().upper()):
        raise ValidationError("IEC must be 10 letters/digits (format check only; not verified with DGFT).")


def validate_gstin(value):
    if value and not GSTIN_RE.match(value.strip().upper()):
        raise ValidationError("Enter a valid 15-character GSTIN.")

"""Generate a VAPID key pair for Web Push (Render environment variables).

Usage:
    python backend/scripts/generate_vapid_keys.py

Copy the printed values into Render:
    VAPID_PUBLIC_KEY=...
    VAPID_PRIVATE_KEY=...
    VAPID_SUBJECT=mailto:your-email@example.com

The private key is a base64url-encoded raw P-256 scalar. It is accepted by
``pywebpush``/``py_vapid`` directly and is never written to the repository.
"""

from __future__ import annotations

import base64

from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid


def b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def main() -> None:
    vapid = Vapid()
    vapid.generate_keys()

    private_numbers = vapid.private_key.private_numbers()
    private_raw = private_numbers.private_value.to_bytes(32, "big")

    public_raw = vapid.public_key.public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )

    print("VAPID_PUBLIC_KEY=" + b64url(public_raw))
    print("VAPID_PRIVATE_KEY=" + b64url(private_raw))
    print("VAPID_SUBJECT=mailto:admin@uytextile.uz")


if __name__ == "__main__":
    main()

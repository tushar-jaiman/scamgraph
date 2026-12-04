"""Observation loader, indicator normalization, and synthetic-data guardrail checks."""
from __future__ import annotations

import ipaddress
import json
import re
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_WORLD_PATH = ROOT / "world" / "observations.jsonl"

PRIMARY_TYPES = {"domain", "upi", "phone", "channel"}
ATTRIBUTE_TYPES = {"ip", "tls_cert", "tracking_id", "kit_hash", "registrar", "nameserver", "page_snippet"}
ALL_TYPES = PRIMARY_TYPES | ATTRIBUTE_TYPES

TEST_NETS = (
    ipaddress.ip_network("192.0.2.0/24"),
    ipaddress.ip_network("198.51.100.0/24"),
    ipaddress.ip_network("203.0.113.0/24"),
)
ALLOWED_UPI_SUFFIXES = {"fakepay", "testupi", "mockbank", "demopay"}
SYNTHETIC_PHONE_RE = re.compile(r"^\+91-00000-(\d{5})$")
BANNED_WORDS = ("fraud", "criminal", "guilty")

REQUIRED_OBS_FIELDS = {
    "id",
    "subject_type",
    "subject",
    "relation",
    "object_type",
    "object",
    "first_seen",
    "last_seen",
    "source",
}


def normalize_indicator(raw: str, hint_type: str | None = None) -> str:
    """Normalize case, whitespace, URL forms, and synthetic phone formatting."""
    text = (raw or "").strip()
    if not text:
        return ""

    # URL normalization -> extract host for domains
    if "://" in text or (hint_type == "domain" and "/" in text):
        parsed = urlparse(text if "://" in text else f"http://{text}")
        if parsed.hostname:
            return parsed.hostname.lower().rstrip(".")

    # Phone normalization -> +91-00000-NNNNN
    digits_only = re.sub(r"[\s\-()]+", "", text)
    if digits_only.startswith("+"):
        digits_only = digits_only[1:]
    if digits_only.startswith("9100000") and len(digits_only) == 12 and digits_only.isdigit():
        return f"+91-00000-{digits_only[-5:]}"
    if digits_only.startswith("00000") and len(digits_only) == 10 and digits_only.isdigit():
        return f"+91-00000-{digits_only[-5:]}"
    if hint_type == "phone":
        m = re.match(r"^(?:\+?91)?0{5}(\d{5})$", digits_only)
        if m:
            return f"+91-00000-{m.group(1)}"

    # UPI normalization -> lowercase, strip spaces around @
    if "@" in text:
        local, domain = text.split("@", 1)
        return f"{local.strip().lower()}@{domain.strip().lower()}"

    # Domain / nameserver / channel / IP normalization
    if hint_type in {"domain", "nameserver", "channel"} or text.lower().endswith(".example"):
        return text.lower().rstrip(".")

    if hint_type == "tracking_id" or text.upper().startswith("TRK-"):
        return text.upper()

    return text


def validate_endpoint(ind_type: str, value: str) -> None:
    """Enforce synthetic data guardrails (Guardrail 3) on an observation endpoint."""
    if ind_type not in ALL_TYPES:
        raise ValueError(f"Unsupported indicator type: {ind_type!r}")
    if not value or not isinstance(value, str):
        raise ValueError(f"Empty or invalid value for {ind_type}")

    if ind_type in {"domain", "nameserver"}:
        if not value.lower().endswith(".example"):
            raise ValueError(f"Guardrail violation: {ind_type} must end with .example, got {value!r}")
    elif ind_type == "ip":
        try:
            ip_obj = ipaddress.ip_address(value)
        except ValueError as exc:
            raise ValueError(f"Invalid IP {value!r}") from exc
        if not any(ip_obj in net for net in TEST_NETS):
            raise ValueError(
                f"Guardrail violation: IP {value!r} outside RFC 5737 TEST-NET ranges"
            )
    elif ind_type == "phone":
        if not SYNTHETIC_PHONE_RE.match(value):
            raise ValueError(
                f"Guardrail violation: phone {value!r} must match +91-00000-NNNNN"
            )
    elif ind_type == "upi":
        if "@" not in value:
            raise ValueError(f"Invalid UPI ID {value!r}")
        suffix = value.split("@", 1)[1].lower()
        if suffix not in ALLOWED_UPI_SUFFIXES:
            raise ValueError(
                f"Guardrail violation: UPI handle @{suffix} is not an allowed synthetic handle"
            )


def validate_observation(row: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize a single observation dict."""
    if not isinstance(row, dict):
        raise ValueError("Observation must be a JSON object")
    missing = REQUIRED_OBS_FIELDS - set(row.keys())
    if missing:
        raise ValueError(f"Observation missing required fields: {sorted(missing)}")

    s_type = str(row["subject_type"]).strip()
    o_type = str(row["object_type"]).strip()
    s_val = normalize_indicator(str(row["subject"]), s_type)
    o_val = (
        str(row["object"])
        if o_type == "page_snippet"
        else normalize_indicator(str(row["object"]), o_type)
    )

    validate_endpoint(s_type, s_val)
    validate_endpoint(o_type, o_val)

    d1 = date.fromisoformat(str(row["first_seen"]))
    d2 = date.fromisoformat(str(row["last_seen"]))
    if d1 > d2:
        raise ValueError(f"first_seen ({d1}) > last_seen ({d2}) in {row['id']}")

    return {
        "id": str(row["id"]).strip(),
        "subject_type": s_type,
        "subject": s_val,
        "relation": str(row["relation"]).strip(),
        "object_type": o_type,
        "object": o_val,
        "first_seen": d1.isoformat(),
        "last_seen": d2.isoformat(),
        "source": str(row["source"]).strip(),
    }


def parse_jsonl_text(text: str) -> list[dict[str, Any]]:
    """Parse and guardrail-validate JSONL observation lines."""
    rows: list[dict[str, Any]] = []
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            rows.append(validate_observation(obj))
        except Exception as exc:
            raise ValueError(f"Line {line_no}: {exc}") from exc
    return rows


def load_observations(path: Path | None = None) -> list[dict[str, Any]]:
    """Load and validate observations from JSONL."""
    target = path or DEFAULT_WORLD_PATH
    return parse_jsonl_text(target.read_text(encoding="utf-8"))

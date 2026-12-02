#!/usr/bin/env python3
"""Create or complete .env from .env.example (standard library only, safe to re-run).

* No .env yet            -> copy .env.example and generate SECRET_KEY and POSTGRES_PASSWORD.
* .env exists            -> keep every real value; append keys that are missing; replace a value
                            ONLY if it is still an obvious placeholder (replace-me..., placeholder...,
                            your_..., changeme, or empty SECRET_KEY / too-short SECRET_KEY).
* Secrets are never printed. Only key names are reported.

POSTGRES_PASSWORD is generated only for a brand-new .env or when it is a placeholder. If a database volume
already exists with an older password, remove it (docker compose down -v) or keep the old password.
"""
import re
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV, EXAMPLE = ROOT / ".env", ROOT / ".env.example"
PLACEHOLDER = re.compile(r"^(replace-me|placeholder|your_|changeme)", re.I)
LINE = re.compile(r"^([A-Z][A-Z0-9_]*)=(.*)$")


def parse(text):
    out = {}
    for line in text.splitlines():
        m = LINE.match(line)
        if m:
            out[m.group(1)] = m.group(2).strip().strip("'\"")
    return out


def generate(key):
    if key == "SECRET_KEY":
        return secrets.token_urlsafe(50)
    if key == "POSTGRES_PASSWORD":
        return secrets.token_urlsafe(24)
    return None


def needs_value(key, value):
    if key == "SECRET_KEY":
        return len(value) < 32 or bool(PLACEHOLDER.match(value))
    return bool(PLACEHOLDER.match(value)) or (key == "POSTGRES_PASSWORD" and not value)


def main():
    if not EXAMPLE.exists():
        sys.exit(".env.example not found")
    example_text = EXAMPLE.read_text(encoding="utf-8")
    example = parse(example_text)
    created = not ENV.exists()
    lines = (example_text if created else ENV.read_text(encoding="utf-8")).splitlines()
    current = parse("\n".join(lines))
    changed_generated, added = [], []

    # replace placeholders in place
    for i, line in enumerate(lines):
        m = LINE.match(line)
        if m and needs_value(m.group(1), m.group(2).strip().strip("'\"")):
            new = generate(m.group(1))
            if new:
                lines[i] = f"{m.group(1)}={new}"
                changed_generated.append(m.group(1))
                current[m.group(1)] = new

    # append missing keys (with their documented defaults)
    missing = [k for k in example if k not in current]
    if missing:
        lines += ["", "# --- added by scripts/init_env.py (defaults from .env.example) ---"]
        for k in missing:
            val = generate(k) if needs_value(k, example[k]) else example[k]
            if val is None:
                val = example[k]
            lines.append(f"{k}={val}")
            added.append(k)

    ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        ENV.chmod(0o600)
    except OSError:
        pass
    print(f".env {'created' if created else 'checked'}.")
    if changed_generated:
        print("  generated secure values for:", ", ".join(changed_generated))
    if added:
        print("  added missing keys:", ", ".join(added))
    if not (changed_generated or added):
        print("  nothing to change.")
    still = [k for k, v in parse("\n".join(lines)).items() if k in ("SECRET_KEY", "POSTGRES_PASSWORD") and needs_value(k, v)]
    if still:
        sys.exit(f"ERROR: still placeholders: {still}")


if __name__ == "__main__":
    main()

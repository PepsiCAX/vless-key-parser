#!/usr/bin/env python3

"""Parse VLESS keys from plain-text and JSON sources.

Usage:
  python vless_parser.py --input keys.json --output-dir output
  python vless_parser.py --input keys.txt --output-dir output
  python vless_parser.py --url https://example.com/keys.json --output-dir output
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse
from urllib.request import Request, urlopen

VLESS_RE = re.compile(r"(?<![\w])vless://[^\s<>\"']+", re.IGNORECASE)


def extract_vless(text: str) -> list[str]:
    """Extract and de-duplicate VLESS URI strings in source order."""
    found: list[str] = []
    seen: set[str] = set()
    for match in VLESS_RE.finditer(text):
        key = match.group(0).rstrip("),;\\]")
        if key not in seen:
            seen.add(key)
            found.append(key)
    return found


def parse_json_keys(payload: dict) -> tuple[list[str], dict[str, list[dict]], dict[str, float]]:
    """Extract generic keys and country/top10 records from checker-style JSON."""
    all_keys: list[str] = []
    countries: dict[str, list[dict]] = {}
    latencies: dict[str, float] = {}

    def walk(node, country: str | None = None):
        if isinstance(node, dict):
            # Checker format: country -> top10[{key, latency_ms}]
            if "top10" in node:
                name = country or "Unknown"
                entries = []
                for item in node["top10"] or []:
                    if not isinstance(item, dict):
                        continue
                    key = item.get("key")
                    if isinstance(key, str) and VLESS_RE.fullmatch(key):
                        entries.append(item)
                        all_keys.append(key)
                        latency = item.get("latency_ms")
                        if isinstance(latency, (int, float)):
                            latencies[key] = float(latency)
                countries.setdefault(name, []).extend(entries)

            # Checker format: country -> best string
            best = node.get("best")
            if isinstance(best, str):
                best_keys = extract_vless(best)
                all_keys.extend(best_keys)
                for key in best_keys:
                    countries.setdefault(country or "Unknown", []).append({"key": key, "latency_ms": latencies.get(key)})

            for name, value in node.items():
                if name in {"updated_at", "best", "top10", "key", "host", "port", "latency_ms", "first_seen", "total", "total_working", "flag"}:
                    continue
                if isinstance(value, (dict, list)):
                    walk(value, name if isinstance(value, dict) and ("best" in value or "top10" in value) else country)

        elif isinstance(node, list):
            for item in node:
                if isinstance(item, dict):
                    walk(item, country)
                elif isinstance(item, str):
                    all_keys.extend(extract_vless(item))

    walk(payload)

    # Stable de-duplication.
    all_keys = list(dict.fromkeys(all_keys))
    for name, entries in countries.items():
        unique = {}
        for entry in entries:
            key = entry.get("key")
            if isinstance(key, str):
                unique.setdefault(key, entry)
        countries[name] = sorted(unique.values(), key=lambda x: (x.get("latency_ms") is None, x.get("latency_ms", float("inf")), x["key"]))

    return all_keys, countries, latencies


def read_source(path: str | None, url: str | None, timeout: int) -> str:
    if url:
        req = Request(url, headers={"User-Agent": "vless-key-parser/1.0"})
        with urlopen(req, timeout=timeout) as response:
            return response.read().decode("utf-8-sig")
    if not path:
        raise ValueError("Supply --input or --url")
    return Path(path).read_text(encoding="utf-8-sig")


def safe_country_name(name: str) -> str:
    cleaned = re.sub(r"[^\w.-]+", "_", unquote(name).strip(), flags=re.UNICODE)
    return cleaned.strip("_.-") or "Unknown"


def write_outputs(text: str, output_dir: Path, source_name: str) -> tuple[list[str], dict[str, list[dict]]]:
    output_dir.mkdir(parents=True, exist_ok=True)

    countries: dict[str, list[dict]] = {}
    keys: list[str] = []

    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        payload = None

    if isinstance(payload, dict):
        keys, countries, latencies = parse_json_keys(payload)
    elif isinstance(payload, list):
        keys = extract_vless(json.dumps(payload, ensure_ascii=False))
    else:
        keys = extract_vless(text)

    # Generic raw output.
    (output_dir / "all.txt").write_text("\n".join(keys) + ("\n" if keys else ""), encoding="utf-8")

    # Country-specific files.
    country_dir = output_dir / "countries"
    country_dir.mkdir(exist_ok=True)
    for country, entries in countries.items():
        country_keys = [entry["key"] for entry in entries if isinstance(entry, dict) and isinstance(entry.get("key"), str)]
        country_keys = list(dict.fromkeys(country_keys))
        if country_keys:
            (country_dir / f"{safe_country_name(country)}.txt").write_text("\n".join(country_keys) + "\n", encoding="utf-8")

    if countries:
        manifest = {
            "source": source_name,
            "key_count": len(keys),
            "countries": {
                country: {"key_count": len(list(dict.fromkeys(e["key"] for e in entries))) }
                for country, entries in countries.items()
            },
        }
        (output_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"Extracted {len(keys)} unique VLESS keys")
    if countries:
        print(f"Wrote {len(countries)} country files")
    return keys, countries


def main() -> int:
    parser = argparse.ArgumentParser(description="Parse VLESS keys from text or JSON")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--input", "-i", help="Local .txt or .json file")
    group.add_argument("--url", "-u", help="HTTP(S) URL")
    parser.add_argument("--output-dir", "-o", default="output", help="Output directory")
    parser.add_argument("--timeout", type=int, default=30, help="HTTP timeout in seconds")
    args = parser.parse_args()

    try:
        text = read_source(args.input, args.url, args.timeout)
        source_name = args.url or args.input or "unknown"
        write_outputs(text, Path(args.output_dir), source_name)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

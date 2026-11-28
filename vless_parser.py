#!/usr/bin/env python3
"""Extract VLESS URIs from text/JSON and build a compact Happ subscription."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit, urlunsplit
from urllib.request import Request, urlopen

VLESS_RE = re.compile(r"(?<![\w])vless://[^\s<>\"']+", re.IGNORECASE)
FLAG_RE = re.compile(r"[\U0001F1E6-\U0001F1FF]{2}")
GENERIC_GROUPS = {"baltics", "other_countries", "other", "unknown"}


def extract_vless(text: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for match in VLESS_RE.finditer(text):
        key = match.group(0).rstrip("),;\\]")
        if key not in seen:
            seen.add(key)
            found.append(key)
    return found


def fragment_text(key: str) -> str:
    try:
        return unquote(urlsplit(key).fragment)
    except ValueError:
        return ""


def get_flag(key: str, explicit_flag: str | None = None) -> str | None:
    if isinstance(explicit_flag, str) and FLAG_RE.search(explicit_flag):
        return FLAG_RE.search(explicit_flag).group(0)
    match = FLAG_RE.search(fragment_text(key))
    return match.group(0) if match else None


def country_label(key: str, group: str, flag: str | None) -> str:
    # Prefer the source's country group unless it is only a broad bucket.
    if group and group.casefold() not in GENERIC_GROUPS and not group.casefold().startswith("w_"):
        return group
    title = fragment_text(key)
    if flag and flag in title:
        title = title.split(flag, 1)[1]
    title = re.split(r"[|,;]", title, maxsplit=1)[0].strip(" _-–—")
    return title or ("Other" if flag else (group or "Unknown"))


def parse_json_keys(payload: object) -> tuple[list[str], dict[str, list[dict]]]:
    """Collect key records, including country flag and measured latency."""
    records: list[dict] = []

    def walk(node: object, group: str = "", inherited_flag: str | None = None) -> None:
        if isinstance(node, dict):
            flag = node.get("flag") if isinstance(node.get("flag"), str) else inherited_flag
            is_group = "best" in node or "top10" in node
            current_group = group
            if is_group and not group:
                current_group = "Unknown"

            top10 = node.get("top10")
            if isinstance(top10, list):
                for item in top10:
                    if not isinstance(item, dict):
                        continue
                    key = item.get("key")
                    if isinstance(key, str) and VLESS_RE.fullmatch(key):
                        records.append({
                            "key": key,
                            "latency_ms": item.get("latency_ms"),
                            "group": current_group,
                            "flag": get_flag(key, flag),
                        })

            best = node.get("best")
            if isinstance(best, str):
                for key in extract_vless(best):
                    records.append({"key": key, "latency_ms": None, "group": current_group, "flag": get_flag(key, flag)})

            ignored = {"updated_at", "best", "top10", "key", "host", "port", "latency_ms", "first_seen", "total", "total_working", "flag"}
            for name, value in node.items():
                if name in ignored or not isinstance(value, (dict, list)):
                    continue
                child_group = name if isinstance(value, dict) and ("best" in value or "top10" in value) else current_group
                # The country key immediately enclosing a checker group is the country label.
                if isinstance(value, dict) and ("best" in value or "top10" in value):
                    child_group = name
                walk(value, child_group, flag)
        elif isinstance(node, list):
            for item in node:
                walk(item, group, inherited_flag)
        elif isinstance(node, str):
            for key in extract_vless(node):
                records.append({"key": key, "latency_ms": None, "group": group, "flag": get_flag(key, inherited_flag)})

    walk(payload)

    # Keep one fastest usable key for each country flag. For sources without a flag,
    # keep one fastest key per country group instead of dropping those entries.
    selected: dict[tuple[str, str], dict] = {}
    for record in records:
        flag = record["flag"]
        group = record["group"] or "Unknown"
        label = country_label(record["key"], group, flag)
        bucket = ("flag", flag) if flag else ("country", label.casefold())
        record["country"] = label
        latency = record.get("latency_ms")
        record["_sort_latency"] = float(latency) if isinstance(latency, (int, float)) else float("inf")
        current = selected.get(bucket)
        if current is None or (record["_sort_latency"], record["key"]) < (current["_sort_latency"], current["key"]):
            selected[bucket] = record

    chosen = sorted(selected.values(), key=lambda item: (item["country"].casefold(), item["_sort_latency"], item["key"]))
    by_country: dict[str, list[dict]] = {}
    for item in chosen:
        by_country.setdefault(item["country"], []).append(item)
    return [item["key"] for item in chosen], by_country


def tag_key(key: str, country: str, flag: str | None, subscription_name: str) -> str:
    """Set a client-visible URI name, retaining the VLESS URI's connection data."""
    title_parts = [part for part in (flag, country, subscription_name.strip()) if part]
    title = " | ".join(title_parts)
    parsed = urlsplit(key)
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, parsed.query, quote(title, safe="")))


def read_source(path: str | None, url: str | None, timeout: int) -> str:
    if url:
        request = Request(url, headers={"User-Agent": "vless-key-parser/1.0"})
        with urlopen(request, timeout=timeout) as response:
            return response.read().decode("utf-8-sig")
    if not path:
        raise ValueError("Supply --input or --url")
    return Path(path).read_text(encoding="utf-8-sig")


def safe_country_name(name: str) -> str:
    cleaned = re.sub(r"[^\w.-]+", "_", name.strip(), flags=re.UNICODE)
    return cleaned.strip("_.-") or "Unknown"


def write_outputs(text: str, output_dir: Path, source_name: str, subscription_name: str) -> list[str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        payload = None

    countries: dict[str, list[dict]] = {}
    if isinstance(payload, (dict, list)):
        keys, countries = parse_json_keys(payload)
        # Associate the selected key metadata with the country for client tags.
        records_by_key: dict[str, dict] = {}
        for entries in countries.values():
            for entry in entries:
                records_by_key[entry["key"]] = entry
    else:
        keys = extract_vless(text)
        records_by_key = {key: {"key": key, "country": "Other", "flag": get_flag(key)} for key in keys}

    tagged_keys = [
        tag_key(key, records_by_key.get(key, {}).get("country", "Other"), records_by_key.get(key, {}).get("flag"), subscription_name)
        for key in keys
    ]
    (output_dir / "all.txt").write_text("\n".join(tagged_keys) + ("\n" if tagged_keys else ""), encoding="utf-8")

    country_dir = output_dir / "countries"
    country_dir.mkdir(exist_ok=True)
    for country, entries in countries.items():
        country_keys = [tag_key(entry["key"], entry["country"], entry["flag"], subscription_name) for entry in entries]
        if country_keys:
            (country_dir / f"{safe_country_name(country)}.txt").write_text("\n".join(country_keys) + "\n", encoding="utf-8")

    manifest = {
        "source": source_name,
        "subscription_name": subscription_name,
        "key_count": len(tagged_keys),
        "countries": {country: {"key_count": len(entries)} for country, entries in countries.items()},
    }
    (output_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Selected {len(tagged_keys)} keys (one per country flag/group)")
    return tagged_keys


def main() -> int:
    parser = argparse.ArgumentParser(description="Parse and tag VLESS subscriptions for Happ and compatible clients")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--input", "-i", help="Local .txt or .json file")
    group.add_argument("--url", "-u", help="HTTP(S) URL")
    parser.add_argument("--output-dir", "-o", default="output", help="Output directory")
    parser.add_argument("--subscription-name", "--tag", default="VLESS Checker", help="Name appended to each config tag")
    parser.add_argument("--timeout", type=int, default=30, help="HTTP timeout in seconds")
    args = parser.parse_args()

    try:
        text = read_source(args.input, args.url, args.timeout)
        write_outputs(text, Path(args.output_dir), args.url or args.input or "unknown", args.subscription_name)
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

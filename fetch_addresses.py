import json
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

API_BASE = "https://power-api.loe.lviv.ua/api"
HEADERS = {
    "Accept": "application/ld+json, application/json, text/plain, */*",
    "Origin": "https://poweron.loe.lviv.ua",
    "Referer": "https://poweron.loe.lviv.ua/",
    "User-Agent": "Mozilla/5.0",
}

VALID_GROUPS = {
    "1.1", "1.2", "2.1", "2.2", "3.1", "3.2",
    "4.1", "4.2", "5.1", "5.2", "6.1", "6.2",
}


def get_json(url: str, retries: int = 4):
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception:
            if attempt == retries - 1:
                raise
            time.sleep(1.5 * (attempt + 1))


def extract_members(payload) -> list[dict]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("hydra:member", "member", "items", "data"):
            val = payload.get(key)
            if isinstance(val, list):
                return val
    return []


def extract_id(item: dict) -> str | None:
    if item.get("id") is not None:
        return str(item["id"])
    iri = item.get("@id")
    if isinstance(iri, str) and "/" in iri:
        return iri.rstrip("/").split("/")[-1]
    return None


def normalize_group(raw) -> str | None:
    if raw is None:
        return None
    if isinstance(raw, dict):
        raw = raw.get("name") or raw.get("code") or raw.get("title") or raw.get("@id")
    m = re.search(r"\b([1-6]\.[12])\b", str(raw))
    return m.group(1) if m and m.group(1) in VALID_GROUPS else None


def fetch_streets(city_id: int) -> list[dict]:
    qs = urllib.parse.urlencode({"pagination": "false", "city.id": city_id})
    return extract_members(get_json(f"{API_BASE}/pw_streets?{qs}"))


def fetch_accounts(city_id: int, street_id: str) -> list[dict]:
    qs = urllib.parse.urlencode({
        "pagination": "false",
        "city.id": city_id,
        "street.id": street_id,
    })
    return extract_members(get_json(f"{API_BASE}/pw_accounts?{qs}"))


def collect_city_addresses(
    city_id: int,
    city_name: str,
    cache_dir: str = ".cache_loe",
    delay: float = 0.2,
) -> list[dict]:
    cache_path = Path(cache_dir) / f"city_{city_id}"
    cache_path.mkdir(parents=True, exist_ok=True)

    streets = fetch_streets(city_id)
    print(f"Вулиць знайдено: {len(streets)}")

    all_rows = []
    seen = set()

    for idx, st in enumerate(streets, start=1):
        st_id = extract_id(st)
        st_name = str(st.get("name") or st.get("title") or "").strip()
        if not st_id or not st_name:
            continue

        street_cache = cache_path / f"street_{st_id}.json"
        if street_cache.exists():
            accounts = json.loads(street_cache.read_text(encoding="utf-8"))
        else:
            try:
                accounts = fetch_accounts(city_id=city_id, street_id=st_id)
                street_cache.write_text(
                    json.dumps(accounts, ensure_ascii=False),
                    encoding="utf-8",
                )
            except Exception as exc:
                print(f"[{idx}/{len(streets)}] WARN {st_name} ({st_id}): {exc}")
                continue
            time.sleep(delay)

        for acc in accounts:
            house = str(acc.get("buildingName") or "").strip()
            grp = normalize_group(acc.get("chergGpv"))
            if not house or not grp:
                continue

            addr = f"{city_name}, {st_name} {house}".strip()
            key = (addr.lower(), grp)
            if key in seen:
                continue
            seen.add(key)

            all_rows.append({
                "city": city_name,
                "street": st_name,
                "house": house,
                "address": addr,
                "group": grp,
            })

        if idx % 25 == 0 or idx == len(streets):
            print(f"[{idx}/{len(streets)}] Накопичено адрес: {len(all_rows)}")

    return all_rows


if __name__ == "__main__":
    rows = collect_city_addresses(city_id=65, city_name="Дрогобич")
    Path("addresses.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Готово: {len(rows)} записів у addresses.json")

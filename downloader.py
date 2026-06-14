from pathlib import Path
from datetime import date, timedelta

import requests

BASE_URL = "https://files.deepmining.ch"
LOGIN_URL = f"{BASE_URL}/api/login"
# Temporary workaround: server blocks python-requests User-Agent
# TODO: contact FairOnChain for proper API access
HEADERS = {
    "User-Agent": "curl/7.81.0",
}

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
TMP_DIR = DATA_DIR / "tmp"

TABLES = [
    "abstract_token_transfer",
    "abstract_block",
    "abstract_transaction",
]


def get_token() -> str:
    response = requests.post(
        LOGIN_URL,
        json={"username": "", "password": "", "recaptcha": ""},
        headers={
            **HEADERS,
            "Content-Type": "application/json",
        },
    )
    # print(f"Status: {response.status_code}")
    # print(f"Response: {response.text}")
    response.raise_for_status()
    return response.text.strip()


def list_files(token: str, chain: str, target_date: date) -> list[dict]:
    url = f"{BASE_URL}/api/resources/{chain}/unified/{target_date.strftime('%Y/%m/%d')}/"
    response = requests.get(url, headers={**HEADERS, "X-Auth": token})
    response.raise_for_status()
    # print(response.json()["items"])
    
    return response.json()["items"]


def filter_files(items: list[dict], tables: list[str]) -> list[dict]:
    return [
        item for item in items
        if any(table in item["name"] for table in tables)
    ]


def download_file(token: str, chain: str, target_date: date, filename: str) -> Path:
    url = (
        f"{BASE_URL}/api/raw/{chain}/unified"
        f"/{target_date.strftime('%Y/%m/%d')}/{filename}"
        f"?auth={token}&inline=true"
    )
    # print(f"URL: {url}")
    dest_dir = TMP_DIR / chain / target_date.strftime("%Y/%m/%d")
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / filename

    response = requests.get(url, headers=HEADERS, stream=True)
    response.raise_for_status()

    with open(dest, "wb") as f:
        for chunk in response.iter_content(chunk_size=8192):
            f.write(chunk)

    print(f"Downloaded: {dest}")
    return dest


def download_day(token: str, chain: str, target_date: date, tables: list[str]) -> list[Path]:
    items = list_files(token, chain, target_date)
    matched = filter_files(items, tables)

    if not matched:
        print(f"No files found for {chain} / {target_date}")
        return []

    downloaded = []
    for item in matched:
        print(f"Downloading: {item['name']}")
        path = download_file(token, chain, target_date, item["name"])
        downloaded.append(path)

    return downloaded


# def download_range(chain: str, start_date: date, end_date: date) -> None:
#     token = get_token()
#     # print(f"Token: {token[:20]}...") 

#     current_date = start_date
#     while current_date <= end_date:
#         print(f"\nProcessing {chain} / {current_date}")
#         files = download_day(token, chain, current_date)
#         print(f"Downloaded files: {files}")
#         current_date += timedelta(days=1)


# if __name__ == "__main__":
#     download_range(
#         chain="bitcoin",
#         start_date=date(2026, 1, 1),
#         end_date=date(2026, 1, 2),
#     )
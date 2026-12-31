"""Jednorazowy komunikat z prywatnego arkusza. Zdarzenia push i dispatch tylko sprawdzają konfigurację."""
import argparse
import datetime as dt
import json
import os
import re
import sys
import time
from urllib.parse import urlsplit

import gspread
import requests
from google.oauth2.service_account import Credentials

TARGET = dt.datetime(2026, 12, 31, 23, 0, tzinfo=dt.timezone.utc)
SCOPES = ["https://www.googleapis.com/auth/spreadsheets.readonly"]


def load_payload():
    creds = Credentials.from_service_account_info(
        json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"]), scopes=SCOPES
    )
    client = gspread.authorize(creds)
    index = client.open_by_key(os.environ["SHEET_ID"])
    key = index.worksheet("IntegracjaNowyRok2027").acell("A1").value or ""
    if not re.fullmatch(r"[A-Za-z0-9_-]{20,100}", key):
        raise ValueError("Invalid reference")
    rows = client.open_by_key(key).sheet1.get("A1:A4")
    if len(rows) != 4 or any(len(row) != 1 for row in rows):
        raise ValueError("Invalid payload")
    marker, role, target, message = [row[0] for row in rows]
    if marker != "streamhouse-newyear-2027" or target != "2026-12-31T23:00:00Z":
        raise ValueError("Invalid target")
    if not re.fullmatch(r"[0-9]{17,20}", role) or not message.strip():
        raise ValueError("Invalid role or message")
    content = f"<@&{role}>\n{message}"
    if len(content) > 2000:
        raise ValueError("Message too long")
    url = urlsplit(os.environ["DISCORD_WEBHOOK_URL"])
    if (url.scheme != "https" or url.hostname not in ("discord.com", "discordapp.com")
            or url.username or url.password or url.port
            or not re.fullmatch(r"/api(?:/v[0-9]+)?/webhooks/[0-9]+/[^/]+", url.path)):
        raise ValueError("Invalid webhook")
    return url.scheme + "://" + url.netloc + url.path, role, content


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--wait-and-send", action="store_true")
    args = parser.parse_args()
    if args.check == args.wait_and_send:
        raise ValueError("Choose exactly one mode")
    if args.wait_and_send and (
        os.environ.get("GITHUB_EVENT_NAME") != "schedule"
        or os.environ.get("GITHUB_RUN_ATTEMPT") != "1"
    ):
        print("Wysyłka wyłączona dla tego uruchomienia.")
        return
    url, role, content = load_payload()
    if args.check:
        print("Konfiguracja i treść poprawne. Nic nie wysłano.")
        return
    now = dt.datetime.now(dt.timezone.utc)
    if now < TARGET - dt.timedelta(minutes=40) or now > TARGET + dt.timedelta(minutes=3):
        raise ValueError("Outside delivery window")
    while (delay := (TARGET - dt.datetime.now(dt.timezone.utc)).total_seconds()) > 0:
        time.sleep(min(delay, 1))
    if dt.datetime.now(dt.timezone.utc) > TARGET + dt.timedelta(minutes=3):
        raise ValueError("Delivery window expired")
    # Nie ponawiamy POST po błędzie: Discord mógł już przyjąć wiadomość.
    response = requests.post(
        url, params={"wait": "true"}, timeout=25, allow_redirects=False,
        json={"content": content, "allowed_mentions": {"parse": [], "roles": [role]}},
    )
    if response.status_code != 200:
        print(f"Discord HTTP {response.status_code}; nie ponawiam automatycznie.")
        sys.exit(1)
    data = response.json()
    if not data.get("id"):
        print("Brak potwierdzenia wiadomości; nie ponawiam automatycznie.")
        sys.exit(1)
    if role not in data.get("mention_roles", []):
        print("Wiadomość wysłana, lecz Discord nie potwierdził roli; nie ponawiam.")
        sys.exit(1)
    print("Discord potwierdził wiadomość i wskazaną rolę.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Wyjątki bibliotek mogą zawierać adres webhooka lub identyfikatory plików.
        print("Błąd konfiguracji lub połączenia:", type(exc).__name__)
        sys.exit(1)

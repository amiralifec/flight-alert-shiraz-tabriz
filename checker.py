#!/usr/bin/env python3
"""
Flight price checker for Shiraz / Asaluyeh ↔ Tabriz
Sends Telegram alert when price drops below threshold.
"""

import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import requests

# -------------------- Config --------------------
CONFIG_PATH = Path(__file__).parent / "config.json"

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
CHAT_ID = os.environ.get("CHAT_ID", "")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.alibaba.ir/",
    "Origin": "https://www.alibaba.ir",
    "ab-channel": "WEB-NEW,PRODUCTION,CSR,www.alibaba.ir,N,Chrome,120.0.0.0,N,N,Windows",
}


def load_config():
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


def send_telegram(text: str):
    if not TELEGRAM_TOKEN or not CHAT_ID:
        print("TELEGRAM_TOKEN or CHAT_ID missing")
        print(text)
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {
        "chat_id": CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    try:
        r = requests.post(url, json=payload, timeout=15)
        r.raise_for_status()
        print("Telegram message sent")
    except Exception as e:
        print(f"Failed to send Telegram: {e}")


def search_alibaba(origin: str, destination: str, date_str: str):
    """
    Try to fetch domestic flights from Alibaba.
    Returns list of dicts with price (toman), airline, time, seats or empty list.
    """
    # Common pattern used by community scripts
    base = "https://ws.alibaba.ir/api/v1/flights/domestic/available"
    params = {
        "origin": origin,
        "destination": destination,
        "departureDate": date_str,
        "adult": 1,
        "child": 0,
        "infant": 0,
    }

    try:
        r = requests.get(base, params=params, headers=HEADERS, timeout=20)
        if r.status_code != 200:
            print(f"Alibaba status {r.status_code} for {origin}-{destination} {date_str}")
            return []

        data = r.json()
        result = data.get("result") or {}
        departing = result.get("departing") or result.get("availableFlights") or []

        flights = []
        for f in departing:
            try:
                # Price is usually in Rial on API → convert to Toman
                price_rial = f.get("price") or f.get("adultPrice") or f.get("fare") or 0
                if isinstance(price_rial, dict):
                    price_rial = price_rial.get("adult") or price_rial.get("amount") or 0
                price = int(price_rial) // 10 if price_rial > 100000 else int(price_rial)

                seats = f.get("seat") or f.get("availableSeats") or f.get("remainingSeats") or 0
                if seats == 0:
                    continue

                airline = f.get("airlineName") or f.get("airline") or f.get("carrierName") or "-"
                flight_no = f.get("flightNumber") or f.get("flightNo") or ""
                leave = f.get("leaveDateTime") or f.get("departureDateTime") or ""
                time_str = leave.split("T")[1][:5] if "T" in leave else leave

                flights.append({
                    "price": price,
                    "airline": airline,
                    "flight_no": flight_no,
                    "time": time_str,
                    "seats": seats,
                    "date": date_str,
                })
            except Exception:
                continue

        return sorted(flights, key=lambda x: x["price"])
    except Exception as e:
        print(f"Error searching {origin}-{destination}: {e}")
        return []


def main():
    config = load_config()

    if not config.get("enabled", False):
        print("Monitoring is disabled in config.json")
        return

    mode = config.get("mode", "south")
    days = int(config.get("days", 3))
    threshold = int(config.get("threshold", 5000000))

    routes = config.get("routes", {}).get(mode, [])
    if not routes:
        print(f"No routes defined for mode: {mode}")
        return

    print(f"Mode: {mode} | Days: {days} | Threshold: {threshold:,} Toman")

    today = datetime.now()
    found = []

    for day_offset in range(days):
        date = today + timedelta(days=day_offset)
        date_str = date.strftime("%Y-%m-%d")

        for route in routes:
            origin = route["origin"]
            dest = route["destination"]
            name = route.get("name", f"{origin} → {dest}")

            flights = search_alibaba(origin, dest, date_str)
            if not flights:
                continue

            cheapest = flights[0]
            print(f"{name} | {date_str} | cheapest: {cheapest['price']:,} Toman")

            if cheapest["price"] <= threshold:
                found.append({
                    "route": name,
                    "date": date_str,
                    **cheapest,
                })

    if not found:
        print("No flights under threshold.")
        return

    # Build message
    lines = ["🚨 <b>قیمت مناسب پیدا شد!</b>\n"]
    for f in found:
        lines.append(
            f"✈️ <b>{f['route']}</b>\n"
            f"📅 {f['date']}  ⏰ {f['time']}\n"
            f"🏢 {f['airline']} {f.get('flight_no', '')}\n"
            f"💰 <b>{f['price']:,} تومان</b>\n"
            f"صندلی باقی‌مانده: {f['seats']}\n"
        )
    lines.append("\nلینک خرید: https://www.alibaba.ir")

    message = "\n".join(lines)
    send_telegram(message)
    print("Done.")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
Flight price checker for Shiraz / Asaluyeh ↔ Tabriz
- Dual threshold: warning (8M) + urgent (5M)
- Prefer early morning / late night flights
- Track lowest prices in heartbeat
- Links to Alibaba + FlyToday
"""

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

CONFIG_PATH = Path(__file__).parent / "config.json"

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
CHAT_ID = os.environ.get("CHAT_ID", "")

IRAN_TZ = timezone(timedelta(hours=3, minutes=30))

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.alibaba.ir/",
    "Origin": "https://www.alibaba.ir",
    "ab-channel": "WEB-NEW,PRODUCTION,CSR,www.alibaba.ir,N,Chrome,120.0.0.0,N,N,Windows",
}


def now_iran():
    return datetime.now(IRAN_TZ)


def load_config():
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


def send_telegram(text: str):
    if not TELEGRAM_TOKEN or not CHAT_ID:
        print("TELEGRAM_TOKEN or CHAT_ID missing")
        print(text)
        return False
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
        return True
    except Exception as e:
        print(f"Failed to send Telegram: {e}")
        return False


def make_alibaba_link(origin: str, destination: str, date_str: str) -> str:
    return f"https://www.alibaba.ir/flights/{origin}-{destination}?departing={date_str}&adult=1&child=0&infant=0"


def make_flytoday_link(origin: str, destination: str, date_str: str) -> str:
    return f"https://www.flytoday.ir/flight/search?departure={origin}&arrival={destination}&departureDate={date_str}&adult=1"


def parse_hour(time_str: str) -> int:
    try:
        return int(str(time_str).split(":")[0])
    except Exception:
        return 12


def is_preferred_time(time_str: str) -> bool:
    """صبح زود (۵–۸) یا شب (۲۱–۲۴) معمولاً ارزان‌تر"""
    h = parse_hour(time_str)
    return h <= 8 or h >= 21


def search_alibaba(origin: str, destination: str, date_str: str):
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
                    "origin": origin,
                    "destination": destination,
                    "preferred": is_preferred_time(time_str),
                    "source": "alibaba",
                })
            except Exception:
                continue

        # ارزان‌تر اول، بعد پروازهای ترجیحی ساعت
        return sorted(flights, key=lambda x: (x["price"], 0 if x["preferred"] else 1))
    except Exception as e:
        print(f"Error searching {origin}-{destination}: {e}")
        return []


def should_send_heartbeat() -> bool:
    now = now_iran()
    return now.minute in (0, 20, 40) and now.hour % 5 == 0


def main():
    config = load_config()

    if not config.get("enabled", False):
        print("Monitoring is disabled in config.json")
        return

    mode = config.get("mode", "south")
    days = int(config.get("days", 5))
    threshold = int(config.get("threshold", 5000000))
    warning_threshold = int(config.get("warning_threshold", 8000000))

    routes = config.get("routes", {}).get(mode, [])
    if not routes:
        print(f"No routes defined for mode: {mode}")
        return

    print(f"Mode: {mode} | Days: {days} | Urgent: {threshold:,} | Warning: {warning_threshold:,}")

    today = now_iran()
    urgent = []
    warnings = []
    all_cheapest = []  # برای نمایش در heartbeat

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
            print(f"{name} | {date_str} | cheapest: {cheapest['price']:,} Toman | preferred={cheapest['preferred']}")

            item = {
                "route": name,
                "date": date_str,
                "link_alibaba": make_alibaba_link(origin, dest, date_str),
                "link_flytoday": make_flytoday_link(origin, dest, date_str),
                **cheapest,
            }
            all_cheapest.append(item)

            if cheapest["price"] <= threshold:
                urgent.append(item)
            elif cheapest["price"] <= warning_threshold:
                warnings.append(item)

    # مرتب‌سازی بر اساس قیمت
    urgent.sort(key=lambda x: x["price"])
    warnings.sort(key=lambda x: x["price"])
    all_cheapest.sort(key=lambda x: x["price"])

    if urgent:
        lines = ["🚨 <b>قیمت عالی پیدا شد! سریع اقدام کن</b>\n"]
        for f in urgent[:6]:
            pref = " ⭐ساعت مناسب" if f.get("preferred") else ""
            seats_warn = " ⚠️ظرفیت کم" if f.get("seats", 99) <= 3 else ""
            lines.append(
                f"✈️ <b>{f['route']}</b>{pref}{seats_warn}\n"
                f"📅 {f['date']}  ⏰ {f['time']}\n"
                f"🏢 {f['airline']} {f.get('flight_no', '')}\n"
                f"💰 <b>{f['price']:,} تومان</b> | صندلی: {f['seats']}\n"
                f"🔗 <a href=\"{f['link_alibaba']}\">علی‌بابا</a> | "
                f"<a href=\"{f['link_flytoday']}\">فلای‌تودی</a>\n"
            )
        lines.append("\n⚡ ظرفیت محدود است، سریع رزرو کن!")
        send_telegram("\n".join(lines))

    elif warnings:
        lines = ["🟡 <b>قیمت خوب پیدا شد (هشدار زودهنگام)</b>\n"]
        for f in warnings[:5]:
            pref = " ⭐ساعت مناسب" if f.get("preferred") else ""
            lines.append(
                f"✈️ <b>{f['route']}</b>{pref}\n"
                f"📅 {f['date']}  ⏰ {f['time']}\n"
                f"🏢 {f['airline']} {f.get('flight_no', '')}\n"
                f"💰 <b>{f['price']:,} تومان</b> | صندلی: {f['seats']}\n"
                f"🔗 <a href=\"{f['link_alibaba']}\">علی‌بابا</a> | "
                f"<a href=\"{f['link_flytoday']}\">فلای‌تودی</a>\n"
            )
        lines.append("\nاگر نزدیک‌تر به ۵ میلیون شد خبر فوری می‌دم.")
        send_telegram("\n".join(lines))

    else:
        print("No flights under warning/urgent threshold.")
        force_heartbeat = os.environ.get("FORCE_HEARTBEAT", "").lower() in ("1", "true", "yes")
        if force_heartbeat or should_send_heartbeat():
            now_str = now_iran().strftime("%Y-%m-%d %H:%M")
            msg = (
                f"✅ <b>ربات زنده است</b>\n"
                f"🕐 {now_str} (به وقت ایران)\n"
                f"🔍 حالت: {mode}\n"
                f"📅 چک کردن {days} روز آینده\n"
                f"💰 آستانه فوری: {threshold:,} | هشدار: {warning_threshold:,}\n"
            )
            if all_cheapest:
                best = all_cheapest[0]
                msg += (
                    f"\n📉 ارزان‌ترین پیدا شده الان:\n"
                    f"{best['route']} | {best['date']} | {best['price']:,} تومان"
                )
            else:
                msg += "\n📉 در این دور پروازی پیدا نشد."
            send_telegram(msg)

    print("Done.")


if __name__ == "__main__":
    main()

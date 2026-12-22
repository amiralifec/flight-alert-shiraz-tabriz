#!/usr/bin/env python3
"""
Flight price checker for Shiraz / Asaluyeh ↔ Tabriz
Sources: MrBilit (primary) + Alibaba
Dual threshold + reliable heartbeat every 3 hours
"""

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

CONFIG_PATH = Path(__file__).parent / "config.json"
STATE_PATH = Path(__file__).parent / "last_heartbeat.json"

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
CHAT_ID = os.environ.get("CHAT_ID", "")

IRAN_TZ = timezone(timedelta(hours=3, minutes=30))
HEARTBEAT_EVERY = timedelta(hours=3)

ALIBABA_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.alibaba.ir/",
    "Origin": "https://www.alibaba.ir",
}

MRBILIT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Content-Type": "application/json",
    "Origin": "https://mrbilit.com",
    "Referer": "https://mrbilit.com/",
}


def now_iran():
    return datetime.now(IRAN_TZ)


def load_config():
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


def load_last_heartbeat():
    if not STATE_PATH.exists():
        return None
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return datetime.fromisoformat(data["last"])
    except Exception:
        return None


def save_last_heartbeat():
    STATE_PATH.write_text(
        json.dumps({"last": now_iran().isoformat()}, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"Heartbeat state saved: {STATE_PATH}")


def should_send_heartbeat(force: bool = False) -> bool:
    if force:
        return True
    last = load_last_heartbeat()
    if last is None:
        return True
    # اگر timezone نداشت، فرض ایران
    if last.tzinfo is None:
        last = last.replace(tzinfo=IRAN_TZ)
    elapsed = now_iran() - last
    print(f"Last heartbeat: {last} | elapsed: {elapsed}")
    return elapsed >= HEARTBEAT_EVERY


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


def make_mrbilit_link(origin: str, destination: str, date_str: str) -> str:
    return f"https://mrbilit.com/flights/{origin}-{destination}?departing={date_str}&adult=1"


def parse_hour(time_str: str) -> int:
    try:
        return int(str(time_str).split(":")[0])
    except Exception:
        return 12


def is_preferred_time(time_str: str) -> bool:
    h = parse_hour(time_str)
    return h <= 8 or h >= 21


def to_toman(value) -> int:
    try:
        v = int(value)
    except Exception:
        return 0
    if v > 100000:
        return v // 10
    return v


def search_mrbilit(origin: str, destination: str, date_str: str):
    url = "https://flight.atighgasht.com/api/Flights"
    body = {
        "AdultCount": 1,
        "ChildCount": 0,
        "InfantCount": 0,
        "CabinClass": "All",
        "Baggage": True,
        "IncludeFlightsWithHigherCapacity": False,
        "Routes": [
            {
                "OriginCode": origin,
                "DestinationCode": destination,
                "DepartureDate": date_str,
            }
        ],
    }
    try:
        r = requests.post(url, json=body, headers=MRBILIT_HEADERS, timeout=30)
        if r.status_code != 200:
            print(f"MrBilit status {r.status_code} for {origin}-{destination} {date_str}")
            return []

        data = r.json()
        flights_raw = data.get("Flights") or []
        flights = []

        for fl in flights_raw:
            try:
                prices = fl.get("Prices") or []
                if not prices:
                    continue

                best = None
                best_price = None
                for p in prices:
                    adl = next(
                        (pf.get("TotalFare") for pf in (p.get("PassengerFares") or []) if pf.get("PaxType") == "ADL"),
                        None,
                    )
                    if adl is None:
                        continue
                    price = to_toman(adl)
                    if price <= 0:
                        continue
                    if best_price is None or price < best_price:
                        best_price = price
                        best = p

                if not best or best_price is None:
                    continue

                seats = best.get("Capacity")
                try:
                    seats = int(seats) if seats is not None else 9
                except Exception:
                    seats = 9
                if seats == 0:
                    continue

                segments = fl.get("Segments") or []
                legs = [leg for s in segments for leg in (s.get("Legs") or [])]
                if not legs:
                    continue

                leave = legs[0].get("DepartureTime") or ""
                time_str = leave[11:16] if len(leave) >= 16 else (leave[:5] if leave else "-")

                airline = ((legs[0].get("Airline") or {}).get("PersianTitle")) or legs[0].get("AirlineCode") or "-"
                flight_no = f"{legs[0].get('AirlineCode', '')} {legs[0].get('FlightNumber', '')}".strip()

                flights.append({
                    "price": best_price,
                    "airline": airline,
                    "flight_no": flight_no,
                    "time": time_str,
                    "seats": seats,
                    "date": date_str,
                    "origin": origin,
                    "destination": destination,
                    "preferred": is_preferred_time(time_str),
                    "source": "mrbilit",
                    "charter": bool(best.get("IsCharter")),
                })
            except Exception as e:
                print(f"MrBilit parse error: {e}")
                continue

        return sorted(flights, key=lambda x: (x["price"], 0 if x["preferred"] else 1))
    except Exception as e:
        print(f"Error MrBilit {origin}-{destination}: {e}")
        return []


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
        r = requests.get(base, params=params, headers=ALIBABA_HEADERS, timeout=25)
        if r.status_code != 200:
            print(f"Alibaba status {r.status_code} for {origin}-{destination} {date_str}")
            return []

        data = r.json()
        result = data.get("result") or data.get("data") or {}
        departing = (
            result.get("departing")
            or result.get("availableFlights")
            or result.get("flights")
            or []
        )

        flights = []
        for f in departing:
            try:
                price_raw = f.get("price") or f.get("adultPrice") or f.get("fare") or 0
                if isinstance(price_raw, dict):
                    price_raw = price_raw.get("adult") or price_raw.get("amount") or 0
                price = to_toman(price_raw)
                if price <= 0:
                    continue

                seats = f.get("seat") or f.get("availableSeats") or f.get("remainingSeats")
                try:
                    seats = int(seats) if seats is not None else 9
                except Exception:
                    seats = 9
                if seats == 0:
                    continue

                airline = f.get("airlineName") or f.get("airline") or "-"
                if isinstance(airline, dict):
                    airline = airline.get("name") or "-"
                flight_no = f.get("flightNumber") or f.get("flightNo") or ""
                leave = f.get("leaveDateTime") or f.get("departureDateTime") or ""
                time_str = leave.split("T")[1][:5] if "T" in str(leave) else (str(leave)[:5] if leave else "-")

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
                    "charter": False,
                })
            except Exception:
                continue

        return sorted(flights, key=lambda x: x["price"])
    except Exception as e:
        print(f"Error Alibaba {origin}-{destination}: {e}")
        return []


def search_all(origin: str, destination: str, date_str: str):
    mb = search_mrbilit(origin, destination, date_str)
    ab = search_alibaba(origin, destination, date_str)
    return sorted(mb + ab, key=lambda x: (x["price"], 0 if x.get("preferred") else 1))


def format_flight_block(f: dict) -> str:
    pref = " ⭐" if f.get("preferred") else ""
    src = "مستربلیط" if f.get("source") == "mrbilit" else "علی‌بابا"
    charter = " | چارتر" if f.get("charter") else ""
    return (
        f"✈️ <b>{f['route']}</b>{pref}\n"
        f"📅 {f['date']}  ⏰ {f['time']}\n"
        f"🏢 {f['airline']} {f.get('flight_no', '')}{charter}\n"
        f"💰 <b>{f['price']:,} تومان</b> | صندلی: {f['seats']} | منبع: {src}\n"
        f"🔗 <a href=\"{f['link_mrbilit']}\">مستربلیط</a> | "
        f"<a href=\"{f['link_alibaba']}\">علی‌بابا</a>"
    )


def send_heartbeat(mode: str, days: int, threshold: int, warning_threshold: int, all_cheapest: list):
    now_str = now_iran().strftime("%Y-%m-%d %H:%M")
    lines = [
        "✅ <b>ربات زنده است</b>",
        f"🕐 {now_str} (به وقت ایران)",
        f"🔍 حالت: {mode}",
        f"📅 چک کردن {days} روز آینده",
        f"💰 آستانه فوری: {threshold:,} | هشدار: {warning_threshold:,}",
        "",
    ]
    if all_cheapest:
        lines.append("📉 <b>ارزان‌ترین‌های پیدا شده الان:</b>\n")
        for f in all_cheapest[:3]:
            lines.append(format_flight_block(f) + "\n")
    else:
        lines.append("📉 در این دور هیچ پروازی از مستربلیط/علی‌بابا برنگشت.")
    ok = send_telegram("\n".join(lines))
    if ok:
        save_last_heartbeat()
    return ok


def main():
    config = load_config()

    if not config.get("enabled", False):
        print("Monitoring is disabled in config.json")
        return

    mode = config.get("mode", "south")
    days = int(config.get("days", 7))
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
    all_cheapest = []

    for day_offset in range(days):
        date = today + timedelta(days=day_offset)
        date_str = date.strftime("%Y-%m-%d")

        for route in routes:
            origin = route["origin"]
            dest = route["destination"]
            name = route.get("name", f"{origin} → {dest}")

            flights = search_all(origin, dest, date_str)
            if not flights:
                continue

            cheapest = flights[0]
            print(f"{name} | {date_str} | {cheapest['price']:,} | {cheapest['source']}")

            item = {
                "route": name,
                "date": date_str,
                "link_alibaba": make_alibaba_link(origin, dest, date_str),
                "link_mrbilit": make_mrbilit_link(origin, dest, date_str),
                **cheapest,
            }
            all_cheapest.append(item)

            if cheapest["price"] <= threshold:
                urgent.append(item)
            elif cheapest["price"] <= warning_threshold:
                warnings.append(item)

    urgent.sort(key=lambda x: x["price"])
    warnings.sort(key=lambda x: x["price"])
    all_cheapest.sort(key=lambda x: x["price"])

    if urgent:
        lines = ["🚨 <b>قیمت عالی پیدا شد! سریع اقدام کن</b>\n"]
        for f in urgent[:6]:
            lines.append(format_flight_block(f) + "\n")
        lines.append("\n⚡ ظرفیت محدود است، سریع رزرو کن!")
        send_telegram("\n".join(lines))

    elif warnings:
        lines = ["🟡 <b>قیمت خوب پیدا شد (هشدار زودهنگام)</b>\n"]
        for f in warnings[:5]:
            lines.append(format_flight_block(f) + "\n")
        lines.append("\nاگر نزدیک‌تر به ۵ میلیون شد خبر فوری می‌دم.")
        send_telegram("\n".join(lines))

    # پیام زنده بودن: هر ۳ ساعت یک‌بار (حتی اگر هشدار هم فرستاده شده باشد)
    force_heartbeat = os.environ.get("FORCE_HEARTBEAT", "").lower() in ("1", "true", "yes")
    if should_send_heartbeat(force=force_heartbeat):
        send_heartbeat(mode, days, threshold, warning_threshold, all_cheapest)
    else:
        print("Heartbeat not due yet.")

    print("Done.")


if __name__ == "__main__":
    main()

from datetime import date
import http.cookiejar
import random
import re
import time
import urllib.parse
import urllib.request

BASE_URL = "http://127.0.0.1:5555"
USERNAME = "loadtest_user"
PASSWORD = "password123"

SAMPLE_EXPENSES = [
    ("Filter Coffee", "food", "60.00"),
    ("Metro Card Topup", "transport", "300.00"),
    ("Lunch Thali", "food", "180.50"),
    ("Notebook Pack", "stationery", "145.00"),
    ("Internet Bill", "utilities", "799.00"),
]


def make_client():
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def send(client, method, path, form_data=None):
    data = urllib.parse.urlencode(form_data).encode() if form_data else None
    req = urllib.request.Request(f"{BASE_URL}{path}", data=data, method=method)
    with client.open(req) as resp:
        backend = resp.headers.get("X-Backend-Server", "unknown")
        body = resp.read().decode("utf-8", errors="replace")
        print(f"{method:4s} {path:<18s} -> status={resp.status} backend={backend}")
        return body


def main(rounds=6):
    client = make_client()

    # Register once (if the account already exists, Flask shows a flash message and we log in)
    send(client, "POST", "/register", {"username": USERNAME, "password": PASSWORD})
    send(client, "POST", "/login", {"username": USERNAME, "password": PASSWORD})

    for step in range(1, rounds + 1):
        title, category, price = random.choice(SAMPLE_EXPENSES)
        html = send(
            client,
            "POST",
            "/add",
            {
                "title": f"{title} #{step}",
                "category": category,
                "price": price,
                "date": date.today().isoformat(),
            },
        )

        send(client, "GET", f"/?q={urllib.parse.quote(category)}")

        # Delete an item roughly every other round if a /delete/<id> form appears in the HTML
        match = re.search(r"/delete/(\d+)", html)
        if match and step % 2 == 0:
            send(client, "POST", f"/delete/{match.group(1)}", {})

        time.sleep(random.uniform(0.3, 1.0))

    send(client, "POST", "/logout", {})


if __name__ == "__main__":
    main(rounds=6)

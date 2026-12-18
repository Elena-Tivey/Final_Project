import requests
import app

key = app.GOOGLE_BOOKS_API_KEY
print("Key loaded:", bool(key), key[:6] + "..." if key else "(empty)")

r = requests.get(
    app.GOOGLE_BOOKS_URL,
    params={"q": "isbn:9781449372620", "key": key},
    timeout=10,
)
print("Status:", r.status_code)
print(r.text[:300])
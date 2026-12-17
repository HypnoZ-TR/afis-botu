import os
import json
import time
import re
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin

BOT_TOKEN = os.environ.get("TELEGRAM_TOKEN")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")
SEEN_FILE = "seen_catalogs.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/130.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
}

# Birden fazla yedekli hedef: Biri 404 verirse veya değişirse diğerini dener
TARGETS = {
    "BİM": [
        "https://www.bim.com.tr/Categories/680/afisler.aspx",
        "https://www.akakce.com/brosurler/bim/",
    ],
    "A101": [
        "https://www.a101.com.tr/afisler/",
        "https://www.akakce.com/brosurler/a101/",
    ],
    "ŞOK": [
        "https://www.sokmarket.com.tr/haftanin-firsatlari/",
        "https://www.akakce.com/brosurler/sok/",
    ],
}

def load_seen():
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE, "r", encoding="utf-8") as f:
            try:
                return set(json.load(f))
            except json.JSONDecodeError:
                return set()
    return set()

def save_seen(seen_set):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(list(seen_set)), f, ensure_ascii=False, indent=2)

def is_valid_image_url(url: str) -> bool:
    low = url.lower()
    if low.startswith("data:") or low.endswith(".svg") or low.endswith(".gif"):
        return False
    blacklist = [
        "logo", "icon", "favicon", "avatar", "sprite", "button",
        "flag", "banner-small", "footer", "header", "social", "appstore", "playstore"
    ]
    if any(b in low for b in blacklist):
        return False
    return any(ext in low for ext in [".jpg", ".jpeg", ".png", ".webp", "afis", "brosur", "katalog"])

def extract_images_from_url(market_name: str, url: str):
    try:
        r = requests.get(url, headers=HEADERS, timeout=20)
        if r.status_code != 200:
            print(f"[{market_name}] Erişim başarısız ({r.status_code}): {url}")
            return []
    except Exception as e:
        print(f"[{market_name}] Bağlantı hatası ({url}): {e}")
        return []

    soup = BeautifulSoup(r.text, "html.parser")
    images = []

    # 1. Tüm <img> etiketlerinden (lazy-load dahil) görsel topla
    for img in soup.find_all("img"):
        src = (
            img.get("data-src")
            or img.get("data-original")
            or img.get("data-lazy-src")
            or img.get("src")
        )
        if not src:
            continue
        full_url = urljoin(url, src.strip())
        if is_valid_image_url(full_url) and full_url not in images:
            images.append(full_url)

    # 2. Eğer az görsel çıktıysa doğrudan büyük broşür linki (<a href="...jpg">) ara
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if any(ext in href.lower() for ext in [".jpg", ".jpeg", ".png", ".webp"]):
            full_url = urljoin(url, href)
            if is_valid_image_url(full_url) and full_url not in images:
                images.append(full_url)

    # 3. Bazı sitelerde görseller JSON/script içinde gömülü olur; onları da regex ile yakala
    if not images:
        found = re.findall(r'https?://[^\s"\'<>]+\.(?:jpg|jpeg|png|webp)', r.text, re.IGNORECASE)
        for u in found:
            if is_valid_image_url(u) and u not in images:
                images.append(u)

    print(f"[{market_name}] {url} adresinden {len(images)} aday görsel bulundu.")
    return [(u, f"{market_name} Aktüel Kataloğu") for u in images[:30]]

def download_and_filter_image(img_url: str):
    """Görseli indirir; çok küçük olan (ikon/reklam) görselleri eler."""
    try:
        resp = requests.get(img_url, headers=HEADERS, timeout=20)
        if resp.status_code != 200:
            return None
        content = resp.content
        # 45 KB altındaki görseller genelde ikon veya küçük küçük resimlerdir (thumbnail), kataloğu atla
        if len(content) < 45_000:
            return None
        return content
    except Exception:
        return None

def send_album_to_telegram(market_name: str, items: list):
    if not items:
        return 0

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMediaGroup"
    sent_count = 0

    # Önce gerçekten büyük ve indirilebilir katalog görsellerini süz
    valid_photos = []
    for img_url, title in items:
        img_bytes = download_and_filter_image(img_url)
        if img_bytes:
            valid_photos.append((img_url, title, img_bytes))

    if not valid_photos:
        print(f"[{market_name}] İndirilebilir büyük katalog görseli bulunamadı.")
        return 0

    # Telegram'a 10'lu albümler halinde gönder
    for i in range(0, len(valid_photos), 10):
        chunk = valid_photos[i:i + 10]
        media = []
        files = {}

        for idx, (img_url, title, img_bytes) in enumerate(chunk):
            attach_name = f"photo_{idx}"
            files[attach_name] = (f"katalog_{idx}.jpg", img_bytes, "image/jpeg")
            media_item = {"type": "photo", "media": f"attach://{attach_name}"}
            if idx == 0:
                media_item["caption"] = f"🛒 {market_name} Yeni Katalog Geldi!"
            media.append(media_item)

        try:
            resp = requests.post(
                url,
                data={"chat_id": CHAT_ID, "media": json.dumps(media)},
                files=files,
                timeout=60,
            )
            if resp.status_code == 200:
                sent_count += len(chunk)
            else:
                print(f"[{market_name}] Telegram hatası: {resp.text}")
            time.sleep(2)
        except Exception as e:
            print(f"[{market_name}] Telegram bağlantı hatası: {e}")

    return sent_count

def main():
    if not BOT_TOKEN or not CHAT_ID:
        raise ValueError("TELEGRAM_TOKEN veya TELEGRAM_CHAT_ID eksik!")

    seen = load_seen()
    total_sent = 0

    for market_name, url_list in TARGETS.items():
        print(f"Kontrol ediliyor: {market_name}...")
        found_items = []
        for target_url in url_list:
            found_items = extract_images_from_url(market_name, target_url)
            if found_items:
                break

        new_items = [(u, t) for (u, t) in found_items if u not in seen]
        if new_items:
            sent = send_album_to_telegram(market_name, new_items)
            for u, _ in new_items:
                seen.add(u)
            total_sent += sent
            print(f"[{market_name}] Telegram'a {sent} katalog görseli gönderildi.")
        else:
            print(f"[{market_name}] Yeni katalog yok.")

    save_seen(seen)
    print(f"İşlem tamamlandı. Toplam gönderilen: {total_sent}")

if __name__ == "__main__":
    main()

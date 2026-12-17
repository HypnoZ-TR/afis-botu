import os
import json
import time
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
        "Chrome/128.0.0.0 Safari/537.36"
    )
}

# Marketlerin katalog sayfaları (Görsel URL yapıları değişirse burayı güncelleyebilirsin)
TARGETS = {
    "A101": "https://www.aktuel-urunler.com/a101-aktuel-urunler/",
    "BİM": "https://www.aktuel-urunler.com/bim-aktuel-urunler/",
    "ŞOK": "https://www.aktuel-urunler.com/sok-aktuel-urunler/",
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

def is_catalog_image(img_url: str) -> bool:
    """Logo, ikon veya küçük resimleri elemek için basit filtre."""
    low = img_url.lower()
    if not any(low.endswith(ext) or f"{ext}?" in low for ext in [".jpg", ".jpeg", ".png", ".webp"]):
        return False
    blacklist = ["logo", "icon", "banner", "avatar", "reklam", "ads", "button", "svg", "emoji", "150x150"]
    if any(b in low for b in blacklist):
        return False
    return True

def get_latest_catalog_images(market_name: str, list_url: str):
    """Marketin listeleme sayfasından en güncel katalog yazısına girip görselleri çeker."""
    try:
        r = requests.get(list_url, headers=HEADERS, timeout=20)
        r.raise_for_status()
    except Exception as e:
        print(f"[{market_name}] Liste sayfası hatası: {e}")
        return []

    soup = BeautifulSoup(r.text, "html.parser")
    
    # En üstteki ilk katalog yazısının linkini bul
    first_post = soup.select_one("article h2 a, .post-title a, .entry-title a")
    if not first_post or not first_post.get("href"):
        print(f"[{market_name}] Güncel katalog linki bulunamadı.")
        return []

    post_url = urljoin(list_url, first_post["href"])
    post_title = first_post.get_text(strip=True)

    try:
        pr = requests.get(post_url, headers=HEADERS, timeout=20)
        pr.raise_for_status()
    except Exception as e:
        print(f"[{market_name}] Katalog sayfası hatası: {e}")
        return []

    psoup = BeautifulSoup(pr.text, "html.parser")
    content_area = psoup.select_one(".entry-content, article") or psoup

    images = []
    for img in content_area.find_all("img"):
        # Lazy-load (sonradan yüklenen) görseller için data-src öncelikli
        src = img.get("data-src") or img.get("data-lazy-src") or img.get("src")
        if not src:
            continue
        full_url = urljoin(post_url, src.strip())
        if is_catalog_image(full_url) and full_url not in images:
            images.append(full_url)

    return [(url, post_title) for url in images]

def send_album_to_telegram(market_name: str, items: list):
    """
    Görselleri doğrudan indirip Telegram'a albüm (max 10'lu gruplar) olarak gönderir.
    items: [(img_url, title), ...]
    """
    if not items:
        return

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMediaGroup"
    
    # Telegram albüm limiti en fazla 10 fotoğraftır
    for i in range(0, len(items), 10):
        chunk = items[i:i + 10]
        media = []
        files = {}

        for idx, (img_url, title) in enumerate(chunk):
            try:
                img_resp = requests.get(img_url, headers=HEADERS, timeout=20)
                if img_resp.status_code != 200 or len(img_resp.content) < 10_000:
                    # 10 KB'dan küçükse muhtemelen hatalı/boş görseldir, atla
                    continue
                attach_name = f"photo_{idx}"
                files[attach_name] = (f"katalog_{idx}.jpg", img_resp.content, "image/jpeg")
                media_item = {
                    "type": "photo",
                    "media": f"attach://{attach_name}",
                }
                # Sadece albümün ilk fotoğrafına başlık ekle
                if idx == 0:
                    media_item["caption"] = f"🛒 {market_name} Yeni Katalog!\n{title}"
                media.append(media_item)
            except Exception as e:
                print(f"[{market_name}] Görsel indirme hatası ({img_url}): {e}")

        if not media:
            continue

        try:
            resp = requests.post(
                url,
                data={"chat_id": CHAT_ID, "media": json.dumps(media)},
                files=files,
                timeout=60,
            )
            if resp.status_code != 200:
                print(f"[{market_name}] Telegram gönderim hatası: {resp.text}")
            time.sleep(2)  # Rate-limit yememek için kısa bekleme
        except Exception as e:
            print(f"[{market_name}] Telegram istek hatası: {e}")

def main():
    if not BOT_TOKEN or not CHAT_ID:
        raise ValueError("TELEGRAM_TOKEN veya TELEGRAM_CHAT_ID ortam değişkenleri eksik!")

    seen = load_seen()
    new_found_total = 0

    for market_name, list_url in TARGETS.items():
        print(f"Kontrol ediliyor: {market_name}...")
        found_items = get_latest_catalog_images(market_name, list_url)
        new_items = [(u, t) for (u, t) in found_items if u not in seen]

        if new_items:
            print(f"[{market_name}] {len(new_items)} yeni görsel bulundu, gönderiliyor...")
            send_album_to_telegram(market_name, new_items)
            for u, _ in new_items:
                seen.add(u)
            new_found_total += len(new_items)
        else:
            print(f"[{market_name}] Yeni katalog yok.")

    save_seen(seen)
    print(f"İşlem tamam. Toplam gönderilen yeni görsel: {new_found_total}")

if __name__ == "__main__":
    main()

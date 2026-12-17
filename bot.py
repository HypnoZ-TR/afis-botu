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
        "Chrome/130.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
    "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
    "Referer": "https://www.akakce.com/",
}

TARGETS = {
    "BİM": "https://www.akakce.com/brosurler/bim/",
    "A101": "https://www.akakce.com/brosurler/a101/",
    "ŞOK": "https://www.akakce.com/brosurler/sok/",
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

def is_real_brochure_image(url: str) -> bool:
    low = url.lower()
    # Akakçe market logolarını (/im/m4/) ve ikonları kesinlikle ele
    if "/im/m4/" in low or "/im/m" in low:
        return False
    if low.startswith("data:") or low.endswith(".svg") or low.endswith(".gif"):
        return False
    blacklist = [
        "logo", "icon", "favicon", "avatar", "sprite", "button",
        "flag", "footer", "header", "social", "appstore", "playstore",
        "blank", "placeholder", "pixel", "_market"
    ]
    if any(b in low for b in blacklist):
        return False
    return any(ext in low for ext in [".jpg", ".jpeg", ".png", ".webp"])

def get_catalog_images(market_name: str, list_url: str):
    try:
        r = requests.get(list_url, headers=HEADERS, timeout=20)
        if r.status_code != 200:
            print(f"[{market_name}] Liste sayfası hatası: {r.status_code}")
            return []
    except Exception as e:
        print(f"[{market_name}] Bağlantı hatası: {e}")
        return []

    soup = BeautifulSoup(r.text, "html.parser")
    images = []

    # 1. Doğrudan liste sayfasındaki büyük broşür görsellerini (logo hariç) al
    for img in soup.find_all("img"):
        src = (
            img.get("data-src")
            or img.get("data-original")
            or img.get("data-lazy-src")
            or img.get("src")
        )
        if not src:
            continue
        full_url = urljoin(list_url, src.strip())
        if is_real_brochure_image(full_url) and full_url not in images:
            images.append(full_url)

    # 2. En güncel broşür detay linklerine girip orijinal yüksek kaliteli sayfaları topla
    brochure_links = []
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if "/brosurler/" in href and href.count("/") >= 4:
            full_link = urljoin(list_url, href)
            if full_link not in brochure_links and full_link != list_url:
                brochure_links.append(full_link)

    for b_url in brochure_links[:2]:  # En güncel ilk 2 kataloğa gir
        try:
            br = requests.get(b_url, headers=HEADERS, timeout=20)
            if br.status_code != 200:
                continue
            bsoup = BeautifulSoup(br.text, "html.parser")
            for img in bsoup.find_all("img"):
                src = (
                    img.get("data-src")
                    or img.get("data-original")
                    or img.get("data-lazy-src")
                    or img.get("src")
                )
                if not src:
                    continue
                full_url = urljoin(b_url, src.strip())
                if is_real_brochure_image(full_url) and full_url not in images:
                    images.append(full_url)
        except Exception as e:
            print(f"[{market_name}] Detay sayfa hatası: {e}")

    print(f"[{market_name}] Logo hariç {len(images)} gerçek broşür görseli adayı bulundu.")
    if images:
        print(f"[{market_name}] İlk 3 gerçek URL: {images[:3]}")
    return [(u, f"{market_name} Aktüel Kataloğu") for u in images[:20]]

def download_hq_image(market_name: str, img_url: str):
    try:
        resp = requests.get(img_url, headers=HEADERS, timeout=25)
        if resp.status_code != 200:
            return None
        content = resp.content
        size_kb = len(content) // 1024
        # Gerçek yüksek kaliteli katalog sayfası en az 30 KB olur
        if len(content) < 30_000:
            return None
        print(f"[{market_name}] Yüksek kaliteli görsel indirildi ({size_kb} KB): {img_url}")
        return content
    except Exception:
        return None

def send_album_to_telegram(market_name: str, items: list):
    if not items:
        return 0

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMediaGroup"
    valid_photos = []

    for img_url, title in items:
        img_bytes = download_hq_image(market_name, img_url)
        if img_bytes:
            valid_photos.append((img_url, title, img_bytes))

    if not valid_photos:
        print(f"[{market_name}] 30 KB üstü yüksek kaliteli broşür görseli bulunamadı.")
        return 0

    sent_count = 0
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

    for market_name, target_url in TARGETS.items():
        print(f"Kontrol ediliyor: {market_name}...")
        found_items = get_catalog_images(market_name, target_url)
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

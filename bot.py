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
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
    "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
    "Referer": "https://www.aktuel.blog/",
}

BASE_URL = "https://www.aktuel.blog/afisler"

MARKETS = {
    "BİM": "bim",
    "A101": "a101",
    "ŞOK": "sok",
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

def fetch_html(url: str):
    try:
        r = requests.get(url, headers=HEADERS, timeout=25)
        if r.status_code != 200:
            print(f"[HATA] {url} -> Durum kodu: {r.status_code}")
            return None
        return r.text
    except Exception as e:
        print(f"[HATA] {url} -> {e}")
        return None

def find_latest_catalog_url(html: str, market_key: str):
    """aktuel.blog/afisler sayfasından ilgili marketin EN ÜSTTEKİ (en yeni) katalog linkini bulur."""
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if f"/aktuel/{market_key}-" in href.lower():
            full_url = urljoin(BASE_URL, href)
            title = a.get_text(" ", strip=True)
            return full_url, title
    return None, None

def get_page_number(url: str) -> int:
    m = re.search(r"sayfa-(\d+)", url.lower())
    return int(m.group(1)) if m else 999

def extract_only_original_hd_pages(post_url: str):
    """
    Sadece bu kataloğun kendi orijinal tam çözünürlüklü görsellerini alır.
    /seo/, .480.webp, .960.webp, eski tarihler ve diğer marketler KESİNLİKLE elenir.
    """
    html = fetch_html(post_url)
    if not html:
        return []

    slug = post_url.rstrip("/").split("/")[-1].lower()
    escaped_removed = html.replace("\\/", "/")

    # Sadece banner_images/ altında, /seo/ içermeyen ve bu kataloğun slug'ını taşıyan .webp/.jpg/.png
    pattern = re.compile(
        rf"https://www\.aktuel\.blog/assets/images/banner_images/(?!seo/){re.escape(slug)}[^\s\"'<>\\]+\.(?:webp|jpg|jpeg|png)",
        re.IGNORECASE,
    )

    found = sorted(set(pattern.findall(escaped_removed)), key=get_page_number)
    print(f"   -> Temiz HD sayfa sayısı: {len(found)}")
    return found

def download_image(market_name: str, img_url: str):
    try:
        resp = requests.get(img_url, headers=HEADERS, timeout=25)
        if resp.status_code != 200 or len(resp.content) < 50_000:
            return None
        size_kb = len(resp.content) // 1024
        print(f"[{market_name}] İndirildi ({size_kb} KB): {img_url}")
        return resp.content
    except Exception as e:
        print(f"[{market_name}] İndirme hatası: {e}")
        return None

def send_album_to_telegram(market_name: str, title: str, image_urls: list):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMediaGroup"
    valid_photos = []

    for img_url in image_urls:
        img_bytes = download_image(market_name, img_url)
        if img_bytes:
            valid_photos.append((img_url, img_bytes))

    if not valid_photos:
        return 0

    sent_count = 0
    for i in range(0, len(valid_photos), 10):
        chunk = valid_photos[i:i + 10]
        media = []
        files = {}

        for idx, (img_url, img_bytes) in enumerate(chunk):
            attach_name = f"photo_{idx}"
            files[attach_name] = (f"{market_name}_sayfa_{i + idx + 1}.webp", img_bytes, "image/webp")
            media_item = {"type": "photo", "media": f"attach://{attach_name}"}
            if idx == 0 and i == 0:
                caption = f"🛒 {market_name} Yeni Katalog Geldi!"
                if title:
                    caption += f"\n{title[:120]}"
                media_item["caption"] = caption
            media.append(media_item)

        try:
            resp = requests.post(
                url,
                data={"chat_id": CHAT_ID, "media": json.dumps(media)},
                files=files,
                timeout=120,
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
    main_html = fetch_html(BASE_URL)
    if not main_html:
        print("Ana sayfa yüklenemedi.")
        return

    total_sent = 0

    for market_name, market_key in MARKETS.items():
        print(f"\nKontrol ediliyor: {market_name}...")
        post_url, post_title = find_latest_catalog_url(main_html, market_key)
        if not post_url:
            print(f"[{market_name}] Güncel katalog linki bulunamadı.")
            continue

        print(f"[{market_name}] Katalog: {post_url}")
        if post_url in seen:
            print(f"[{market_name}] Bu katalog zaten daha önce gönderildi.")
            continue

        img_urls = extract_only_original_hd_pages(post_url)
        if not img_urls:
            print(f"[{market_name}] Bu katalogda uygun HD sayfa bulunamadı.")
            continue

        sent = send_album_to_telegram(market_name, post_title, img_urls)
        if sent > 0:
            seen.add(post_url)
            total_sent += sent
            print(f"[{market_name}] Telegram'a {sent} adet orijinal HD sayfa gönderildi.")

    save_seen(seen)
    print(f"\nİşlem tamamlandı. Toplam gönderilen: {total_sent}")

if __name__ == "__main__":
    main()

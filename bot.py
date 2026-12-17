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
    "Referer": "https://aktuel-katalog.com/",
}

SOURCES = [
    "https://aktuel-katalog.com/",
    "https://www.aktuel.blog/afisler",
]

MARKETS = {
    "BİM": ["bim"],
    "A101": ["a101"],
    "ŞOK": ["sok", "şok"],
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

def clean_to_original_hd(url: str) -> str:
    """WordPress tarzı küçük boyut eklerini (-300x200, -768x1024 vb.) silip orijinal HD görseli döndür."""
    return re.sub(r"-\d{2,4}x\d{2,4}(?=\.(?:jpg|jpeg|png|webp))", "", url, flags=re.IGNORECASE)

def is_valid_catalog_image(url: str) -> bool:
    low = url.lower()
    if low.startswith("data:") or low.endswith(".svg") or low.endswith(".gif"):
        return False
    blacklist = [
        "logo", "icon", "favicon", "avatar", "sprite", "button",
        "flag", "footer", "header", "social", "appstore", "playstore",
        "blank", "placeholder", "pixel", "reklam", "banner", "ads",
        "cropped-", "150x150"
    ]
    if any(b in low for b in blacklist):
        return False
    return any(ext in low for ext in [".jpg", ".jpeg", ".png", ".webp"])

def fetch_soup(url: str):
    try:
        r = requests.get(url, headers=HEADERS, timeout=20)
        if r.status_code != 200:
            print(f"[HATA] {url} -> Durum kodu: {r.status_code}")
            return None
        return BeautifulSoup(r.text, "html.parser")
    except Exception as e:
        print(f"[HATA] {url} -> {e}")
        return None

def find_latest_post_url(soup, base_url: str, keywords: list):
    """En üstteki gerçek katalog yazısını (kategori linklerini atlayarak) bulur."""
    candidates = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        text = a.get_text(" ", strip=True)
        href_low = href.lower()
        text_low = text.lower()

        if any(k in href_low or k in text_low for k in keywords):
            # Genel kategori sayfalarını (/sok-aktuel/, /bim-aktuel/, /a101-aktuel/ vb.) atla
            if any(x in href_low for x in ["/category/", "/etiket/", "/tag/", "/author/", "#"]):
                continue
            path_only = href_low.replace(base_url.lower().rstrip("/"), "").strip("/")
            if path_only in ["sok-aktuel", "bim-aktuel", "a101-aktuel", "sok", "bim", "a101", ""]:
                continue

            full_url = urljoin(base_url, href)
            if full_url.rstrip("/") == base_url.rstrip("/"):
                continue
            # Tarih veya katalog kelimesi içeren linklere öncelik ver
            if any(w in href_low for w in ["2026", "aralik", "kasim", "katalog", "brosur", "aldin", "firsat"]):
                return full_url, text
            candidates.append((full_url, text))

    if candidates:
        return candidates[0]
    return None, None

def extract_hd_images_from_post(post_url: str):
    soup = fetch_soup(post_url)
    if not soup:
        return []

    images = []

    # 1. Tüm <img> etiketlerinden (data-src, srcset dahil) görsel topla
    for img in soup.find_all("img"):
        # Önce srcset varsa en büyük (sonuncu) görseli al
        srcset = img.get("srcset") or img.get("data-srcset")
        src = None
        if srcset:
            parts = [p.strip().split(" ")[0] for p in srcset.split(",") if p.strip()]
            if parts:
                src = parts[-1]
        if not src:
            src = (
                img.get("data-src")
                or img.get("data-lazy-src")
                or img.get("data-original")
                or img.get("data-full-url")
                or img.get("src")
            )
        if not src:
            continue

        full_url = urljoin(post_url, src.strip())
        if not is_valid_catalog_image(full_url):
            continue

        hd_url = clean_to_original_hd(full_url)
        if hd_url not in images:
            images.append(hd_url)

    # 2. <a href="...jpg"> şeklinde doğrudan büyük görsel linki varsa onları da al
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if any(ext in href.lower() for ext in [".jpg", ".jpeg", ".png", ".webp"]):
            full_url = urljoin(post_url, href)
            if is_valid_catalog_image(full_url):
                hd_url = clean_to_original_hd(full_url)
                if hd_url not in images:
                    images.append(hd_url)

    print(f"   -> Sayfada {len(images)} aday görsel bulundu.")
    if images:
        print(f"   -> Örnek ilk görsel: {images[0]}")
    return images

def download_hq_image(market_name: str, img_url: str):
    """Önce HD halini indirir; 404 verirse orijinal haliyle indirir."""
    try:
        resp = requests.get(img_url, headers=HEADERS, timeout=25)
        if resp.status_code != 200:
            return None
        content = resp.content
        size_kb = len(content) // 1024
        if len(content) < 40_000:
            return None
        print(f"[{market_name}] HD İndirildi ({size_kb} KB): {img_url}")
        return content
    except Exception:
        return None

def send_album_to_telegram(market_name: str, title: str, image_urls: list):
    if not image_urls:
        return 0

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMediaGroup"
    valid_photos = []

    for img_url in image_urls:
        img_bytes = download_hq_image(market_name, img_url)
        if img_bytes:
            valid_photos.append((img_url, img_bytes))

    if not valid_photos:
        print(f"[{market_name}] 40 KB üstü yüksek kaliteli görsel bulunamadı.")
        return 0

    sent_count = 0
    for i in range(0, len(valid_photos), 10):
        chunk = valid_photos[i:i + 10]
        media = []
        files = {}

        for idx, (img_url, img_bytes) in enumerate(chunk):
            attach_name = f"photo_{idx}"
            files[attach_name] = (f"katalog_{idx}.jpg", img_bytes, "image/jpeg")
            media_item = {"type": "photo", "media": f"attach://{attach_name}"}
            if idx == 0:
                caption_text = f"🛒 {market_name} Yeni Katalog!"
                if title:
                    caption_text += f"\n{title[:120]}"
                media_item["caption"] = caption_text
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

    soups = []
    for s_url in SOURCES:
        print(f"Site kontrol ediliyor: {s_url}")
        s = fetch_soup(s_url)
        if s:
            soups.append((s_url, s))

    if not soups:
        print("Hiçbir kaynak siteye erişilemedi!")
        return

    for market_name, keywords in MARKETS.items():
        print(f"\nKontrol ediliyor: {market_name}...")
        found_post = False

        for s_url, soup in soups:
            post_url, post_title = find_latest_post_url(soup, s_url, keywords)
            if not post_url:
                continue

            print(f"[{market_name}] Katalog sayfası bulundu: {post_url}")
            img_urls = extract_hd_images_from_post(post_url)
            new_urls = [u for u in img_urls if u not in seen]

            if new_urls:
                sent = send_album_to_telegram(market_name, post_title, new_urls)
                if sent > 0:
                    for u in new_urls:
                        seen.add(u)
                    total_sent += sent
                    found_post = True
                    print(f"[{market_name}] Telegram'a {sent} HD katalog sayfası gönderildi.")
                    break
            else:
                print(f"[{market_name}] Bu sayfadaki görseller zaten gönderilmiş veya boş.")
                found_post = True
                break

        if not found_post:
            print(f"[{market_name}] Güncel katalog bulunamadı.")

    save_seen(seen)
    print(f"\nİşlem tamamlandı. Toplam gönderilen: {total_sent}")

if __name__ == "__main__":
    main()

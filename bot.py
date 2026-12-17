import os
import json
import time
import requests
from urllib.parse import urljoin
from playwright.sync_api import sync_playwright

BOT_TOKEN = os.environ.get("TELEGRAM_TOKEN")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")
SEEN_FILE = "seen_catalogs.json"

OFFICIAL_TARGETS = {
    "BİM": "https://www.bim.com.tr/Categories/680/afisler.aspx",
    "A101": "https://www.a101.com.tr/aldin-aldin-gelecek-hafta-brosuru/",
    "ŞOK": "https://kurumsal.sokmarket.com.tr/haftanin-firsatlari",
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

def is_valid_poster(url: str) -> bool:
    low = url.lower()
    if low.startswith("data:") or low.endswith(".svg") or low.endswith(".gif"):
        return False
    blacklist = [
        "logo", "icon", "favicon", "avatar", "sprite", "button",
        "flag", "social", "appstore", "playstore", "blank", "placeholder",
        "pixel", "header", "footer"
    ]
    if any(b in low for b in blacklist):
        return False
    return any(ext in low for ext in [".jpg", ".jpeg", ".png", ".webp"])

def fetch_official_images_with_browser(page, market_name: str, url: str):
    """Gerçek Chrome tarayıcıyla resmi siteyi açıp en büyük katalog görsellerini yakalar."""
    print(f"\n[{market_name}] Tarayıcı ile açılıyor: {url}")
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(5000)  # Dinamik görsellerin yüklenmesini bekle
    except Exception as e:
        print(f"[{market_name}] Sayfa yükleme hatası: {e}")
        return []

    # Sayfayı aşağı kaydır (lazy-load görseller tetiklensin)
    try:
        for _ in range(3):
            page.evaluate("window.scrollBy(0, 800)")
            page.wait_for_timeout(1000)
    except Exception:
        pass

    # Tüm <img> ve büyük broşür linklerini topla
    img_urls = page.evaluate("""() => {
        const urls = [];
        document.querySelectorAll('img').forEach(img => {
            const src = img.getAttribute('data-src') || img.getAttribute('data-original') || img.src;
            if (src) urls.push({url: src, w: img.naturalWidth || 0, h: img.naturalHeight || 0});
        });
        document.querySelectorAll('a[href]').forEach(a => {
            const href = a.href || '';
            if (href.match(/\.(jpg|jpeg|png|webp)(\?|$)/i)) {
                urls.push({url: href, w: 1000, h: 1000});
            }
        });
        return urls;
    }""")

    # Sadece gerçek büyük afişleri (genişlik >= 400 px veya büyük link) süz
    filtered = []
    for item in img_urls:
        full_url = urljoin(url, item["url"].strip())
        if not is_valid_poster(full_url):
            continue
        if item["w"] >= 400 or item["h"] >= 400:
            if full_url not in filtered:
                filtered.append(full_url)

    print(f"[{market_name}] Bulunan yüksek kaliteli afiş sayısı: {len(filtered)}")
    if filtered:
        print(f"[{market_name}] Örnek ilk URL: {filtered[0]}")
    return filtered

def download_with_browser_context(context, market_name: str, img_url: str):
    """Görseli aynı tarayıcı oturumuyla (cookie/header korunarak) en orijinal haliyle indirir."""
    try:
        resp = context.request.get(img_url, timeout=30000)
        if resp.status != 200:
            print(f"[{market_name}] İndirme engeli ({resp.status}): {img_url}")
            return None
        body = resp.body()
        size_kb = len(body) // 1024
        if len(body) < 80_000:  # 80 KB altını ele (en yüksek kalite)
            return None
        print(f"[{market_name}] Orijinal İndirildi ({size_kb} KB): {img_url}")
        return body
    except Exception as e:
        print(f"[{market_name}] İndirme hatası: {e}")
        return None

def send_album_to_telegram(market_name: str, photos: list):
    """photos: [(img_url, img_bytes), ...]"""
    if not photos:
        return 0

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMediaGroup"
    sent_count = 0

    for i in range(0, len(photos), 10):
        chunk = photos[i:i + 10]
        media = []
        files = {}

        for idx, (img_url, img_bytes) in enumerate(chunk):
            attach_name = f"photo_{idx}"
            ext = "png" if ".png" in img_url.lower() else ("webp" if ".webp" in img_url.lower() else "jpg")
            files[attach_name] = (f"{market_name}_orijinal_{i + idx + 1}.{ext}", img_bytes, f"image/{ext}")
            media_item = {"type": "photo", "media": f"attach://{attach_name}"}
            if idx == 0 and i == 0:
                media_item["caption"] = f"🛒 {market_name} Resmi Site (Orijinal HD)"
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
    total_sent = 0

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/130.0.0.0 Safari/537.36"
            ),
            locale="tr-TR",
            viewport={"width": 1366, "height": 900},
        )
        page = context.new_page()

        for market_name, target_url in OFFICIAL_TARGETS.items():
            img_urls = fetch_official_images_with_browser(page, market_name, target_url)
            new_urls = [u for u in img_urls if u not in seen]

            if not new_urls:
                print(f"[{market_name}] Yeni orijinal görsel yok.")
                continue

            valid_photos = []
            for u in new_urls:
                b = download_with_browser_context(context, market_name, u)
                if b:
                    valid_photos.append((u, b))

            if valid_photos:
                sent = send_album_to_telegram(market_name, valid_photos)
                if sent > 0:
                    for u, _ in valid_photos:
                        seen.add(u)
                    total_sent += sent
                    print(f"[{market_name}] Telegram'a {sent} orijinal afiş gönderildi.")
            else:
                print(f"[{market_name}] 80 KB üstü orijinal görsel bulunamadı.")

        browser.close()

    save_seen(seen)
    print(f"\nİşlem tamamlandı. Toplam gönderilen: {total_sent}")

if __name__ == "__main__":
    main()

# StreamCapture

Windows için yerel çalışan canlı yayın kayıt uygulaması ve Chrome/Chromium (Manifest V3) tarayıcı eklentisi.

Tarayıcıda yakalanan `.m3u8` / `.mpd` yayın bağlantılarını ve sayfa linklerini yerel köprü (`127.0.0.1:8765`) üzerinden masaüstü uygulamasına aktarır; uzak sunucu veya hesap gerektirmez.

## Öne Çıkan Özellikler

- **Kayıpsız canlı yayın kaydı:** HLS/LL-HLS akışlarını geçici `.ts` olarak indirir, ardından yeniden kodlamadan MP4'e remux eder.
- **Kurtarılabilir kapatma:** Kayıt durdurulduğunda süreç grubuna nazik kapatma sinyali gönderir; yarım kalan kayıtların bozulmasını önler.
- **Ayrı iş kuyrukları:** Hızlı `-c copy` remux işlemleri ile ağır yeniden kodlama işleri birbirini bloke etmeden ayrı kuyruklarda ilerler; sadece ses işleri bu kuyrukları beklemez.
- **Akıllı dosya adı yönetimi:** İsteğe bağlı kalite eki (`_1080p`, `_1080p60`, `_m4a`) ve çakışma durumunda otomatik numara (`_2`, `_3` ...) veya tarih-saat eki ekler.
- **Masaüstü entegrasyonu:** Koyu tema, sistem tepsisi, Windows ile otomatik başlatma, ilk çalıştırma kurulumu, bitiş bildirimleri/sesi ve Geri Dönüşüm Kutusu'na silme.

## Kayıt ve Ses Modları

| Konteyner Modu | Davranış |
|---|---|
| `Otomatik` | Kodek çiftine göre doğal konteyner seçer |
| `MP4 Öncelikli` | Kayıpsız H.264 + AAC akışlarını tercih eder |
| `Zorla MP4` | Uyumsuz akışlarda hibrit `h264_nvenc` (`decode=cuda`), olmazsa `libx264` fallback kullanır |
| `Her Zaman MKV` | Çıktıyı doğrudan MKV konteynerinde tutar |

| Sadece Ses | Davranış |
|---|---|
| `Orijinal` | Kayıpsız ses akışı |
| `M4A` | AAC uyumlu çıktı |
| `MP3 320k` | Yeniden kodlanmış MP3 |

## Gereksinimler

- **İşletim sistemi:** Windows 10 / 11
- **Çalışma zamanı:** `yt-dlp`, `ffmpeg` ve `ffprobe` (`PATH` üzerinde veya uygulama klasöründe)
- **Kaynak koddan çalıştırmak/derlemek için:** Python 3 ve `app/requirements.txt` (`pyinstaller`, `pillow`, `pystray`; `send2trash` isteğe bağlı)
- **Kurulum paketi oluşturmak için:** [Inno Setup 6](https://jrsoftware.org/isdl.php) (`build.bat`, eksikse `winget` ile kurmayı dener)

## Kurulum ve Kullanım

### 1. Kaynak koddan çalıştırma

```bat
python -m pip install -r app\requirements.txt
python app\main.py
```

İlk açılışta çıktı klasörü, kalite ve konteyner tercihleri sorulur. Ayarlar `%APPDATA%\StreamCapture\config.json` dosyasında saklanır.

### 2. Tarayıcı eklentisini yükleme

1. Chrome/Chromium'da `chrome://extensions` adresini açın.
2. Sağ üstten **Geliştirici modu**nu etkinleştirin.
3. **Paketlenmemiş öğe yükle** diyerek proje içindeki `extension/` klasörünü seçin.
4. Masaüstü uygulaması açıkken eklenti simgesinden yakalanan yayını seçip **StreamCapture'a Gönder** ile kaydı başlatın.

### 3. `.exe` ve kurulum paketi derleme

```bat
build.bat
```

Betik sırasıyla bağımlılıkları kontrol eder, `app\generate_icons.py` ile ikonları üretir, PyInstaller ile `dist\StreamCapture\StreamCapture.exe` çıktısını alır ve `installer.iss` mevcutsa Inno Setup ile `dist\StreamCapture_Setup.exe` paketini oluşturur.

## Teknik Detaylar

<details>
<summary>Gelişmiş davranışlar ve mimari notları</summary>

- **Remux ve kapatma:** Kayıtlar geçici `.ts` dosyasından `-c copy -movflags +faststart` ile MP4'e aktarılır (`moov` atomu dosyanın başına taşınır). Durdurma sırasında `CTRL_BREAK_EVENT` gönderilir, yanıt alınamazsa süreç sonlandırma fallback'i çalışır.
- **Kuyruk yapısı:** Yeniden kodlama işleri tek slotlu ayrı bir kuyrukta, hızlı remux işleri yapılandırılabilir eşzamanlılıkta (varsayılan `2`) ayrı bir `RemuxQueue` içinde çalışır.
- **Silme davranışı:** Kurulu ise `send2trash`, değilse Windows yerel Geri Dönüşüm Kutusu çağrısı kullanılır.
- **İsteğe bağlı ağ ve hata ayıklama:** `-http_persistent 0`, otomatik yeniden bağlanma (`-reconnect`), ayrıntılı ffmpeg/LL-HLS debug logu, hata durumunda otomatik remux ve başarısızlıkta ham `.ts` dosyasını saklama seçenekleri bulunur.
- **Arayüz dili:** Masaüstü pencereleri ve tarayıcı eklentisi arayüzü Türkçedir.

</details>

## Lisans ve Sorumluluk Reddi

Bu proje [MIT Lisansı](LICENSE) ile lisanslanmıştır.

StreamCapture; `yt-dlp` ve `ffmpeg`/`ffprobe` araçlarını yerel olarak kullanan bağımsız bir arayüzdür ve herhangi bir yayın platformuyla bağlantılı değildir. Yazılım yalnızca kullanıcının kaydetme hakkına sahip olduğu içeriklerin kişisel ve yasal kullanımı için sunulmaktadır. Uygulamanın kullanımından doğabilecek her türlü sorumluluk kullanıcıya aittir; proje olduğu gibi (*as is*) sağlanır ve herhangi bir garanti verilmez.

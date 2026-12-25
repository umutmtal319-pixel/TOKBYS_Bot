t# TOKBYS Fiş Giriş Otomasyonu — Proje Haritası ve Teknik Rehber

> Kooperatifin kullandığı **https://www.tokbys.com** (TESKOMB Genel Muhasebe) sistemine, Halkbank `PKOPI021` `.txt` raporlarından ve manuel **`TH / KOM`** listelerinden **sıfır hatalı** fiş girişi yapan Windows masaüstü RPA uygulaması.
>
> *(Bu doküman projenin güncel mimarisini, dosya yapısını, kurallarını, test ve yayın komutlarını özetler; yeni bir sohbet veya geliştirme oturumunda projeyi hızla tanımak için referans olarak tutulur.)*

---

## 0. Değişmez Kurallar

1. **TOKEN KORUMA:** `Fiş İşlemleri_files/` içindeki üçüncü parti kütüphaneler (`jquery*.js`, `jquery-ui*`, `facebox.js`, `superfish.js`, `calculator.js`, `hoverIntent.js`, `jlinq*.js`, `shortcuts*.js` vb.) **okunmaz**. Gerekli `Fis.js` bilgisi bu dokümanda tutulur.
2. **Para birimi daima `Decimal`** ile işlenir; `float` kullanılmaz. Sağlama kuruşu kuruşuna yapılır.
3. **KP No ≠ Ortak No.** `0181-KP010195` yalnızca bilgi amaçlıdır; TOKBYS ortak kodu (`000031` gibi) `DetayHesapListesi` üzerinden çözülür.
4. **Şablon KULLANILMAZ.** Satırlar `FisSatir(settings)` ile şablonsuz üretilir; hesap kodları `ayarlar.json` içindedir (**Ayarlar & Hesap Kodları**).
5. **Güvenli Test Modu:** `"Sonunda Otomatik Kaydet"` anahtarı varsayılan **KAPALI** gelir. Kapalıyken bot fişi doldurur ama `Kaydet()` çağırmaz; kontrol ve kaydetme kullanıcıdadır.
6. **Tarayıcıda Fişi Kullanıcı Açar:** Bot tarayıcıyı ana menüde (`Menu.aspx`) açar; **"Fiş İşlemleri"** penceresini kullanıcı kendisi açar (veya açık olana **`Tarayıcıya Bağlan`** ile bağlanır).
7. **Şüphede Kullanıcıya Sor:** İsim/özlük uyuşmazlığı, çoklu eşleşme, yüksek komisyon (`> 1.000 TL`) veya sağlama/toplam farkı olan kayıtlar kullanıcı onayı (`Evet / Hayır`) olmadan işlenmez.

---

## 1. Tarayıcı Akışı ve URL'ler

| Ekran | URL | Not |
|---|---|---|
| Ana Menü (Genel Muhasebe) | `https://www.tokbys.com/Muhasebe/Views/Genel/Menu.aspx` | Kullanıcı giriş yapar ve **"Fiş İşlemleri"** ekranını açar |
| Fiş Ekranı | `https://www.tokbys.com/Muhasebe/Views/Fis/#` | Menüden yeni popup/sekme olarak açılır; bot burada çalışır |
| Fiş AJAX Kökü | `https://www.tokbys.com/Muhasebe/Views/Fis/Default.aspx/<Metot>` | Göreli: `Default.aspx/<Metot>` |

- **Chrome Profili ve Bağlantı:** Chrome `--remote-debugging-port=9222 --user-data-dir=%LOCALAPPDATA%\TOKBYS_Bot\ChromeProfile` ile başlatılır; Playwright `connect_over_cdp("http://127.0.0.1:9222")` ile bağlanır.
- **`Tarayıcıyı Aç` vs `Tarayıcıya Bağlan`:**
  - `Tarayıcıyı Aç`: Chrome'u başlatır ve ana menüde bırakır (popup uyarı çıkarmaz).
  - `Tarayıcıya Bağlan`: `_cdp_yenile()` ile CDP hedef listesini tazeleyip sonradan açılan `Fiş İşlemleri` popup penceresini yakalar (`● Fiş ekranı hazır`).
- **Önemli Not:** Aynı kullanıcıyla hem Firefox hem Chrome'da TOKBYS oturumunun aynı anda açık olması veya bir sekmede DevTools (`F12`) duraklaması TOKBYS sayfalarının donmasına yol açabilir.

---

## 2. Fiş Ekranı (`Fis.js`) Referansı

### 2.1 Global Değişkenler
| Değişken | Anlam |
|---|---|
| `FirmaId`, `FirmaYilId`, `KullaniciId` | Oturum/firma bağlamı (AJAX çağrılarında kullanılır) |
| `FisId` | Ekrandaki fişin kimliği |
| `FisIslemTuru` | `"Yeni"` / `"Guncelleme"` |
| `FisDuzenlenecekMi` | Fişin düzenlemeye açık olup olmadığı |
| `HesapAktarilacakSatirIndex` | Aktif satırın **1-tabanlı** indeksi |

### 2.2 DOM Seçicileri ve Fonksiyonlar
- `#FisAciklamasi`: Fiş açıklaması inputu (içine `GG/AA/YYYY TH.` veya `GG/AA/YYYY KOM.` yazılır)
- `#FisTarih`: Fiş tarihi (bot tarafından değiştirilmez; liste tarihinden farklıysa kullanıcı uyarılır)
- `#FisDetaylari`: Ana fiş tablosu (`tr:eq(0)` başlık, `tr:gt(0)` satırlar)
- `#FTSBorcTop`, `#FTSAlacakTop`, `#FTSBorcBak`, `#FTSAlacakBak`: Alt toplam ve bakiye etiketleri
- `FisSatir(settings)`: Şablonsuz dolu satır `<tr>` HTML'i üretir (`MaskeleriYerlestir`, `FisHareketVar`, `FisEkraniSatirVerileri`, `FisToplamHesaplamalari`)
- `HesapKodBul(kod)` / `Default.aspx/HesapBul`: Hesap planı çözümleme
- `Default.aspx/DetayHesapListesi` (`tip: "4"`): Ortak listesi (`grup` = Üye Müşteri No, `aciklama` = Ad Soyad, `kod` = Ortak Kodu)
- `Default.aspx/DetayHesapBulTus`: Koda göre doğrudan detay hesap arama (banka detay kodu dahil)
- `DetayHesapSec(id, {ID, KOD, ACIKLAMA, TIP})`: Aktif satıra detay hesap atar
- `Kaydet()` & `« Önceki Fiş` (`#MDConfirmAlan` / `#MDConfirmTable td[rel='MDConfirmTamam'] input.bt`): Parçalı kayıt ve otomatik kayıt akışı

---

## 3. Uygulama Özellikleri (Güncel Durum)

### 3.1 Arayüz ve Kullanılabilirlik (`app.py`)
- **Kurumsal Çift Tema:** Varsayılan beyaz/porselen tema + Ayarlar'dan `Açık (Beyaz)` / `Koyu (Siyah)` / `Otomatik (Sistem)` seçimi.
- **Tek Tıkla Seçim Kutuları (`☐` / `☑`):** Tablo solundaki kutucuğa tıklayarak `Ctrl`/`Shift` gerekmeden çoklu seçim; başlık kutusuyla tümünü seç/bırak.
- **Tabloda Kişi Bulma (`Bul`):** `Kayıtlar` başlığındaki arama kutusundan isim/müşteri no/ortak kodu/tutar ile satıra zıplar (`Enter` sonraki eşleşmeye geçer; onay kutularını bozmaz).
- **Kalıcı Hafıza & `Ctrl+Z`:** Son ekran durumu `son_oturum.json`'da saklanır; `Listeyi Temizle` yapılırsa `_temizlik_no` koruması sayesinde eski pencereler temizlenen listeyi geri getirmez. Silme/temizleme işlemleri `Ctrl+Z` ile geri alınabilir.
- **Bildirimler & Ses:** Sağ alt köşede otomatik kapanan toast bildirimleri + `assets/bildirim.mp3` ses efekti (Windows MCI ile arka planda çalar). Hata mesajları `kullanici_dostu_hata()` ile sade Türkçeye çevrilir; teknik detaylar katlanabilir **Olay Günlüğü**'ne yazılır.

### 3.2 Halkbank `PKOPI021` Raporu & Çoklu Dekont (`parser.py`, `app.py`)
- **Dosya Biçimi:** Sabit genişlikli metin (`cp1254` / `utf-8-sig`):
  ```text
  İŞLEM TAR. ÜYE MÜŞT   MÜŞTERİ SOYAD / AD / ÜNVAN   ÜYE HESAP NO     KULLANDIRIM TUTARI   TAHSİLAT TUTARI  TXN.  EKSTRE AÇIKLAMASI
  2026-10-05 05061606                     ERDAL ALP  0181-KP011785                0.00          9,166.66 KPGK  181 KP011785 5061606 ERDAL ALP KOOPERATİ
  ADIYAMAN ŞB.          ŞUBE TOPLAMI :     1,060,000.00      1,089,644.63      29,644.63 ALACAK
  ```
- **Sütun Kuralları:**
  - `islem_tarihi`: 1. sütun `YYYY-AA-GG` → `GG.AA.YYYY` formatına çevrilir.
  - `uye_must_no`: 2. sütun (orijinal sıfırlı hali korunur, ör. `05061606`).
  - `ad_soyad`: 3. sütun 10 karakterde kesik olduğu için tam ad **EKSTRE AÇIKLAMASI** içinden (`şube + KP + müşteri no` sonrası) alınır; sondaki kesik `KOOPERATİF` ekleri (`KO`, `KOO`…`KOOPERATİ`) temizlenir.
  - `tutar` & `txn`: `KPGK`, `KPKO` işlenir; `KPAK` (`0,00 TL`) `ATLANDI` sayılır. `YYYY-MM-DD TARIHLI TOPLAM` gibi ara toplam satırları hata vermeden atlanır.
- **Çok Günlü Tek `.txt` Gün Seçici:** Dosya içinde 2+ farklı gün varsa **`Rapor Günlerini Seç`** penceresi açılır; kullanıcı istediği günleri seçip yükler (`rapor_gun_filtrele`).
- **Çoklu Dekont Modu (`ayarlar.coklu_dekont_modu`):**
  - Açıkken art arda `.txt` yüklemelerinde tablo sıfırlanmaz, yeni satırlar altına eklenir (`rapor_birlestir`, sıra çakışmasız `max(sira) + 1`).
  - Birden fazla işlem günü varsa **`en_kucuk_tarih_sec`** kronolojik olarak `(yıl, ay, gün)` en eski tarihi fiş açıklamasına yazar.
- **Esnek Sağlama Onayı:** Eksik/parça kopyalanmış `.txt` raporlarında sağlama hatası veya toplam farkı çıkarsa işlem kilitlenmez; **`Evet / Hayır`** onayıyla devam edilebilir.

### 3.3 Tahsilat (TH) ve Komisyon (KOM) Fiş Yazma Mantığı (`browser.py`)

#### A) Tahsilat (TH) Akışı (`TahsilatMotoru`, şablonsuz)
1. **Ön Kontrol:** Açık fiş `"Yeni"` ve düzenlenebilir modda olmalı, içinde dolu satır bulunmamalı.
2. **Başlık & Hesap Çözümü:** `#FisAciklamasi`'na `GG/AA/YYYY TH.` yazılır; `th_borc` (`911.01`) ve `th_alacak` (`910.01`) `HesapKodBul` / `Default.aspx/HesapBul` ile bir kez çözülür; boş DOM satırları silinir.
3. **Satır Üretimi (Her Üye İçin 2 Satır):**
   - `911.01` (`th_borc`), açıklama `TH.`, Detay = üyenin ortak bilgisi, **Borç = tutar**, Alacak = `0,00`
   - `910.01` (`th_alacak`), açıklama `TH.`, Detay = üyenin ortak bilgisi, Borç = `0,00`, **Alacak = tutar**
   - Her satır `FisSatir(settings)` ile eklenip DOM'dan geri okunarak doğrulanır; uyuşmazlıkta bot durur.
4. **Sağlama & Kayıt:** `#FTSBorcBak = #FTSAlacakBak = "0,00"` ve toplamların listedekiyle eşitliği doğrulanır. `parca_kisi > 0` ise her N kişide `Kaydet()` + `« Önceki Fiş` ile parçalı devam eder. Sonda `"Sonunda Otomatik Kaydet"` açıksa `Kaydet()` çağrılır.

#### B) Komisyon (KOM) Akışı (`KomisyonMotoru`, şablonsuz)
1. **Başlık & Hesap Çözümü:** `#FisAciklamasi`'na `GG/AA/YYYY KOM.` yazılır; `kom_banka` (`102.01.002`) ve `kom_gelir` (`600.01`) çözülür; boş DOM satırları silinir.
2. **1. Satır (Banka Satırı):** `102.01.002` (`kom_banka`), açıklama `KOM.`, Borç = `0,00`, Alacak = `0,00`; Detay Hesap `kom_banka_detay` (`4`, `tip 5` → `004 MEVDUAT HE...`) seçilir.
3. **Üye Satırları (Her Üye İçin 1 Satır):** `600.01` (`kom_gelir`), açıklama `KOM.`, Detay = üyenin ortak bilgisi, Borç = `0,00`, **Alacak = komisyon tutarı** (her satır geri okunarak doğrulanır).
4. **Dengeleme & Sağlama:** Bitişte 1. sayfaya dönülüp 1. satıra `FisBakiyesiniIslemSatirinaAktar()` ile tüm komisyon toplamı **Borç** olarak aktarılır; bakiye `0,00`, toplam ve satır sayıları (1 banka + N gelir) doğrulanır.

### 3.4 Elle Liste Gir (`TH / KOM`) (`app.py`)
- Sol menüden açılan **`Elle Liste Gir (TH / KOM)`** penceresinde **İşlem Türü** (`Komisyon (KOM)` veya `Tahsilat (TH)`) seçilebilir.
- **Hızlı Numpad Akışı:** `Ortak Kodu / Müşteri No` → `Enter` (canlı isim önizleme) → `Tutar` → `Enter`.
- **Toplu Yapıştır:** `Kod:Tutar`, `Kod Tutar` veya `Kod;Tutar` satırları **`📥 Listeye Ekle`** ile eklenir; altta **`✔ Listeyi Ana Ekrana Aktar`** butonu her zaman sabit görünür.
- **Güvenlik Kalkanları:** Taslak kaydı (`son_komisyon_taslak.json`, işlem türü korumalı), `Kağıt Dip Toplamı` fark hesabı, `> 25.000 TL` aşırı tutar kontrolü, `> 1.000 TL` yüksek komisyon uyarısı (yalnızca `KOM` girişinde) ve mükerrer kod uyarısı.

### 3.5 Çift Kilitli Ortak Çözücü (`browser.py`)
1. `ortak_kodu` varsa `DetayHesapListesi(kod=...)` ile doğrudan doğrular.
2. Yoksa `ortak_eslesme.json` içindeki kalıcı manuel seçimi kontrol eder.
3. Ardından **1. Kilit (`grup` = Müşteri No)** → **2. Kilit (`aciklama` = Ad Soyad)**.
4. `ÇOKLU` / `KONTROL ET` kayıtlara tablodan **çift tık** yapıldığında **`Ortak Seç`** penceresi açılır (çift tıkla veya **`Seçili Ortağı Onayla`** ile onaylanır, `ortak_eslesme.json`'a kaydedilir).

### 3.6 Oto-Güncelleme (`updater.py`)
- Başlangıçta `SURUM_URL` (`raw.githubusercontent.com/.../version.json`) üzerinden, hata durumunda `GITHUB_RELEASES_API` yedeğinden kontrol eder.
- Kullanıcı **`Yardım & Güncelleme → 🔄 Güncelleme Denetle`**'ye tıkladığında `api_tercih=True` ile doğrudan GitHub Releases API sorgulanarak CDN önbelleği beklenmez.
- `.zip` paketini `_guncelleme_tmp` içine çıkarır, `KORUNAN_VERILER` (`ayarlar.json`, `son_oturum.json`, `son_komisyon_taslak.json`, `ortak_eslesme.json`, `tokbys_profil`) dosyalarını korur ve `guncelle.bat` ile sessizce günceller.

---

## 4. Dosya Yapısı

| Dosya / Klasör | Görev |
|---|---|
| `app.py` | CustomTkinter ana arayüzü, olay döngüsü, Elle Liste (`TH/KOM`), Ortak Seç, Ayarlar ve bildirim/ses sistemi |
| `browser.py` | Chrome CDP bağlantısı (`_cdp_yenile`), Ortak Çözücü (`EslesmeKaydi`), `TahsilatMotoru`, `KomisyonMotoru`, `TarayiciIscisi` |
| `parser.py` | Halkbank `PKOPI021` `.txt`, Excel/CSV/manuel okuyucu, çoklu dekont ve gün filtreleme yardımcıları |
| `ayarlar.py` | Kooperatife özel hesap kodları, tema, komisyon uyarı limiti, çoklu dekont modu yönetimi (`ayarlar.json`) |
| `updater.py` | GitHub auto-updater, SSL yedekleme, ZIP çıkarıcı ve `guncelle.bat` üreticisi |
| `yayinla.py` / `yayinla.bat` | Sürüm artırma, `derle.bat` çalıştırma, ZIP paketleme, GitHub Release yükleme ve `version.json` güncelleme |
| `derle.bat` | PyInstaller `--onedir` derleme betiği (`dist\TOKBYS_Bot\TOKBYS_Bot.exe`) |
| `TOKBYS_Baslat.vbs` | Konsolsuz kaynak koddan başlatıcı |
| `assets/` | `tokbys_icon.ico`, `tokbys_logo.png`, `tokbys_logo_256.png`, `bildirim.mp3` |
| `sahte_fis.py` | Testlerde kullanılan sahte TOKBYS fiş sayfası |
| `test_parser.py`, `test_th.py`, `test_kom.py`, `test_updater.py` | Birim test takımı |
| `06.10.2026 SB0181PKOPI021001...txt` | `test_parser.py` (`TestOrnekDosya`) örnek test raporu |
| `Fiş İşlemleri.html` / `Fiş İşlemleri_files/` | Çevrimdışı TOKBYS Fiş ekranı referans kopyası |
| `requirements.txt` | `playwright`, `openpyxl`, `customtkinter`, `certifi` |

---

## 5. Geliştirme, Test ve Yayın Komutları

- **Python Yolu (Windows):** `py` (veya `C:\Users\vedat\AppData\Local\Python\bin\python.exe`)
- **Tüm Birim Testlerini Çalıştırma:**
  ```powershell
  py -m unittest test_updater test_kom test_th test_parser -v
  ```
- **Tek Tıkla `.exe` Derleme (`dist\TOKBYS_Bot\TOKBYS_Bot.exe`):**
  ```powershell
  .\derle.bat --nopause
  ```
- **Yeni Sürüm Derleme ve GitHub'a Yayınlama:**
  *(Yerel `.github_token` dosyasını kullanır; `updater.py` ve `version.json` otomatik güncellenir.)*
  ```powershell
  py yayinla.py <yeni_surum> -y --notlar "Sürüm notları"
  ```

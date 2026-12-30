"""
TOKBYS tarayıcı yönetimi (Playwright + Chrome CDP).

- Chrome'u --remote-debugging-port=9222 ile (ayrı profil) başlatır veya açık olana bağlanır.
- Tarayıcıda ana menüde kalır; kullanıcının açtığı "Fiş İşlemleri" penceresini (Views/Fis/) yakalar.
- Çift kilitli Ortak No çözücü: Default.aspx/DetayHesapListesi (tip "4")
    1. kilit: grup = üye müşteri no (sıfırlı, sonra sıfırsız)
    2. kilit: aciklama = ad soyad
  Komisyonda kağıttan girilen Ortak Kodu, kod filtresiyle doğrulanır.
- TarayiciIscisi: Tüm Playwright çağrılarını tek bir arka plan thread'inde yürütür
  (Playwright sync API thread-safe değildir; Tkinter ana thread'de kalır).

Faz 1'de TOKBYS üzerinde hiçbir veri DEĞİŞTİRİLMEZ; yalnızca okuma sorguları yapılır.
"""
from __future__ import annotations

import html
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlparse

from ayarlar import Ayarlar, _uygulama_dizini, hesap_rakamlari
from parser import Kayit, en_kucuk_tarih_sec, isim_uyumlu, normalize_ad, tl, tr_upper

# ---------------------------------------------------------------------------
# Sabitler
# ---------------------------------------------------------------------------

CDP_PORT = 9222
# 'localhost' bazı sistemlerde ::1'e çözülür, Chrome ise 127.0.0.1'i dinler.
CDP_URL = f"http://127.0.0.1:{CDP_PORT}"
MENU_URL = "https://www.tokbys.com/Muhasebe/Views/Genel/Menu.aspx"
FIS_YOL_PARCA = "/muhasebe/views/fis/"


def kalici_profil_dizini() -> Path:
    """
    Kullanıcının TC ve şifresinin kayıtlı olduğu sabit sistem profili dizini.
    EXE nerede olursa olsun (Desktop, dist, usb vs.) hep aynı kalıcı konumu kullanır.
    """
    yerel_app = os.environ.get("LOCALAPPDATA")
    if yerel_app:
        ana_yol = Path(yerel_app) / "TOKBYS_Bot" / "ChromeProfile"
    else:
        ana_yol = Path.home() / ".tokbys_bot" / "ChromeProfile"

    # Eğer çalışma dizininde önceden oluşmuş tokbys_profil varsa ve ana yolda yoksa senkronize et
    eski_yol = _uygulama_dizini() / "tokbys_profil"
    if eski_yol.is_dir() and not (ana_yol / "Default").is_dir():
        try:
            shutil.copytree(str(eski_yol), str(ana_yol), dirs_exist_ok=True)
        except Exception:
            pass

    try:
        ana_yol.mkdir(parents=True, exist_ok=True)
        return ana_yol
    except (PermissionError, OSError):
        yedek_yol = _uygulama_dizini() / "tokbys_profil"
        try:
            yedek_yol.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        return yedek_yol


PROFIL_DIZINI = kalici_profil_dizini()
ESLESME_DOSYASI = _uygulama_dizini() / "ortak_eslesme.json"
ORTAK_TIP = "4"
SAYFALAMA = 50

DURUM_BULUNDU = "BULUNDU"
DURUM_COKLU = "ÇOKLU"
DURUM_KONTROL = "KONTROL ET"
DURUM_BULUNAMADI = "BULUNAMADI"
DURUM_HATA = "HATA"

TARAYICI_KAPALI_MESAJI = (
    "Tarayıcı penceresi kapalı görünüyor. Lütfen tekrar "
    "'Tarayıcıyı Aç' veya 'Tarayıcıya Bağlan' butonuna basın."
)
FIS_ACIK_DEGIL_MESAJI = (
    "Fiş İşlemleri ekranı açık değil. Lütfen tarayıcıda TOKBYS ana menüsünden "
    "'Fiş İşlemleri' ekranını açıp tekrar deneyin."
)


def _tarayici_sayfa_hatasi_mi(hata: BaseException) -> bool:
    """Sekme/fiş yenilenmesi veya eski sayfa referansından kaynaklanan geçici hataları tanır."""
    ad = type(hata).__name__.lower()
    metin = str(hata).lower()
    if "targetclosed" in ad:
        return True
    anahtarlar = (
        "target page, context or browser has been closed",
        "execution context was destroyed",
        "frame was detached",
        "page has been closed",
        "context has been closed",
        "cannot find context",
        "most likely because of a navigation",
    )
    return any(k in metin for k in anahtarlar)


class TarayiciHatasi(Exception):
    pass


class GirisGerekli(TarayiciHatasi):
    pass


# ---------------------------------------------------------------------------
# Veri yapıları
# ---------------------------------------------------------------------------

@dataclass
class DetayHesap:
    ID: str
    KOD: str
    ACIKLAMA: str
    TIP: str = ORTAK_TIP
    hucreler: list[str] = field(default_factory=list)

    def js_nesnesi(self) -> dict:
        """DetayHesapSec(id, {...}) için nesne (Faz 2)."""
        return {"ID": self.ID, "KOD": self.KOD, "ACIKLAMA": self.ACIKLAMA, "TIP": int(self.TIP or 4)}


@dataclass
class OrtakSonucu:
    durum: str
    kilit: str = ""
    secilen: DetayHesap | None = None
    adaylar: list[DetayHesap] = field(default_factory=list)
    mesaj: str = ""

    @property
    def tamam(self) -> bool:
        return self.durum == DURUM_BULUNDU and self.secilen is not None


# ---------------------------------------------------------------------------
# DetayHesapListesi HTML çözücü (saf fonksiyon - test edilebilir)
# ---------------------------------------------------------------------------

_DHS_RE = re.compile(r"DetayHesapSec\(\s*['\"]?(?P<id>[^'\",)]*)['\"]?\s*,\s*\{(?P<obj>.*?)\}\s*\)", re.S)
_KV_RE = re.compile(r"(\w+)\s*:\s*(?:'((?:[^'\\]|\\.)*)'|\"((?:[^\"\\]|\\.)*)\"|([^,}\s]+))")
_TD_RE = re.compile(r"<td\b[^>]*>(.*?)</td>", re.S | re.I)


def _temiz_metin(parca: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", parca))).strip()


def detay_hesap_html_coz(metin: str) -> list[DetayHesap]:
    if not metin:
        return []
    ms = metin.lstrip()
    if ms.startswith("{"):
        try:
            veri = json.loads(ms)
            if isinstance(veri, dict) and isinstance(veri.get("d"), str):
                metin = veri["d"]
        except ValueError:
            pass

    sonuc: list[DetayHesap] = []
    gorulen: set[str] = set()
    parcalar = re.split(r"(?i)<tr\b", metin)
    if len(parcalar) == 1:
        parcalar = ["", metin]
    for parca in parcalar[1:]:
        parca = parca.split("</tr>")[0] if "</tr>" in parca else parca
        cozulmus = html.unescape(parca)
        m = _DHS_RE.search(cozulmus)
        if not m:
            continue
        alanlar = {}
        for k, v1, v2, v3 in _KV_RE.findall(m["obj"]):
            deger = v1 or v2 or v3
            alanlar[k.upper()] = deger.replace("\\'", "'").replace('\\"', '"')
        dh = DetayHesap(
            ID=alanlar.get("ID") or m["id"],
            KOD=alanlar.get("KOD", ""),
            ACIKLAMA=alanlar.get("ACIKLAMA", ""),
            TIP=alanlar.get("TIP", ORTAK_TIP),
            hucreler=[_temiz_metin(td) for td in _TD_RE.findall(parca)],
        )
        if dh.ID in gorulen:
            continue
        gorulen.add(dh.ID)
        sonuc.append(dh)
    return sonuc


def grup_tam_eslesir(dh: DetayHesap, must_no: str) -> bool:
    """Satır hücrelerinden biri (Grubu/Özlük No) müşteri numarasına sıfırlardan bağımsız tam eşit mi?"""
    hedef = must_no.lstrip("0")
    for h in dh.hucreler:
        h = h.strip()
        if h.isdigit() and h.lstrip("0") == hedef and h != dh.KOD:
            return True
    return False


def baska_ozluk_var(dh: DetayHesap, must_no: str) -> str:
    """İsimle bulunan kaydın başka bir özlük/müşteri numarası taşıyıp taşımadığı."""
    hedef = must_no.lstrip("0")
    for h in dh.hucreler:
        h = h.strip()
        if h.isdigit() and len(h) >= 7 and h != dh.KOD and h.lstrip("0") != hedef:
            return h
    return ""


def isim_kod_dogrula(
    kayit: Kayit,
    dh: DetayHesap | None,
    manuel_onayli: bool = False,
) -> str | None:
    """
    8 haneli kod / ortak kodu ile dönen TOKBYS kaydının adını Türkçe karakterlere
    toleranslı biçimde doğrular. Sorun varsa açıklayıcı hata mesajı, uygunsa None döner.
    """
    if dh is None or not dh.ID or not dh.KOD:
        return "Ortak eşleşmesi eksik"
    if manuel_onayli:
        return None
    if kayit.ad_soyad and dh.ACIKLAMA and not isim_uyumlu(kayit.ad_soyad, dh.ACIKLAMA):
        return (
            f"İSİM/KOD UYUŞMAZLIĞI — Beklenen: {kayit.ad_soyad} | "
            f"TOKBYS'de Bulunan: {dh.ACIKLAMA}"
        )
    return None


def isim_arama_varyantlari(ad: str) -> list[str]:
    ad = re.sub(r"\s+", " ", ad).strip()
    v = [ad] if ad else []
    p = ad.split()
    if len(p) >= 3 and len(p[-1]) <= 3:      # kesik soyad: 'HÜSEYİN FERHAT KA'
        v.append(" ".join(p[:-1]))
    return list(dict.fromkeys(v))


# ---------------------------------------------------------------------------
# Kalıcı manuel eşleşme kaydı
# ---------------------------------------------------------------------------

class EslesmeKaydi:
    """Kullanıcının ÇOKLU/KONTROL ET kayıtlarda yaptığı seçimleri saklar (firma bazında)."""

    def __init__(self, yol: Path = ESLESME_DOSYASI):
        self.yol = yol
        self._kilit = threading.Lock()

    def _oku(self) -> dict:
        if not self.yol.exists():
            return {}
        try:
            return json.loads(self.yol.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            return {}

    def al(self, firma_id, must_no: str) -> DetayHesap | None:
        if not must_no:
            return None
        with self._kilit:
            v = self._oku().get(f"{firma_id}:{must_no.lstrip('0')}")
        if not v:
            return None
        return DetayHesap(ID=v["ID"], KOD=v["KOD"], ACIKLAMA=v["ACIKLAMA"], TIP=str(v.get("TIP", ORTAK_TIP)))

    def kaydet(self, firma_id, must_no: str, ad_soyad: str, dh: DetayHesap) -> None:
        if not must_no:
            return
        with self._kilit:
            veri = self._oku()
            veri[f"{firma_id}:{must_no.lstrip('0')}"] = {
                "ID": dh.ID, "KOD": dh.KOD, "ACIKLAMA": dh.ACIKLAMA, "TIP": dh.TIP,
                "must_no": must_no.lstrip("0"),
                "rapor_adi": ad_soyad, "kayit_zamani": datetime.now().isoformat(timespec="seconds"),
            }
            self.yol.write_text(json.dumps(veri, ensure_ascii=False, indent=2), encoding="utf-8")

    def onbellek_kaydet(self, firma_id, dh: DetayHesap, must_no: str = "", firma_yil_id=None) -> None:
        """Bulunan ortağı (FirmaId + FirmaYilId + KOD / müşteri no ile) anlık isim önizleme önbelleğine yazar."""
        if not dh or not dh.KOD:
            return
        kod_s = dh.KOD.lstrip("0") or "0"
        fk = str(firma_id or "")
        yk = str(firma_yil_id or "")
        with self._kilit:
            veri = self._oku()
            kayit_degeri = {
                "ID": dh.ID, "KOD": dh.KOD, "ACIKLAMA": dh.ACIKLAMA, "TIP": dh.TIP,
                "must_no": (must_no or "").lstrip("0"),
                "firma_yil_id": yk,
                "kayit_zamani": datetime.now().isoformat(timespec="seconds"),
            }
            if yk:
                veri[f"KOD:{fk}:{yk}:{kod_s}"] = kayit_degeri
                if must_no:
                    veri[f"MUST:{fk}:{yk}:{must_no.lstrip('0') or '0'}"] = kayit_degeri
            else:
                veri[f"KOD:{fk}:{kod_s}"] = kayit_degeri
                if must_no:
                    veri[f"MUST:{fk}:{must_no.lstrip('0') or '0'}"] = kayit_degeri
            try:
                self.yol.write_text(json.dumps(veri, ensure_ascii=False, indent=2), encoding="utf-8")
            except OSError:
                pass

    def onbellek_al(self, kod_veya_must: str, firma_id=None, firma_yil_id=None) -> DetayHesap | None:
        """Ortak Kodu (4/6 hane) veya Müşteri No ile ortak_eslesme.json önbelleğinden anında ortak döner."""
        ham = re.sub(r"\D", "", (kod_veya_must or "").strip())
        if not ham:
            return None
        sifirsiz = ham.lstrip("0") or "0"
        fk = str(firma_id or "")
        yk = str(firma_yil_id or "")
        with self._kilit:
            veri = self._oku()

        def _uygun_yil(v: dict) -> bool:
            if not yk:
                return True
            kayitli_yil = str(v.get("firma_yil_id") or "")
            return (not kayitli_yil) or (kayitli_yil == yk)

        anahtarlar = []
        if yk:
            anahtarlar.extend([f"KOD:{fk}:{yk}:{sifirsiz}", f"MUST:{fk}:{yk}:{sifirsiz}"])
        anahtarlar.extend([
            f"KOD:{fk}:{sifirsiz}", f"MUST:{fk}:{sifirsiz}", f"{fk}:{sifirsiz}",
            f"KOD::{sifirsiz}", f"MUST::{sifirsiz}",
        ])
        for anahtar in anahtarlar:
            v = veri.get(anahtar)
            if isinstance(v, dict) and v.get("ID") and v.get("KOD") and _uygun_yil(v):
                return DetayHesap(ID=str(v["ID"]), KOD=str(v["KOD"]),
                                  ACIKLAMA=str(v.get("ACIKLAMA", "")), TIP=str(v.get("TIP", ORTAK_TIP)))
        for k, v in veri.items():
            if not isinstance(v, dict) or not v.get("ID") or not v.get("KOD") or not _uygun_yil(v):
                continue
            if fk and ":" in k and not k.startswith((f"{fk}:", f"KOD:{fk}:", f"MUST:{fk}:", "KOD::", "MUST::")):
                continue
            v_kod = str(v.get("KOD", "")).lstrip("0") or "0"
            v_must = str(v.get("must_no", "")).lstrip("0")
            if v_kod == sifirsiz or (v_must and v_must == sifirsiz):
                return DetayHesap(ID=str(v["ID"]), KOD=str(v["KOD"]),
                                  ACIKLAMA=str(v.get("ACIKLAMA", "")), TIP=str(v.get("TIP", ORTAK_TIP)))
        return None


# ---------------------------------------------------------------------------
# Chrome başlatma
# ---------------------------------------------------------------------------

def chrome_yolu_bul() -> str | None:
    adaylar = []
    for kok in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"), os.environ.get("LOCALAPPDATA")):
        if kok:
            adaylar.append(Path(kok) / "Google" / "Chrome" / "Application" / "chrome.exe")
    try:
        import winreg
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe") as k:
                    adaylar.insert(0, Path(winreg.QueryValue(k, None)))
            except OSError:
                pass
    except ImportError:
        pass
    for a in adaylar:
        if a and a.exists():
            return str(a)
    return shutil.which("chrome") or shutil.which("chrome.exe")


def cdp_bilgisi() -> dict | None:
    try:
        with urllib.request.urlopen(f"{CDP_URL}/json/version", timeout=1.5) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def cdp_hedefler() -> list[dict]:
    try:
        with urllib.request.urlopen(f"{CDP_URL}/json/list", timeout=1.5) as r:
            veri = json.loads(r.read().decode("utf-8"))
            return veri if isinstance(veri, list) else []
    except Exception:
        return []


def chrome_baslat(bekleme_sn: float = 20) -> dict:
    yol = chrome_yolu_bul()
    if not yol:
        raise TarayiciHatasi("Google Chrome bulunamadı. Lütfen Chrome'u kurun.")
    PROFIL_DIZINI.mkdir(parents=True, exist_ok=True)
    bayraklar = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(
        [yol, f"--remote-debugging-port={CDP_PORT}", f"--user-data-dir={PROFIL_DIZINI}",
         "--no-first-run", "--no-default-browser-check", "--disable-background-mode", MENU_URL],
        creationflags=bayraklar, close_fds=True,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    bitis = time.time() + bekleme_sn
    while time.time() < bitis:
        bilgi = cdp_bilgisi()
        if bilgi:
            return bilgi
        time.sleep(0.5)
    raise TarayiciHatasi(
        f"Chrome başlatıldı ama {CDP_PORT} portu açılmadı. Aynı profille açık bir Chrome varsa kapatıp tekrar deneyin.")


def _yol(url: str) -> str:
    try:
        return urlparse(url).path.lower()
    except ValueError:
        return ""


# ---------------------------------------------------------------------------
# TOKBYS tarayıcı
# ---------------------------------------------------------------------------

_JS_HAZIR = """() => typeof FirmaId !== 'undefined' && typeof FirmaYilId !== 'undefined'
                && typeof jQuery !== 'undefined' && jQuery('#FisDetaylari').length > 0"""

_JS_BAGLAM = """() => ({
    FirmaId: typeof FirmaId !== 'undefined' ? FirmaId : null,
    FirmaYilId: typeof FirmaYilId !== 'undefined' ? FirmaYilId : null,
    KullaniciId: typeof KullaniciId !== 'undefined' ? KullaniciId : null,
    FisId: typeof FisId !== 'undefined' ? FisId : null,
    FisIslemTuru: typeof FisIslemTuru !== 'undefined' ? FisIslemTuru : null,
    FisTarih: (document.getElementById('FisTarih') || {}).value || '',
    HesapAktarilacakSatirIndex: typeof HesapAktarilacakSatirIndex !== 'undefined' ? HesapAktarilacakSatirIndex : null,
    url: location.href
})"""

_JS_DETAY_HESAP_LISTESI = """(a) => new Promise((resolve, reject) => {
    var veri = { firmaId: FirmaId, firmaYilId: FirmaYilId, kod: a.kod, aciklama: a.aciklama,
                 grup: a.grup, tip: a.tip, sayfa: 1, sayfalamaAdeti: a.sayfalama };
    var govde = (jQuery.toJSON ? jQuery.toJSON(veri) : JSON.stringify(veri));
    jQuery.ajax({
        type: "post", url: "Default.aspx/DetayHesapListesi",
        contentType: "application/json; charset=utf8;", data: govde, dataType: "html",
        success: function (m) { resolve(m); },
        error: function (x) { reject(new Error("DetayHesapListesi HTTP " + (x ? x.status : "?"))); }
    });
})"""


class TokbysTarayici:
    def __init__(self, log=print, eslesme_kaydi: EslesmeKaydi | None = None):
        self.log = log
        self.eslesme_kaydi = eslesme_kaydi or EslesmeKaydi()
        self._pw = None
        self.browser = None
        self._context = None
        self.fis_page = None
        self.baglam: dict = {}
        self._bellek: dict[object, OrtakSonucu] = {}
        self._son_firma_yil: tuple[str, str] | None = None
        self.dialoglar: list[str] = []
        self._dinlenen: set[int] = set()

    # ---- bağlantı -------------------------------------------------------
    def bagli_mi(self) -> bool:
        try:
            if self.browser is not None:
                if not self.browser.is_connected():
                    return False
                return any(not p.is_closed() for c in self.browser.contexts for p in c.pages)
            if self._context is not None:
                return any(not p.is_closed() for p in self._context.pages)
            return False
        except Exception:
            return False

    def _contexts(self) -> list:
        try:
            if self.browser is not None and self.browser.is_connected():
                return list(self.browser.contexts)
        except Exception:
            pass
        if self._context is not None:
            try:
                _ = self._context.pages
                return [self._context]
            except Exception:
                return []
        return []

    def baglanti_canli_tut(self) -> bool:
        """
        Ana tarayıcı bağlantısı açıksa True döner.
        Bağlantı koptuysa ancak Chrome hata ayıklama portu hâlâ açıksa sessizce yeniden bağlanır.
        Yalnızca tarayıcı gerçekten kapalıysa False döner.
        """
        if self.bagli_mi():
            return True
        if self._pw is not None and cdp_bilgisi() is not None:
            try:
                self.browser = self._pw.chromium.connect_over_cdp(CDP_URL)
                self._context = self.browser.contexts[0] if self.browser.contexts else None
                self.fis_page = None
                return self.bagli_mi()
            except Exception:
                return False
        return False

    @staticmethod
    def _sayfa_canli_mi(p) -> bool:
        if p is None:
            return False
        try:
            if p.is_closed():
                return False
            _ = p.url
            p.evaluate("() => document.readyState")
            return True
        except Exception:
            return False

    def _cdp_yenile(self) -> bool:
        """CDP bağlantısını tazeleyerek yeni açılan popup/sekmelerin algılanmasını sağlar."""
        if self._pw is None or self.browser is None or cdp_bilgisi() is None:
            return False
        try:
            self.browser.close()
        except Exception:
            pass
        try:
            self.browser = self._pw.chromium.connect_over_cdp(CDP_URL)
            self._context = self.browser.contexts[0] if self.browser.contexts else None
            self.fis_page = None
            return self.bagli_mi()
        except Exception:
            return False

    def tarayici_ac(self) -> str:
        """
        Chrome'u Playwright CDP'ye bağlamadan yalnızca açar / öne getirir.
        Eski veya takılmış CDP bağlantısını sıfırlar; böylece tarayıcı kapatılıp tekrar
        açıldığında 'zaten bağlı' hatası vermez ve Fiş İşlemleri açılana kadar temiz kalır.
        """
        self.kapat()
        bilgi = cdp_bilgisi()
        if bilgi:
            hedefler = cdp_hedefler()
            tokbys_sekme = next(
                (
                    h for h in hedefler
                    if h.get("type") == "page" and "tokbys.com" in (h.get("url") or "").lower()
                ),
                None,
            )
            if tokbys_sekme and tokbys_sekme.get("id"):
                try:
                    urllib.request.urlopen(f"{CDP_URL}/json/activate/{tokbys_sekme['id']}", timeout=1.5).close()
                    return "açık TOKBYS sekmesi öne getirildi"
                except Exception:
                    pass
            # Chrome arka planda açık ama TOKBYS sekmesi yoksa yeni pencere/sekme aç
            chrome_baslat()
            return "yeni TOKBYS penceresi açıldı"

        self.log(f"Kayıtlı oturum profiliyle Chrome başlatılıyor ({PROFIL_DIZINI.name})...")
        yeni_bilgi = chrome_baslat()
        return yeni_bilgi.get("Browser", "Chrome") if isinstance(yeni_bilgi, dict) else "Chrome"

    def baglan(self, yenile: bool = False) -> str:
        if self.bagli_mi():
            if yenile:
                self._cdp_yenile()
            return "zaten bağlı"
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as e:
            raise TarayiciHatasi(
                "Playwright kurulu değil: py -m pip install playwright"
            ) from e
        if self._pw is None:
            self._pw = sync_playwright().start()

        bilgi = cdp_bilgisi()
        if not bilgi:
            self.log(f"Kayıtlı oturum profiliyle Chrome başlatılıyor ({PROFIL_DIZINI.name})...")
            try:
                bilgi = chrome_baslat()
            except Exception as e_baslat:
                # Yedek başlatma: launch_persistent_context (otomasyon bayraksız)
                yol = chrome_yolu_bul()
                kwargs = dict(
                    user_data_dir=str(PROFIL_DIZINI),
                    headless=False,
                    args=[f"--remote-debugging-port={CDP_PORT}", "--no-first-run", "--no-default-browser-check"],
                    ignore_default_args=["--enable-automation"],
                )
                if yol:
                    kwargs["executable_path"] = yol
                try:
                    ctx = self._pw.chromium.launch_persistent_context(**kwargs)
                    self._context = ctx
                    self.browser = getattr(ctx, "browser", None)
                    self.fis_page = None
                    try:
                        ilksayfa = ctx.pages[0] if ctx.pages else ctx.new_page()
                        if "tokbys.com" not in (ilksayfa.url or "").lower():
                            ilksayfa.goto(MENU_URL, wait_until="domcontentloaded")
                    except Exception:
                        pass
                    return "Chrome (Kayıtlı Profil)"
                except Exception:
                    raise e_baslat

        self.browser = self._pw.chromium.connect_over_cdp(CDP_URL)
        self._context = self.browser.contexts[0] if self.browser.contexts else None
        self.fis_page = None
        return bilgi.get("Browser", "Chrome") if isinstance(bilgi, dict) else "Chrome"

    def kapat(self) -> None:
        """Yalnızca CDP bağlantısını bırakır; Chrome ve TOKBYS oturumu açık kalır."""
        try:
            if self.browser is not None:
                self.browser.close()
        except Exception:
            pass
        try:
            if self._pw is not None:
                self._pw.stop()
        except Exception:
            pass
        self._context = self.browser = self._pw = self.fis_page = None

    def tum_sayfalar(self) -> list:
        if not self.baglanti_canli_tut():
            raise TarayiciHatasi(TARAYICI_KAPALI_MESAJI)
        sayfalar = [p for c in self._contexts() for p in c.pages if not p.is_closed()]
        if not sayfalar:
            raise TarayiciHatasi(TARAYICI_KAPALI_MESAJI)
        return sayfalar

    def _sec_en_iyi_fis_sayfasi(self, sayfalar: list):
        """Birden fazla Fiş İşlemleri sekmesi açıksa önce 'Yeni ve boş' olanı tercih eder."""
        adaylar = []
        for p in reversed(sayfalar):
            try:
                if FIS_YOL_PARCA in _yol(p.url):
                    adaylar.append(p)
            except Exception:
                continue
        if not adaylar:
            return None
        if len(adaylar) == 1:
            return adaylar[0]
        for p in adaylar:
            try:
                bilgi = p.evaluate(
                    """() => {
                        const tur = typeof FisIslemTuru !== 'undefined' ? FisIslemTuru : '';
                        const dolu = Array.from(document.querySelectorAll('#FisDetaylari tr')).slice(1)
                            .some(tr => !!(tr.getAttribute('hesapid') || tr.getAttribute('detayhesapid')));
                        return { tur: tur, dolu: dolu };
                    }"""
                )
                if isinstance(bilgi, dict) and bilgi.get("tur") == "Yeni" and not bilgi.get("dolu"):
                    return p
            except Exception:
                continue
        return adaylar[0]

    def acik_fis_sayfasi_bul(self):
        """Açık sekmeler arasında kullanıcının açtığı Fiş İşlemleri sekmesini arar; kendi açmaz."""
        if self._sayfa_canli_mi(self.fis_page) and FIS_YOL_PARCA in _yol(self.fis_page.url):
            return self.fis_page
        self.fis_page = None
        for yenile_denendi in (False, True):
            secilen = self._sec_en_iyi_fis_sayfasi(self.tum_sayfalar())
            if secilen is not None:
                return secilen
            if yenile_denendi or not self._cdp_yenile():
                break
        return None

    # ---- Fiş popup ------------------------------------------------------
    def fis_sayfasi_al(self, deneme: int = 3):
        """
        Kullanıcının açık tuttuğu TOKBYS Fiş İşlemleri sekmesini bulur.
        Fiş değiştiğinde veya sekme yenilendiğinde eski sayfa referansını bırakıp
        açık sekmeleri (context.pages) otomatik tarayarak sessizce yeniden bağlanır.
        Fiş İşlemleri ekranı açık değilse otomatik açmaya çalışmaz; kullanıcıya uyarı verir.
        """
        if self._sayfa_canli_mi(self.fis_page) and FIS_YOL_PARCA in _yol(self.fis_page.url):
            return self.fis_page

        self.fis_page = None
        son_hata: Exception | None = None
        for tur in range(max(1, deneme)):
            if not self.baglanti_canli_tut():
                raise TarayiciHatasi(TARAYICI_KAPALI_MESAJI)
            try:
                sayfalar = self.tum_sayfalar()
            except TarayiciHatasi:
                if tur + 1 < deneme:
                    time.sleep(0.4)
                    continue
                raise

            # Birden fazla Fiş İşlemleri sekmesi varsa önce 'Yeni ve boş' olanı seç
            secilen = self._sec_en_iyi_fis_sayfasi(sayfalar)
            if secilen is not None:
                try:
                    return self._fis_hazirla(secilen)
                except Exception as e:
                    son_hata = e
                    if not _tarayici_sayfa_hatasi_mi(e):
                        raise

            # Kullanıcı Fiş İşlemleri penceresini henüz açmamış; ilk turda CDP hedef listesini tazeleyip tekrar dene
            if tur == 0 and self._cdp_yenile():
                time.sleep(0.25)
                continue
            if son_hata is not None and tur + 1 < deneme:
                time.sleep(0.4)
                continue
            raise TarayiciHatasi(FIS_ACIK_DEGIL_MESAJI)

        if not self.baglanti_canli_tut():
            raise TarayiciHatasi(TARAYICI_KAPALI_MESAJI)
        if son_hata is not None:
            raise son_hata
        raise TarayiciHatasi(FIS_ACIK_DEGIL_MESAJI)

    def _dialog_dinle(self, p) -> None:
        """alert() mesajlarını yakalar (TOKBYS hata bildirimleri); yalnızca alert kabul edilir."""
        if id(p) in self._dinlenen:
            return
        self._dinlenen.add(id(p))

        def isle(d):
            self.dialoglar.append(f"[{d.type}] {d.message}")
            self.log(f"Sistem penceresi ({d.type}): {d.message}")
            try:
                d.accept() if d.type == "alert" else d.dismiss()
            except Exception:
                pass
        p.on("dialog", isle)

    def _baglam_guncelle(self, yeni_baglam: dict) -> dict:
        self.baglam = yeni_baglam or {}
        anahtar = (str(self.baglam.get("FirmaId") or ""), str(self.baglam.get("FirmaYilId") or ""))
        if self._son_firma_yil is not None and self._son_firma_yil != anahtar:
            self._bellek.clear()
            self.log(f"Firma/mali yıl değişti ({anahtar[0]} / {anahtar[1]}); ortak önbelleği temizlendi.")
        self._son_firma_yil = anahtar
        return self.baglam

    def _fis_hazirla(self, p):
        p.wait_for_function(_JS_HAZIR, timeout=30000)
        self._dialog_dinle(p)
        self.fis_page = p
        self._baglam_guncelle(p.evaluate(_JS_BAGLAM))
        self.log(f"Fiş ekranı hazır: FirmaId={self.baglam.get('FirmaId')} "
                 f"FirmaYilId={self.baglam.get('FirmaYilId')} İşlem={self.baglam.get('FisIslemTuru')}")
        return p

    def fis_baglami(self) -> dict:
        for tur in range(2):
            p = self.fis_sayfasi_al()
            try:
                return self._baglam_guncelle(p.evaluate(_JS_BAGLAM))
            except Exception as e:
                if _tarayici_sayfa_hatasi_mi(e) and tur == 0:
                    self.fis_page = None
                    time.sleep(0.35)
                    continue
                if _tarayici_sayfa_hatasi_mi(e) and not self.baglanti_canli_tut():
                    raise TarayiciHatasi(TARAYICI_KAPALI_MESAJI) from e
                raise

    def tahsilat_yaz(self, girdiler, tarih: str, beklenen_toplam: Decimal, oto_kaydet: bool,
                     durdur: threading.Event, olay=lambda *a: None,
                     *, fis_tarihi_guncelle: bool = False,
                     manuel_siralar: set[int] | None = None) -> "TahsilatSonucu":
        """Faz 2: Tahsilat (TH) fişini doldurur. Ayrıntı: TahsilatMotoru."""
        p = self.fis_sayfasi_al()
        self.dialoglar.clear()
        motor = TahsilatMotoru(p, self.dialoglar, self.log, durdur, olay, ayar=Ayarlar.yukle())
        return motor.calistir(
            girdiler, tarih, beklenen_toplam, oto_kaydet,
            fis_tarihi_guncelle=fis_tarihi_guncelle, manuel_siralar=manuel_siralar,
        )

    def komisyon_yaz(self, girdiler, tarih: str, beklenen_toplam: Decimal, oto_kaydet: bool,
                     durdur: threading.Event, olay=lambda *a: None,
                     *, fis_tarihi_guncelle: bool = False,
                     manuel_siralar: set[int] | None = None) -> "TahsilatSonucu":
        """Faz 3: Komisyon (KOM) fişini doldurur. Ayrıntı: KomisyonMotoru."""
        p = self.fis_sayfasi_al()
        self.dialoglar.clear()
        motor = KomisyonMotoru(p, self.dialoglar, self.log, durdur, olay, ayar=Ayarlar.yukle())
        return motor.calistir(
            girdiler, tarih, beklenen_toplam, oto_kaydet,
            fis_tarihi_guncelle=fis_tarihi_guncelle, manuel_siralar=manuel_siralar,
        )

    def takip_yaz(self, girdiler, tarih: str, beklenen_toplam: Decimal, oto_kaydet: bool,
                  durdur: threading.Event, olay=lambda *a: None,
                  *, fis_tarihi_guncelle: bool = False,
                  manuel_siralar: set[int] | None = None) -> "TahsilatSonucu":
        """Faz 4: Normal Takip (TAKIP) ve Takip Tahsilatı (TKTH) fişini doldurur (KOM içermez)."""
        p = self.fis_sayfasi_al()
        self.dialoglar.clear()
        motor = TakipMotoru(p, self.dialoglar, self.log, durdur, olay, ayar=Ayarlar.yukle())
        return motor.calistir(
            girdiler, tarih, beklenen_toplam, oto_kaydet,
            fis_tarihi_guncelle=fis_tarihi_guncelle, manuel_siralar=manuel_siralar,
        )

    def maas_yaz(self, satirlar, fis_aciklama: str, oto_kaydet: bool,
                 durdur: threading.Event, olay=lambda *a: None,
                 *, fis_tarihi: str = "", fis_tarihi_guncelle: bool = False) -> "TahsilatSonucu":
        """Faz 5: Maaş Bordrosu (PDF) mahsup fişini doldurur."""
        p = self.fis_sayfasi_al()
        self.dialoglar.clear()
        motor = MaasMotoru(p, self.dialoglar, self.log, durdur, olay, ayar=Ayarlar.yukle())
        return motor.calistir(
            satirlar, fis_aciklama, oto_kaydet,
            fis_tarihi=fis_tarihi, fis_tarihi_guncelle=fis_tarihi_guncelle,
        )

    # ---- Detay hesap / ortak --------------------------------------------
    def detay_hesap_ara(self, *, grup: str = "", aciklama: str = "", kod: str = "",
                        tip: str = ORTAK_TIP) -> list[DetayHesap]:
        for tur in range(2):
            p = self.fis_sayfasi_al()
            try:
                metin = p.evaluate(_JS_DETAY_HESAP_LISTESI, {
                    "kod": kod, "aciklama": aciklama, "grup": grup, "tip": str(tip), "sayfalama": SAYFALAMA})
                return detay_hesap_html_coz(metin or "")
            except Exception as e:
                if _tarayici_sayfa_hatasi_mi(e) and tur == 0:
                    self.fis_page = None
                    time.sleep(0.35)
                    continue
                if _tarayici_sayfa_hatasi_mi(e) and not self.baglanti_canli_tut():
                    raise TarayiciHatasi(TARAYICI_KAPALI_MESAJI) from e
                raise

    def ortak_bul(self, kayit: Kayit) -> OrtakSonucu:
        firma = self.baglam.get("FirmaId")
        yil = self.baglam.get("FirmaYilId")
        fk, yk = str(firma or ""), str(yil or "")
        # 0) Komisyon: kağıttan girilen ortak kodu -> kod filtresiyle doğrula
        if kayit.ortak_kodu:
            sonuc = self._kod_ile_bul(kayit)
            if sonuc.tamam and sonuc.secilen:
                self.eslesme_kaydi.onbellek_kaydet(
                    firma, sonuc.secilen, must_no=kayit.uye_must_no, firma_yil_id=yil
                )
            return sonuc

        must = (kayit.uye_must_no or "").strip()
        ad_norm = normalize_ad(kayit.ad_soyad) if kayit.ad_soyad else ""
        b_anahtar = (fk, yk, must, ad_norm)
        if must and b_anahtar in self._bellek:
            return self._bellek[b_anahtar]

        sonuc = self._cift_kilit(kayit, must)
        if must and sonuc.durum != DURUM_HATA:
            self._bellek[b_anahtar] = sonuc
        if sonuc.tamam and sonuc.secilen:
            self.eslesme_kaydi.onbellek_kaydet(firma, sonuc.secilen, must_no=must, firma_yil_id=yil)
        return sonuc

    def _kod_ile_bul(self, kayit: Kayit) -> OrtakSonucu:
        kod = kayit.ortak_kodu
        fk = str(self.baglam.get("FirmaId") or "")
        yk = str(self.baglam.get("FirmaYilId") or "")
        anahtar = (fk, yk, f"KOD:{kod.lstrip('0') or '0'}")
        if not kayit.ad_soyad and anahtar in self._bellek:
            return self._bellek[anahtar]
        sifirsiz = kod.lstrip("0") or "0"
        denemeler = list(dict.fromkeys([kod, sifirsiz.zfill(4), sifirsiz]))
        adaylar: list[DetayHesap] = []
        tam: list[DetayHesap] = []
        for aranan in denemeler:
            adaylar = self.detay_hesap_ara(kod=aranan)
            tam = [a for a in adaylar if (a.KOD.lstrip("0") or "0") == sifirsiz]
            if tam:
                break
        if len(tam) == 1:
            dh = tam[0]
            if kayit.ad_soyad and not isim_uyumlu(kayit.ad_soyad, dh.ACIKLAMA):
                mesaj = (
                    f"İSİM/KOD UYUŞMAZLIĞI — Beklenen: {kayit.ad_soyad} | "
                    f"TOKBYS'de Bulunan: {dh.ACIKLAMA}"
                )
                self.log(f"⛔ {mesaj} (Ortak Kodu: {kod})")
                return OrtakSonucu(DURUM_KONTROL, "kod", None, tam, mesaj)
            sonuc = OrtakSonucu(DURUM_BULUNDU, "kod", dh, tam)
            self._bellek[anahtar] = sonuc
            return sonuc
        if len(tam) > 1:
            return OrtakSonucu(DURUM_COKLU, "kod", None, tam, f"Kod {kod} için {len(tam)} kayıt döndü; rastgele seçilmedi")
        return OrtakSonucu(DURUM_BULUNAMADI, "kod", None, adaylar, f"Ortak kodu {kod} bulunamadı")

    def _cift_kilit(self, kayit: Kayit, must: str) -> OrtakSonucu:
        zayif: list[DetayHesap] = []   # grup LIKE sonucu dönen ama tam eşleşmeyenler
        kati_kod_kilidi = kayit.txn in ("TAKIP", "TKTH", "KOM") and len(must) >= 7

        # ---- 1. KİLİT: grup = müşteri no (sıfırlı, sonra sıfırsız) ----
        if must:
            sifirsiz = must.lstrip("0") or "0"
            denemeler = [("grup-sıfırlı", must)]
            if sifirsiz != must:
                denemeler.append(("grup-sıfırsız", sifirsiz))
            for kilit, deger in denemeler:
                adaylar = self.detay_hesap_ara(grup=deger)
                if not adaylar:
                    continue
                tam = [a for a in adaylar if grup_tam_eslesir(a, must)]
                if not tam:
                    zayif.extend(a for a in adaylar if a.ID not in {z.ID for z in zayif})
                    continue
                uyumlu = [a for a in tam if (not kayit.ad_soyad or isim_uyumlu(kayit.ad_soyad, a.ACIKLAMA))]
                if len(uyumlu) == 1:
                    msg = "" if len(tam) == 1 else f"{len(tam)} özlük kaydından isimle uyumlu olan seçildi"
                    return OrtakSonucu(DURUM_BULUNDU, kilit, uyumlu[0], tam, msg)
                if len(uyumlu) > 1:
                    mesaj = f"8 haneli kod ({must}) ile {len(uyumlu)} kayıt döndü; rastgele seçilmedi"
                    self.log(f"⚠ {mesaj}")
                    return OrtakSonucu(DURUM_COKLU, kilit, None, uyumlu, mesaj)
                mesaj = (
                    f"İSİM/KOD UYUŞMAZLIĞI — Beklenen: {kayit.ad_soyad} | "
                    f"TOKBYS'de Bulunan: {tam[0].ACIKLAMA}"
                )
                self.log(f"⛔ {mesaj} (Kod: {must})")
                return OrtakSonucu(DURUM_KONTROL, kilit, None, tam, mesaj)

        # ---- 2. KİLİT: aciklama = ad soyad ----
        isim_adaylari: list[DetayHesap] = []
        uyumsuz: list[DetayHesap] = []   # isim aramasında dönen ama adı uyuşmayanlar
        for aranan in isim_arama_varyantlari(kayit.ad_soyad):
            adaylar = self.detay_hesap_ara(aciklama=aranan)
            isim_adaylari = [a for a in adaylar if isim_uyumlu(kayit.ad_soyad, a.ACIKLAMA)]
            if isim_adaylari:
                break
            uyumsuz.extend(a for a in adaylar if a.ID not in {u.ID for u in uyumsuz})
        if isim_adaylari:
            if kati_kod_kilidi:
                mesaj = f"8 haneli kod ({must}) ile 0 kayıt döndü; isim benzerliği bulundu, elle onaylayın"
                self.log(f"⚠ {mesaj}")
                return OrtakSonucu(DURUM_KONTROL, "açıklama", None, isim_adaylari, mesaj)
            # Grup araması zayıf sonuç döndürdüyse ve isimle kesişiyorsa iki kilit birden tuttu
            kesisim = [a for a in isim_adaylari if a.ID in {z.ID for z in zayif}]
            if len(kesisim) == 1:
                return OrtakSonucu(DURUM_BULUNDU, "grup+açıklama", kesisim[0], isim_adaylari)
            if len(isim_adaylari) == 1:
                dh = isim_adaylari[0]
                farkli = baska_ozluk_var(dh, must) if must else ""
                if farkli:
                    return OrtakSonucu(DURUM_KONTROL, "açıklama", None, isim_adaylari,
                                       f"İsim eşleşti ama kayıtlı özlük no farklı ({farkli})")
                return OrtakSonucu(DURUM_BULUNDU, "açıklama", dh, isim_adaylari)
            return OrtakSonucu(DURUM_COKLU, "açıklama", None, isim_adaylari,
                               f"'{kayit.ad_soyad}' için {len(isim_adaylari)} aday")

        if zayif or uyumsuz:
            return OrtakSonucu(DURUM_KONTROL, "benzer", None, zayif + uyumsuz,
                               "Yalnızca benzer numara/isimler döndü; elle seçin")
        return OrtakSonucu(DURUM_BULUNAMADI, "", None, [],
                           f"Müşteri no ({must}) ve isim ({kayit.ad_soyad}) ile ortak bulunamadı")


# ---------------------------------------------------------------------------
# FAZ 2 — Tahsilat (TH) fişi otomasyonu
# ---------------------------------------------------------------------------
# Fis.js'ten doğrulanan davranışlar (PROJE_HARITASI.md §7):
#  * FisSablonuCagir "Yeni" modda ekranı temizleyip şablon satırlarını EN ÜSTE koyar (altında 30 boş satır kalır);
#    "Guncelleme" modda şablonu HesapAktarilacakSatirIndex satırının ALTINA ekler (index<=0 ise en üste!).
#  * DetayHesapSec Borç kutusuna odaklanır; onfocus=DegerAta '0,00' değerini siler -> yazmadan önce blur şart.
#  * Kaydet(): fiş bakiyesi 0 değilse reddeder; "Yeni" modda 1 sn sonra YeniFis() ile ekranı temizler,
#    "Guncelleme" modda 1 sn sonra aynı fişi yeniden yükler. FisSayfaSatirSayisi=100 (üstü sayfalanır).



class IslemDurduruldu(Exception):
    pass


class TahsilatHatasi(TarayiciHatasi):
    pass


@dataclass
class TahsilatSonucu:
    toplam_kisi: int = 0
    yazilan: int = 0
    yazilan_toplam: Decimal = Decimal("0.00")
    ara_kayit: int = 0
    kaydedildi: bool = False
    sablon_kaydedildi: bool = False
    fis_silindi: bool = False
    sablon_adi: str = ""
    durduruldu: bool = False
    mesaj: str = ""
    uyarilar: list[str] = field(default_factory=list)
    atlananlar: list[str] = field(default_factory=list)


def tr_decimal(metin: str) -> Decimal:
    """TOKBYS ekran biçimi '19.000,00' -> Decimal('19000.00')."""
    s = (metin or "").strip().replace(".", "").replace(",", ".")
    try:
        return Decimal(s or "0")
    except InvalidOperation as e:
        raise TahsilatHatasi(f"Ekrandaki tutar çözülemedi: {metin!r}") from e


_JS_FIS_DURUM = r"""() => {
    const dig = s => (s || '').replace(/\D/g, '');
    const trs = Array.from(document.querySelectorAll('#FisDetaylari tr')).slice(1);
    const satirlar = trs.map((tr, i) => {
        const q = t => { const e = tr.querySelector("input[tip='" + t + "']"); return e ? e.value : ''; };
        return { idx: i + 1, hesapid: tr.getAttribute('hesapid') || '',
                 hesapno: dig(tr.getAttribute('hesapno')) || dig(q('HesapNo')),
                 detayid: tr.getAttribute('detayhesapid') || '', detayno: tr.getAttribute('detayhesapno') || '',
                 borc: q('Borc'), alacak: q('Alacak') };
    });
    const txt = id => { const e = document.getElementById(id); return e ? e.textContent.trim() : ''; };
    const val = id => { const e = document.getElementById(id); return e ? e.value : ''; };
    const fb = document.getElementById('facebox');
    const fbGorunur = fb && getComputedStyle(fb).display !== 'none';
    return {
        islemTuru: typeof FisIslemTuru !== 'undefined' ? FisIslemTuru : '',
        fisId: typeof FisId !== 'undefined' ? String(FisId || '') : '',
        fisTuru: (document.getElementById('FisTuru') || {}).value || '',
        fisTuruAd: (() => {
            const sel = document.getElementById('FisTuru');
            if (!sel || !sel.options || sel.selectedIndex < 0) return '';
            return (sel.options[sel.selectedIndex].text || '').trim();
        })(),
        duzenlenecek: typeof FisDuzenlenecekMi !== 'undefined' ? !!FisDuzenlenecekMi : false,
        sayfali: typeof FisSayfaliMi !== 'undefined' ? !!FisSayfaliMi : false,
        aktifSayfa: typeof fisAktifSayfa !== 'undefined' ? fisAktifSayfa : 1,
        degisiklik: typeof FisSayfaDegisiklikOlduMu !== 'undefined' ? !!FisSayfaDegisiklikOlduMu : false,
        kaydetDurum: typeof KaydetDurum !== 'undefined' ? KaydetDurum : null,
        aktifSatir: typeof HesapAktarilacakSatirIndex !== 'undefined' ? HesapAktarilacakSatirIndex : -1,
        aciklama: val('FisAciklamasi'), tarih: val('FisTarih'),
        borcTop: txt('FTSBorcTop'), alacakTop: txt('FTSAlacakTop'),
        borcBak: txt('FTSBorcBak'), alacakBak: txt('FTSAlacakBak'),
        facebox: fbGorunur ? fb.innerText.trim() : '',
        ajax: (typeof jQuery !== 'undefined' && jQuery.active) ? jQuery.active : 0,
        oncekiLink: !!Array.from(document.querySelectorAll('#FisSayfaNumaralari a.sayfa'))
                           .find(a => a.textContent.indexOf('Önceki Fiş') !== -1),
        satirlar: satirlar
    };
}"""

_JS_ACIKLAMA_YAZ = r"""(t) => {
    const e = document.getElementById('FisAciklamasi');
    e.value = t;
    e.dispatchEvent(new Event('input', { bubbles: true }));
    e.dispatchEvent(new Event('change', { bubbles: true }));
    FisHareketVar();
    return e.value;
}"""

_JS_TARIH_YAZ = r"""(t) => {
    const e = document.getElementById('FisTarih');
    if (!e) return '';
    e.value = t;
    e.dispatchEvent(new Event('input', { bubbles: true }));
    e.dispatchEvent(new Event('change', { bubbles: true }));
    FisHareketVar();
    return e.value;
}"""

_JS_HESAP_COZ = r"""async (kodlar) => {
    // Fis.js HesapKodBul(HesapKod) (Hesaplar dizisi); bulunamazsa Default.aspx/HesapBul AJAX yedeği
    const sonuc = {};
    for (const kod of kodlar) {
        let h = null;
        try { h = HesapKodBul(kod); } catch (e) { h = null; }
        if (!h) {
            h = await new Promise(coz => jQuery.ajax({
                type: 'post', url: 'Default.aspx/HesapBul',
                contentType: 'application/json; charset=utf8;',
                data: jQuery.toJSON({ hesapKod: kod, firmaYilId: FirmaYilId, firmaId: FirmaId }),
                dataType: 'json',
                success: m => coz(m && m.d ? m.d : null), error: () => coz(null) }));
        }
        sonuc[kod] = h ? { HESAPID: String(h.HESAPID), HESAPKOD: String(h.HESAPKOD), HESAPAD: String(h.HESAPAD || ''),
                           MASKE: String(h.MASKE || ''), DETAYHESAPTIP: String(h.DETAYHESAPTIP || '') } : null;
    }
    return sonuc;
}"""

_JS_BOS_SATIR_SIL = r"""() => {
    const trs = Array.from(document.querySelectorAll('#FisDetaylari tr')).slice(1);
    let n = 0;
    trs.forEach(tr => {
        if (!tr.getAttribute('hesapid') && !tr.getAttribute('detayhesapid')) { tr.remove(); n++; }
    });
    HesapAktarilacakSatirIndex = -1;
    FisToplamHesaplamalari(); FisEkraniSatirVerileri(); FisHareketVar();
    return n;
}"""

_JS_SATIR_EKLE = r"""(a) => {
    // Şablonsuz satır: Fis.js FisSatir(settings) ile tam dolu satır üretilir (UstSatirKopyala ile aynı yöntem)
    const h = a.hesap, d = a.dh;
    const s = { HesapId: h.HESAPID, HesapNo: h.HESAPKOD, HesapAdi: h.HESAPAD, Maske: h.MASKE,
                DetayHesapTip: h.DETAYHESAPTIP, Aciklama: a.aciklama,
                Borc: parseFloat(a.borc), Alacak: parseFloat(a.alacak) };
    if (d) { s.DetayHesapId = String(d.id); s.DetayHesapNo = d.kod; s.DetayHesapAdi = d.aciklama; }
    if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
    jQuery('#FisDetaylari').append(FisSatir(s));
    const n = document.querySelectorAll('#FisDetaylari tr').length - 1;
    MaskeleriYerlestir(); FisHareketVar(); FisEkraniSatirVerileri(); FisToplamHesaplamalari();
    return n;
}"""

_JS_FACEBOX_KAPAT = "() => { try { jQuery.facebox.close(); } catch (e) {} }"
MDCONFIRM_TAMAM = "#MDConfirmAlan #MDConfirmTable td[rel='MDConfirmTamam'] input.bt"
_JS_POPUP_OK = r"""() => {
    const alan = document.getElementById('MDConfirmAlan');
    if (!alan || getComputedStyle(alan).display === 'none') return null;
    const e = alan.querySelector("#MDConfirmTable td[rel='MDConfirmTamam'] input.bt")
           || alan.querySelector("input[type='button'][value='Fişi Düzenlemek İçin İstiyorum']");
    if (!e || e.offsetParent === null) return null;
    return (e.value || e.textContent || '').trim() || 'OK';
}"""
_JS_POPUP_OK_TIKLA = r"""() => {
    const btn = jQuery("#MDConfirmAlan #MDConfirmTable td[rel='MDConfirmTamam'] input.bt");
    if (btn.length) { btn.click(); return true; }
    return false;
}"""
_JS_KAYDET = "() => { FisHareketVar(); Kaydet(); }"
_JS_SABLON_OLUSTUR = r"""(sablonAdi) => new Promise((resolve, reject) => {
    if (typeof FisDuzenlenecekMi !== 'undefined' && FisDuzenlenecekMi === false) {
        reject(new Error('Fiş düzenlemeye kapalı; şablon kaydedilemedi.'));
        return;
    }
    if (typeof FisIslemTuru !== 'undefined' && FisIslemTuru === 'Yeni') {
        reject(new Error('Yeni fiş şablon olarak kaydedilemez; önce kaydedilmiş fiş açılmalı.'));
        return;
    }
    const fis = FisGenelBilgileriniEkrandanAl();
    if (!fis || !fis.FisDetaylari || fis.FisDetaylari.length === 0) {
        reject(new Error('Fiş detayı boş olduğu için şablon kaydedilemedi.'));
        return;
    }
    const ad = String(sablonAdi || '').trim();
    const govde = { fis: fis, SablonAdi: ad, firmaYilId: FirmaYilId };
    jQuery.ajax({
        type: 'post',
        url: 'Default.aspx/FisSablonOlustur',
        contentType: 'application/json; charset=utf8;',
        data: jQuery.toJSON ? jQuery.toJSON(govde) : JSON.stringify(govde),
        dataType: 'json',
        success: function (msg) {
            if (typeof SonucKontrol === 'function' && SonucKontrol(msg.d) === false) {
                reject(new Error((msg && msg.d && msg.d.Mesaj) ? msg.d.Mesaj : 'TOKBYS şablon kaydını reddetti.'));
                return;
            }
            if (typeof jQuery !== 'undefined' && jQuery.facebox && jQuery.facebox.close) {
                try { jQuery.facebox.close(); } catch (e) {}
            }
            resolve({ ok: true, ad: ad, satir: fis.FisDetaylari.length });
        },
        error: function (x) {
            reject(new Error('FisSablonOlustur HTTP ' + (x ? x.status : '?')));
        }
    });
})"""
_JS_FIS_SIL = r"""(beklenenFisId) => new Promise((resolve, reject) => {
    if (typeof FisDuzenlenecekMi !== 'undefined' && FisDuzenlenecekMi === false) {
        reject(new Error('Fiş düzenlemeye kapalı; fiş silinemedi.'));
        return;
    }
    if (typeof FisIslemTuru !== 'undefined' && FisIslemTuru !== 'Guncelleme') {
        reject(new Error('Fiş güncelleme modunda değil; fiş silinemedi.'));
        return;
    }
    const aktifId = typeof FisId !== 'undefined' ? String(FisId || '') : '';
    if (!aktifId) {
        reject(new Error('Silinecek fiş kimliği (FisId) bulunamadı.'));
        return;
    }
    if (beklenenFisId && String(beklenenFisId) !== aktifId) {
        reject(new Error('Aktif fiş (' + aktifId + ') kaydedilen fiş (' + beklenenFisId + ') değil; silme iptal edildi.'));
        return;
    }
    const govde = { FisId: aktifId };
    jQuery.ajax({
        type: 'post',
        url: 'Default.aspx/FisSil',
        contentType: 'application/json; charset=utf8;',
        data: jQuery.toJSON ? jQuery.toJSON(govde) : JSON.stringify(govde),
        dataType: 'json',
        success: function () {
            if (typeof HesaplariAl === 'function') {
                try { HesaplariAl(); } catch (e) {}
            }
            if (typeof jQuery !== 'undefined' && jQuery.facebox && jQuery.facebox.close) {
                try { jQuery.facebox.close(); } catch (e) {}
            }
            resolve({ ok: true, fisId: aktifId });
        },
        error: function (x) {
            reject(new Error('FisSil HTTP ' + (x ? x.status : '?')));
        }
    });
})"""
_JS_YENI_FIS = r"""() => {
    if (typeof jQuery !== 'undefined' && jQuery.facebox && jQuery.facebox.close) {
        try { jQuery.facebox.close(); } catch (e) {}
    }
    if (typeof YeniFis === 'function') YeniFis();
}"""
_JS_SAYFALAR = r"""() => Array.from(document.querySelectorAll('#FisSayfaNumaralari a.sayfa')).map(a => {
    const m = /SayfaGecis\((\d+)/.exec(a.getAttribute('onclick') || ''); return m ? parseInt(m[1], 10) : null; })
    .filter(x => x !== null)"""
_JS_SAYFA_GEC = "(a) => { SayfaGecis(a.sayfa, a.fisId); }"


_JS_SATIR_OKU = r"""(i) => {
    const tr = document.querySelectorAll('#FisDetaylari tr')[i];
    if (!tr) return null;
    const q = t => { const e = tr.querySelector("input[tip='" + t + "']"); return e ? e.value : ''; };
    return { idx: i, hesapid: tr.getAttribute('hesapid') || '',
             hesapno: (tr.getAttribute('hesapno') || '').replace(/\D/g, ''),
             detayid: tr.getAttribute('detayhesapid') || '', detayno: tr.getAttribute('detayhesapno') || '',
             borc: q('Borc'), alacak: q('Alacak'), aciklama: q('Aciklama') };
}"""


def fis_aciklama_metni(tarih: str, fis_tipi: str) -> str:
    """'16.10.2026', 'TH' -> '16/10/2026 TH.' (#FisAciklamasi formatı)."""
    t_slas = (tarih or "").strip().replace(".", "/")
    tip = (fis_tipi or "").strip().rstrip(".")
    return f"{t_slas} {tip}." if tip else t_slas


class TahsilatMotoru:
    """
    Tahsilat (TH) fişini ŞABLONSUZ doldurur: hesap bilgilerini (HesapKodBul / Default.aspx/HesapBul) bir kez çözer,
    satırları Fis.js FisSatir(settings) ile doğrudan üretir. Yalnızca p.evaluate / p.click / p.wait_for_timeout
    kullanır (sahte sayfayla test edilebilsin diye). Her satır ekrandan GERİ OKUNARAK doğrulanır; şüphede durur.
    """

    FIS_ADI = "Tahsilat"
    FIS_TIPI = "TH"

    def __init__(self, p, dialoglar: list, log=print, durdur: threading.Event | None = None, olay=None,
                 ayar: Ayarlar | None = None):
        self.p = p
        self.dialoglar = dialoglar
        self.log = log
        self.durdur = durdur or threading.Event()
        self.olay = olay or (lambda *a: None)
        self.sonuc = TahsilatSonucu()
        self.ayar = ayar or Ayarlar()
        self.hb = hesap_rakamlari(self.ayar.th_borc)
        self.ha = hesap_rakamlari(self.ayar.th_alacak)
        self.hbanka = hesap_rakamlari(self.ayar.kom_banka)
        self.hgelir = hesap_rakamlari(self.ayar.kom_gelir)
        self.hesaplar: dict = {}
        self._tarih: str = ""
        self._fis_tarihi_guncelle: bool = False

    # ---- temel yardımcılar ------------------------------------------------
    def _durum(self) -> dict:
        return self.p.evaluate(_JS_FIS_DURUM)

    def _dur_kontrol(self) -> None:
        if self.durdur.is_set():
            raise IslemDurduruldu()

    def _bekle(self, kosul, aciklama: str, zaman: float = 20.0, aralik: float = 0.15) -> dict:
        gecen = 0.0
        while True:
            d = self._durum()
            if kosul(d):
                return d
            if self.dialoglar:
                raise TahsilatHatasi(f"{aciklama} beklenirken sistem uyarısı: {' | '.join(self.dialoglar)}")
            if gecen >= zaman:
                raise TahsilatHatasi(f"Zaman aşımı: {aciklama}"
                                     + (f" (ekranda: {d['facebox']})" if d.get("facebox") else ""))
            self._dur_kontrol()
            self.p.wait_for_timeout(int(aralik * 1000))
            gecen += aralik

    def _ajax_bekle(self) -> dict:
        return self._bekle(lambda d: d["ajax"] == 0, "AJAX isteklerinin bitmesi")

    # ---- 1) açıklama + hesap çözümü + şablonsuz satır üretimi -------------------
    def _tarih_yaz(self, tarih: str) -> str:
        deger = self.p.evaluate(_JS_TARIH_YAZ, tarih)
        son = self._durum().get("tarih") or deger
        if son != tarih:
            raise TahsilatHatasi(f"#FisTarih yazılamadı (beklenen: {tarih!r}, ekranda: {son!r})")
        self.log(f"Fiş tarihi (#FisTarih) güncellendi: {tarih}")
        return son

    def _aciklama_yaz(self, tarih: str) -> str:
        hedef = fis_aciklama_metni(tarih, self.FIS_TIPI)
        deger = self.p.evaluate(_JS_ACIKLAMA_YAZ, hedef)
        if deger != hedef:
            raise TahsilatHatasi(f"#FisAciklamasi yazılamadı (beklenen: {hedef!r}, ekranda: {deger!r})")
        return hedef

    def _aciklama_dogrula(self, tarih: str, zorunlu_yenile: bool = False) -> str:
        hedef = fis_aciklama_metni(tarih, self.FIS_TIPI)
        if zorunlu_yenile or self._durum()["aciklama"] != hedef:
            self._aciklama_yaz(tarih)
        son = self._durum()["aciklama"]
        if son != hedef:
            raise TahsilatHatasi(f"#FisAciklamasi doğrulanamadı (beklenen: {hedef!r}, ekranda: {son!r})")
        return hedef

    def _hesap_kodlari(self) -> list[str]:
        return [self.ayar.th_borc, self.ayar.th_alacak]

    def _hesaplari_coz(self) -> None:
        """Hesap planından HESAPID/HESAPKOD/HESAPAD/MASKE/DETAYHESAPTIP bilgilerini bir kez çeker."""
        kodlar = self._hesap_kodlari()
        rakamlar = [hesap_rakamlari(k) for k in kodlar]
        sonuc = self.p.evaluate(_JS_HESAP_COZ, rakamlar) or {}
        self._ajax_bekle()
        for kod, rk in zip(kodlar, rakamlar):
            h = sonuc.get(rk)
            if not h or not h.get("HESAPID"):
                raise TahsilatHatasi(f"Hesap planında '{kod}' hesabı bulunamadı. "
                                     f"⚙ Ayarlar'daki hesap kodunu kontrol edin.")
        self.hesaplar = {rk: sonuc[rk] for rk in rakamlar}
        self.log("Hesaplar çözüldü: " + ", ".join(f"{k} → {self.hesaplar[hesap_rakamlari(k)]['HESAPAD']}" for k in kodlar))

    def _bos_satirlari_sil(self) -> int:
        n = self.p.evaluate(_JS_BOS_SATIR_SIL)
        self._ajax_bekle()
        return n

    def _satir_ekle(self, hesap_kodu: str, aciklama: str, borc: Decimal, alacak: Decimal,
                    dh: DetayHesap | None = None) -> int:
        hk = hesap_rakamlari(hesap_kodu)
        arg = {
            "hesap": self.hesaplar[hk], "aciklama": aciklama,
            "dh": ({"id": str(dh.ID), "kod": dh.KOD, "aciklama": dh.ACIKLAMA, "tip": int(dh.TIP or 4)} if dh else None),
            "borc": f"{borc:.2f}", "alacak": f"{alacak:.2f}"}          # '19000.00' (FisSatir sayı bekler)
        idx = self.p.evaluate(_JS_SATIR_EKLE, arg)
        self._ajax_bekle()
        r = self.p.evaluate(_JS_SATIR_OKU, idx)
        hatalar = []
        if not r or r["hesapno"] != hk:
            hatalar.append(f"hesap {(r or {}).get('hesapno')} ≠ {hk}")
        else:
            if r.get("aciklama", aciklama) != aciklama:
                hatalar.append(f"açıklama {r['aciklama']!r} ≠ {aciklama!r}")
            if dh is not None and (r["detayid"] != str(dh.ID) or r["detayno"] != dh.KOD):
                hatalar.append(f"ortak {r['detayno']}/{r['detayid']} ≠ {dh.KOD}/{dh.ID}")
            if dh is None and r["detayid"]:
                hatalar.append("detay hesap beklenmiyordu")
            if r["borc"] != tl(borc):
                hatalar.append(f"Borç {r['borc']!r} ≠ {tl(borc)!r}")
            if r["alacak"] != tl(alacak):
                hatalar.append(f"Alacak {r['alacak']!r} ≠ {tl(alacak)!r}")
        if hatalar:
            ad = f"{dh.KOD} {dh.ACIKLAMA}" if dh else hesap_kodu
            raise TahsilatHatasi(f"Satır {idx} ({ad}) doğrulanamadı: " + "; ".join(hatalar))
        return idx

    def _fis_baslat(self, tarih: str) -> None:
        if self._fis_tarihi_guncelle:
            self._tarih_yaz(tarih)
        hedef = self._aciklama_yaz(tarih)
        self._hesaplari_coz()
        n = self._bos_satirlari_sil()
        self.log(f"Şablonsuz başlangıç: {n} boş satır temizlendi (#FisAciklamasi: {hedef}); satırlar doğrudan oluşturulacak.")
        self._aciklama_dogrula(tarih)
        d = self._durum()
        if d["tarih"] and d["tarih"] != tarih:
            self.sonuc.uyarilar.append(f"Fiş tarihi (#FisTarih) {d['tarih']}; liste tarihi {tarih} — "
                                       f"fiş tarihi DEĞİŞTİRİLMEDİ, kontrol edin.")
            self.log("UYARI: " + self.sonuc.uyarilar[-1])

    def _kisi_yaz(self, k, dh: DetayHesap) -> None:
        self._satir_ekle(self.ayar.th_borc, self.ayar.th_aciklama, k.tutar, Decimal("0.00"), dh)
        self._satir_ekle(self.ayar.th_alacak, self.ayar.th_aciklama, Decimal("0.00"), k.tutar, dh)

    def _devam_hazirla(self) -> None:
        """Parçalı kayıt sonrası: yeniden yüklenen fişin SONUNA satır eklenecek."""
        self._bos_satirlari_sil()
        self._son_sayfaya_git()

    # ---- 2) kaydet / önceki fiş -------------------------------------------------

    def _bakiye_dogrula(self, toplam: Decimal | None, bagla: str) -> dict:
        d = self._durum()
        if d["borcBak"] != "0,00" or d["alacakBak"] != "0,00":
            raise TahsilatHatasi(f"{bagla}: fiş bakiyesi 0,00 değil (Borç bakiye {d['borcBak']}, "
                                 f"Alacak bakiye {d['alacakBak']}).")
        if d["borcTop"] != d["alacakTop"]:
            raise TahsilatHatasi(f"{bagla}: Borç toplamı {d['borcTop']} ≠ Alacak toplamı {d['alacakTop']}.")
        if toplam is not None and d["borcTop"] != tl(toplam):
            raise TahsilatHatasi(f"{bagla}: fiş toplamı {d['borcTop']} ≠ beklenen {tl(toplam)}.")
        return d

    def _kaydet(self, bagla: str) -> dict:
        d0 = self._durum()
        self.dialoglar.clear()
        self.p.evaluate(_JS_KAYDET)
        self.p.wait_for_timeout(1500)                              # setTimeout(1000) + pay
        gecen = 1.5
        while True:
            d = self._durum()
            if self.dialoglar:
                raise TahsilatHatasi(f"{bagla}: Kaydet sırasında sistem uyarısı: {' | '.join(self.dialoglar)}")
            if not d["degisiklik"] and d["kaydetDurum"] is not False and d["ajax"] == 0:
                return d
            fb = d["facebox"]
            if fb and not re.search(r"Başarıyla|Oluşturuluyor|Güncellendi|Alınıyor", fb):
                raise TahsilatHatasi(f"{bagla}: Kaydet başarısız oldu: {fb}")
            if gecen >= 40:
                raise TahsilatHatasi(f"{bagla}: Kaydet sonucu alınamadı (zaman aşımı). Ekranı kontrol edin.")
            self._dur_kontrol()
            self.p.wait_for_timeout(250)
            gecen += 0.25

    def _sablon_olarak_kaydet(self, sablon_adi: str) -> None:
        ad = (sablon_adi or "").strip()
        if not ad:
            raise TahsilatHatasi("Şablon adı boş olamaz.")
        sonuc = self.p.evaluate(_JS_SABLON_OLUSTUR, ad)
        self._ajax_bekle()
        if isinstance(sonuc, dict) and sonuc.get("ok") is False:
            raise TahsilatHatasi(f"Örnek şablon kaydedilemedi: {sonuc}")

    def _fis_sil(self, beklenen_fis_id: str) -> None:
        sonuc = self.p.evaluate(_JS_FIS_SIL, str(beklenen_fis_id or ""))
        self._ajax_bekle()
        if isinstance(sonuc, dict) and sonuc.get("ok") is False:
            raise TahsilatHatasi(f"Kaydedilen fiş silinemedi: {sonuc}")

    def _yeni_fis_ac(self) -> None:
        self.p.evaluate(_JS_YENI_FIS)
        self._bekle(lambda d: d["islemTuru"] == "Yeni" and d["ajax"] == 0, "yeni boş fişin açılması", 20)
        self.p.wait_for_timeout(150)

    def _fis_dogrula(self, eski_id: str, toplam: Decimal, kisi: int, bagla: str) -> dict:
        d = self._durum()
        if d["islemTuru"] != "Guncelleme" or not d["duzenlenecek"]:
            raise TahsilatHatasi(f"{bagla}: fiş güncelleme modunda açılmadı (mod={d['islemTuru']}, "
                                 f"düzenlenebilir={d['duzenlenecek']}).")
        if eski_id and d["fisId"] and d["fisId"] != eski_id:
            raise TahsilatHatasi(f"{bagla}: açılan fiş ({d['fisId']}) az önce kaydedilen fiş ({eski_id}) değil!")
        if d["borcTop"] != tl(toplam) or d["alacakTop"] != tl(toplam):
            raise TahsilatHatasi(f"{bagla}: yüklenen fiş toplamı Borç {d['borcTop']} / Alacak {d['alacakTop']}, "
                                 f"beklenen {tl(toplam)}.")
        if not d["sayfali"]:
            b = [r for r in d["satirlar"] if r["hesapno"] == self.hb and r["detayid"]]
            a = [r for r in d["satirlar"] if r["hesapno"] == self.ha and r["detayid"]]
            if len(b) != kisi or len(a) != kisi:
                raise TahsilatHatasi(f"{bagla}: yüklenen fişte {len(b)} adet {self.ayar.th_borc} / {len(a)} adet "
                                     f"{self.ayar.th_alacak} dolu satır var, beklenen {kisi}.")
        return d

    def _ara_kayit(self, toplam: Decimal, kisi: int) -> None:
        self._bakiye_dogrula(toplam, "Ara kayıt öncesi")
        if self._tarih:
            self._aciklama_dogrula(self._tarih)
        d0 = self._durum()
        eski_id, mod = d0["fisId"], d0["islemTuru"]
        self.log(f"Ara kayıt: Kaydet() çağrılıyor ({kisi} kişi, {tl(toplam)} TL)...")
        d = self._kaydet("Ara kayıt")
        self.sonuc.ara_kayit += 1
        if d["islemTuru"] == "Yeni":
            self._onceki_fisi_ac(eski_id)
        else:
            self.p.wait_for_timeout(300)                      # FisCagirArka 50ms focus zamanlayıcısı bitsin
            self.log("Fiş aynı ekranda yeniden yüklendi (güncelleme).")
        if self._tarih:
            self._aciklama_dogrula(self._tarih)
        self._fis_dogrula(eski_id, toplam, kisi, "Ara kayıt sonrası")
        self.log(f"Ara kayıt tamam; fiş {kisi} kişiyle yeniden yüklendi.")

    def _onceki_fisi_ac(self, eski_id: str) -> None:
        self.p.evaluate(_JS_FACEBOX_KAPAT)
        self._bekle(lambda d: d["oncekiLink"], "'« Önceki Fiş' linkinin oluşması", 20)
        self.p.wait_for_timeout(500)
        self.log("'« Önceki Fiş' tıklanıyor...")
        self.p.click("#FisSayfaNumaralari a.sayfa:has-text('Önceki Fiş')")
        gecen = 0.0
        metin = None
        while metin is None:
            metin = self.p.evaluate(_JS_POPUP_OK)
            if metin is not None:
                break
            if gecen >= 15:
                raise TahsilatHatasi("Önceki fiş onay penceresi ($.MDConfirm / #MDConfirmAlan) açılmadı.")
            self.p.wait_for_timeout(150)
            gecen += 0.15
        if "Düzenlemek" not in metin:
            raise TahsilatHatasi(f"Beklenmeyen onay butonu: {metin!r} (beklenen: 'Fişi Düzenlemek İçin İstiyorum')")
        self.p.wait_for_timeout(600)                      # fadeIn(500) animasyonu tamamlansın
        try:
            self.p.click(MDCONFIRM_TAMAM, timeout=5000)
        except TypeError:
            self.p.click(MDCONFIRM_TAMAM)                 # SahteFis (test) uyumu
        except Exception:
            self.p.evaluate(_JS_POPUP_OK_TIKLA)           # jQuery .click() yedek
        self._bekle(lambda d: d["islemTuru"] == "Guncelleme" and d["ajax"] == 0 and not d["degisiklik"]
                    and any(r["detayid"] for r in d["satirlar"]), "eski fiş satırlarının yüklenmesi", 30)
        self.p.wait_for_timeout(300)                      # FisCagirArka 50ms focus(eq(0)) zamanlayıcısı bitsin

    def _son_sayfaya_git(self) -> None:
        """Fiş 100 satırı aşıp sayfalandıysa son sayfaya geç (yeni satırlar sona eklenecek)."""
        for _ in range(10):
            d = self._durum()
            if not d["sayfali"]:
                return
            sayfalar = self.p.evaluate(_JS_SAYFALAR) or []
            hedef = max(sayfalar) if sayfalar else d["aktifSayfa"]
            if hedef <= d["aktifSayfa"]:
                return
            self.log(f"Fiş sayfalı: {d['aktifSayfa']}. sayfadan {hedef}. sayfaya geçiliyor...")
            self.p.evaluate(_JS_SAYFA_GEC, {"sayfa": hedef, "fisId": d["fisId"]})
            self._bekle(lambda x: x["aktifSayfa"] == hedef and x["ajax"] == 0 and not x["degisiklik"],
                        f"{hedef}. sayfanın yüklenmesi", 30)
            self.p.wait_for_timeout(300)                  # FisCagirArka 50ms focus zamanlayıcısı bitsin

    # ---- ana akış -------------------------------------------------------------
    def _son_saglama(self, girdiler: list, beklenen_toplam: Decimal) -> dict:
        d = self._bakiye_dogrula(beklenen_toplam, "Son sağlama")
        if not d["sayfali"]:
            b = [r for r in d["satirlar"] if r["hesapno"] == self.hb and r["detayid"]]
            a = [r for r in d["satirlar"] if r["hesapno"] == self.ha and r["detayid"]]
            if len(b) != len(girdiler) or len(a) != len(girdiler):
                raise TahsilatHatasi(f"Son sağlama: ekranda {len(b)}/{len(a)} dolu satır, beklenen {len(girdiler)}.")
            if sum((tr_decimal(r["borc"]) for r in b), Decimal("0")) != beklenen_toplam:
                raise TahsilatHatasi(f"Son sağlama: {self.ayar.th_borc} satırlarının toplamı beklenenle eşleşmiyor.")
        return d

    def calistir(
        self,
        girdiler: list,
        tarih: str,
        beklenen_toplam: Decimal,
        oto_kaydet: bool,
        *,
        fis_tarihi_guncelle: bool = False,
        manuel_siralar: set[int] | None = None,
    ) -> TahsilatSonucu:
        s = self.sonuc
        s.toplam_kisi = len(girdiler)
        self._fis_tarihi_guncelle = bool(fis_tarihi_guncelle)
        manuel_set = set(manuel_siralar or ())
        if getattr(self.ayar, "coklu_dekont_modu", False):
            tarihler = [k.islem_tarihi for k, _ in girdiler if getattr(k, "islem_tarihi", None)]
            if len(set(tarihler)) > 1:
                tarih = en_kucuk_tarih_sec(tarihler)
        self._tarih = tarih
        yazilan: list = []
        toplam = Decimal("0.00")
        hedef_toplam = beklenen_toplam
        try:
            self._dogrula_girdi(girdiler, tarih, beklenen_toplam)
            self._baslangic_kontrolu(tarih)
            gecerli_girdiler = []
            for k, dh in girdiler:
                uyusmazlik = isim_kod_dogrula(k, dh, manuel_onayli=(k.sira in manuel_set))
                if uyusmazlik:
                    self.log(f"⛔ ATLANDI (#{k.sira}): {uyusmazlik}")
                    self.olay("th_durum", k.sira, "İSİM/KOD UYUŞMAZLIĞI (Atlandı)", "hata")
                    s.atlananlar.append(f"#{k.sira} {k.ad_soyad} ({k.uye_must_no or k.ortak_kodu}): {uyusmazlik}")
                    hedef_toplam -= k.tutar
                    continue
                gecerli_girdiler.append((k, dh))
            if not gecerli_girdiler:
                s.mesaj = f"{self.FIS_ADI}: tüm kayıtlar isim/kod uyuşmazlığı nedeniyle güvenli şekilde atlandı."
                return s
            self._fis_baslat(tarih)
            parca = int(self.ayar.parca_kisi or 0)
            for i, (k, dh) in enumerate(gecerli_girdiler):
                self._dur_kontrol()
                if parca and i and i % parca == 0:
                    self._ara_kayit(toplam, i)
                    for k0, _dh in yazilan[i - parca:i]:
                        self.olay("th_durum", k0.sira, "Yazıldı · ara kayıt yapıldı", "ok")
                    self._devam_hazirla()
                self._kisi_yaz(k, dh)
                yazilan.append((k, dh))
                toplam += k.tutar
                s.yazilan, s.yazilan_toplam = len(yazilan), toplam
                self.olay("th_durum", k.sira, "Yazıldı", "ok")
                self.log(f"✔ {len(yazilan)}/{len(gecerli_girdiler)} {k.ad_soyad or dh.ACIKLAMA} → {dh.KOD}  {tl(k.tutar)} TL")

            # ---- sağlama + son #FisAciklamasi doğrulaması ----
            self._dur_kontrol()
            d = self._son_saglama(yazilan, hedef_toplam)
            fis_aciklama = self._aciklama_dogrula(tarih, zorunlu_yenile=True)
            self.log(f"Son sağlama TAMAM: Borç {d['borcTop']} = Alacak {d['alacakTop']}, bakiye 0,00 "
                     f"(#FisAciklamasi: {fis_aciklama}).")

            if oto_kaydet:
                eski_id = self._durum()["fisId"]
                self.log("Otomatik Kaydet açık: Kaydet() çağrılıyor...")
                d_son = self._kaydet("Son kayıt")
                s.kaydedildi = True
                if getattr(self.ayar, "oto_sablon_kaydet", False):
                    self.log("Otomatik Şablon Kaydet açık: kaydedilen fiş TOKBYS'de örnek şablon olarak kaydediliyor...")
                    try:
                        if d_son["islemTuru"] == "Yeni":
                            self._onceki_fisi_ac(eski_id)
                        else:
                            self.p.wait_for_timeout(300)
                        self._sablon_olarak_kaydet(fis_aciklama)
                        s.sablon_kaydedildi = True
                        s.sablon_adi = fis_aciklama
                        self.log(f"Örnek şablon oluşturuldu: '{fis_aciklama}'.")
                        aktif_fis_id = self._durum().get("fisId") or eski_id
                        self._fis_sil(aktif_fis_id)
                        s.fis_silindi = True
                        self.log(f"Şablon oluşturulduktan sonra fiş silindi ({aktif_fis_id}).")
                        self._yeni_fis_ac()
                    except Exception as e_sablon:
                        if s.sablon_kaydedildi and not s.fis_silindi:
                            uyari = f"Şablon oluşturuldu ancak kaydedilen fiş silinemedi: {e_sablon}"
                        else:
                            uyari = f"Fiş kaydedildi ancak örnek şablon oluşturulamadı: {e_sablon}"
                        s.uyarilar.append(uyari)
                        self.log("UYARI: " + uyari)
                ek_sablon = (
                    f" ve '{s.sablon_adi}' örnek şablonu oluşturularak fiş silindi"
                    if (s.sablon_kaydedildi and s.fis_silindi)
                    else (f" ve '{s.sablon_adi}' örnek şablonu oluşturuldu" if s.sablon_kaydedildi else "")
                )
                s.mesaj = (f"{self.FIS_ADI} fişi dolduruldu, KAYDEDİLDİ{ek_sablon} "
                           f"({len(yazilan)} kişi, {tl(toplam)} TL).")
            else:
                s.mesaj = (f"{self.FIS_ADI} fişi eksiksiz dolduruldu ve bakiye 0,00. "
                           "Ekrandan kontrol edip Kaydet'e basabilirsiniz.")
            if s.atlananlar:
                s.mesaj += f" ({len(s.atlananlar)} kayıt uyuşmazlık nedeniyle atlandı.)"
            return s
        except IslemDurduruldu:
            s.durduruldu = True
            s.mesaj = (f"⛔ Acil durdurma: {len(yazilan)}/{len(girdiler)} kişi yazıldı. Fiş ekranda KAYDEDİLMEDEN "
                       f"duruyor; kontrol edin.")
            return s
        except TahsilatHatasi as e:
            raise TahsilatHatasi(f"{e}\n\nİlerleme: {len(yazilan)}/{len(girdiler)} kişi yazıldı "
                                 f"({tl(toplam)} TL), {s.ara_kayit} ara kayıt yapıldı. Ekranı kontrol edin.") from e
        except Exception as e:  # noqa: BLE001
            self.log(f"Beklenmeyen hata detayı: {type(e).__name__}: {e}")
            raise TahsilatHatasi(
                f"İşlem sırasında beklenmeyen bir sorun oluştu.\n\n"
                f"İlerleme: {len(yazilan)}/{len(girdiler)} kişi yazıldı "
                f"({tl(toplam)} TL), {s.ara_kayit} ara kayıt yapıldı. Ekranı kontrol edin."
            ) from e

    @staticmethod
    def _dogrula_girdi(girdiler: list, tarih: str, beklenen_toplam: Decimal) -> None:
        if not girdiler:
            raise TahsilatHatasi("Yazılacak kayıt yok.")
        if not re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", tarih or ""):
            raise TahsilatHatasi(f"İşlem tarihi GG.AA.YYYY biçiminde olmalı: {tarih!r}")
        for k, dh in girdiler:
            if dh is None or not dh.ID or not dh.KOD:
                raise TahsilatHatasi(f"{k.ad_soyad}: ortak eşleşmesi eksik.")
            if k.tutar <= 0 or k.atlandi:
                raise TahsilatHatasi(f"{k.ad_soyad}: tutar 0 veya atlanmış kayıt fişe gönderilemez.")
        if sum((k.tutar for k, _ in girdiler), Decimal("0.00")) != beklenen_toplam:
            raise TahsilatHatasi("Girdi toplamı beklenen toplamla eşleşmiyor.")

    def _baslangic_kontrolu(self, tarih: str) -> None:
        d = self._durum()
        if d["islemTuru"] != "Yeni":
            raise TahsilatHatasi(f"Fiş ekranı 'Yeni Fiş' durumunda olmalı (şu an: {d['islemTuru']}). "
                                 f"Fiş İşlemleri penceresinde yeni boş fiş açıp tekrar deneyin.")
        if not d["duzenlenecek"]:
            raise TahsilatHatasi("Fiş ekranı düzenlemeye kapalı (sorgulama modu).")
        fis_turu = str(d.get("fisTuru") or "").strip()
        fis_turu_ad = str(d.get("fisTuruAd") or "").strip()
        if fis_turu in ("3", "4") or (fis_turu_ad and "mahsup" not in fis_turu_ad.lower()):
            raise TahsilatHatasi(
                f"Açık fiş türü '{fis_turu_ad or fis_turu}'. "
                f"Lütfen TOKBYS'de 'Mahsup Fişi' açıp tekrar deneyin."
            )
        if any(r["detayid"] or r["hesapid"] for r in d["satirlar"]):
            raise TahsilatHatasi("Yeni fişte zaten hesap girilmiş satırlar var; boş bir yeni fiş açın.")
        if d["tarih"] and d["tarih"] != tarih and not self._fis_tarihi_guncelle:
            self.log(f"UYARI: Fiş tarihi {d['tarih']} (liste işlem tarihi {tarih}).")


# ---------------------------------------------------------------------------
# FAZ 3 — Komisyon (KOM) fişi otomasyonu (şablonsuz)
# ---------------------------------------------------------------------------

_JS_BANKA_DETAY_SEC = r"""(a) => new Promise((resolve, reject) => {
    const tr = document.querySelectorAll('#FisDetaylari tr')[a.idx];
    if (!tr) { reject(new Error('Banka satırı bulunamadı: ' + a.idx)); return; }
    const hedef = String(a.kod).replace(/^0+/, '');
    const mevcutNo = (tr.getAttribute('detayhesapno') || '').replace(/^0+/, '');
    if (tr.getAttribute('detayhesapid') && mevcutNo === hedef) {
        resolve({ ID: tr.getAttribute('detayhesapid'), KOD: tr.getAttribute('detayhesapno'),
                  ACIKLAMA: tr.getAttribute('detayhesapadi') || '' });
        return;
    }
    const tipsAttr = tr.getAttribute('DetayHesapTip') || tr.getAttribute('detayhesaptip') || '5';
    const tips = tipsAttr ? tipsAttr.split(';').filter(Boolean) : ['5'];
    const sec = (nesne) => {
        HesapAktarilacakSatirIndex = a.idx;
        DetayHesapSec(String(nesne.ID), {
            ID: String(nesne.ID), KOD: String(nesne.KOD),
            ACIKLAMA: String(nesne.ACIKLAMA || ''), TIP: Number(nesne.TIP || 5)
        });
        if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
        FisHareketVar();
        resolve({ ID: String(nesne.ID), KOD: String(nesne.KOD), ACIKLAMA: String(nesne.ACIKLAMA || '') });
    };
    const govde = { hesapKod: String(a.kod), firmaYilId: FirmaYilId, firmaId: FirmaId, tips: tips };
    jQuery.ajax({
        type: 'post', url: 'Default.aspx/DetayHesapBulTus',
        contentType: 'application/json; charset=utf8;',
        data: jQuery.toJSON ? jQuery.toJSON(govde) : JSON.stringify(govde),
        dataType: 'json',
        success: function (msg) {
            const liste = (msg && msg.d) ? msg.d : [];
            const eslesen = liste.filter(x => String(x.KOD || '').replace(/^0+/, '') === hedef);
            if (eslesen.length === 1) { sec(eslesen[0]); return; }
            if (liste.length === 1) { sec(liste[0]); return; }
            const v2 = { firmaId: FirmaId, firmaYilId: FirmaYilId, kod: String(a.kod), aciklama: '',
                         grup: '', tip: tips[0] || '5', sayfa: 1, sayfalamaAdeti: 50 };
            jQuery.ajax({
                type: 'post', url: 'Default.aspx/DetayHesapListesi',
                contentType: 'application/json; charset=utf8;',
                data: jQuery.toJSON ? jQuery.toJSON(v2) : JSON.stringify(v2),
                dataType: 'html',
                success: function (htmlStr) {
                    const re = /DetayHesapSec\(\s*['"]?([^'",)]+)['"]?\s*,\s*\{([^}]+)\}\s*\)/g;
                    let m, adaylar = [];
                    while ((m = re.exec(htmlStr)) !== null) {
                        const obj = m[2];
                        const al = k => {
                            const r = new RegExp(k + "\\s*:\\s*['\"]?([^'\",}]+)['\"]?", "i").exec(obj);
                            return r ? r[1].trim() : '';
                        };
                        adaylar.push({ ID: al('ID') || m[1], KOD: al('KOD'), ACIKLAMA: al('ACIKLAMA'), TIP: al('TIP') || 5 });
                    }
                    const tam = adaylar.filter(x => String(x.KOD).replace(/^0+/, '') === hedef);
                    if (tam.length >= 1) { sec(tam[0]); return; }
                    if (adaylar.length === 1) { sec(adaylar[0]); return; }
                    reject(new Error('Banka hesabı için Detay Hesap (' + a.kod + ') bulunamadı.'));
                },
                error: function (x) { reject(new Error('DetayHesapListesi HTTP ' + (x ? x.status : '?'))); }
            });
        },
        error: function (x) { reject(new Error('DetayHesapBulTus HTTP ' + (x ? x.status : '?'))); }
    });
})"""

_JS_BAKIYE_AKTAR = r"""(idx) => {
    const tr = document.querySelectorAll('#FisDetaylari tr')[idx];
    if (!tr || !tr.getAttribute('hesapid')) throw new Error('Bakiye aktarılacak satır bulunamadı: ' + idx);
    if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
    SatirHesapKontrol(tr);
    HesapAktarilacakSatirIndex = idx;
    const borcEl = tr.querySelector("input[tip='Borc']");
    const alacakEl = tr.querySelector("input[tip='Alacak']");
    if (borcEl) borcEl.setAttribute('deger', '');
    if (alacakEl) alacakEl.setAttribute('deger', '');
    FisToplamHesaplamalari();
    FisBakiyesiniIslemSatirinaAktar();
    FisHareketVar();
    return {
        aktif: HesapAktarilacakSatirIndex,
        borc: borcEl ? borcEl.value : '',
        alacak: alacakEl ? alacakEl.value : ''
    };
}"""


class KomisyonMotoru(TahsilatMotoru):
    """
    Komisyon (KOM) fişi (şablonsuz):
      1. Hesapları (banka 102.01.002, gelir 600.01) HesapKodBul/HesapBul ile çözer, #FisAciklamasi'na tarihi yazar.
      2. 1. satır: banka hesabı (Borç 0,00) + Detay Hesap '4' (tip 5, 004 MEVDUAT HE...).
      3. Her üye için 1 satır: gelir hesabı (600.01), Alacak = komisyon tutarı, Detay = üyenin ortak bilgisi.
      4. Sonda 1. satıra FisBakiyesiniIslemSatirinaAktar() ile tüm üyelerin toplamı Borç olarak aktarılır;
         bakiye 0,00 ve toplam = liste toplamı doğrulanır.
      Ayarlar'da 'parça kişi' > 0 ise her N kişide ara kayıt (parçalı fiş) yapılır.
    """

    FIS_ADI = "Komisyon"
    FIS_TIPI = "KOM"

    def _hesap_kodlari(self) -> list[str]:
        return [self.ayar.kom_banka, self.ayar.kom_gelir]

    def _birinci_sayfaya_git(self) -> None:
        d = self._durum()
        if not d["sayfali"] or d["aktifSayfa"] == 1:
            return
        self.log(f"Fiş sayfalı: {d['aktifSayfa']}. sayfadan 1. sayfaya dönülüyor...")
        self.p.evaluate(_JS_SAYFA_GEC, {"sayfa": 1, "fisId": d["fisId"]})
        self._bekle(lambda x: x["aktifSayfa"] == 1 and x["ajax"] == 0 and not x["degisiklik"],
                    "1. sayfanın yüklenmesi", 30)
        self.p.wait_for_timeout(300)                      # FisCagirArka 50ms focus zamanlayıcısı bitsin

    def _banka_detay_sec(self, idx: int = 1) -> None:
        r0 = self.p.evaluate(_JS_SATIR_OKU, idx)
        if not r0 or r0["hesapno"] != self.hbanka:
            raise TahsilatHatasi(f"1. satır {self.ayar.kom_banka} (banka) değil: {r0}")
        kod = self.ayar.kom_banka_detay.strip()
        bilgi = self.p.evaluate(_JS_BANKA_DETAY_SEC, {"idx": idx, "kod": kod})
        self._ajax_bekle()
        r = self.p.evaluate(_JS_SATIR_OKU, idx)
        if not r["detayid"] or (r["detayno"].lstrip("0") or "0") != (kod.lstrip("0") or "0"):
            raise TahsilatHatasi(f"1. satır ({self.ayar.kom_banka}) Detay Hesap '{kod}' seçilemedi "
                                 f"(okunan: {r['detayno']!r}).")
        self.log(f"1. satır ({self.ayar.kom_banka}) Detay Hesap seçildi: "
                 f"{r['detayno']} {(bilgi or {}).get('ACIKLAMA', '')}".strip())

    def _banka_bakiye_dengele(self, beklenen_toplam: Decimal, bagla: str) -> dict:
        self._birinci_sayfaya_git()
        r0 = self.p.evaluate(_JS_SATIR_OKU, 1)
        if not r0 or r0["hesapno"] != self.hbanka or not r0["detayid"]:
            raise TahsilatHatasi(f"{bagla}: 1. satırda {self.ayar.kom_banka} (detay {self.ayar.kom_banka_detay}) "
                                 f"banka hesabı bulunamadı.")
        self.log(f"{bagla}: 1. satıra ({self.ayar.kom_banka}) bakiye aktarılıyor ({tl(beklenen_toplam)} TL)...")
        self.p.evaluate(_JS_BAKIYE_AKTAR, 1)
        self._ajax_bekle()
        r1 = self.p.evaluate(_JS_SATIR_OKU, 1)
        if r1["borc"] != tl(beklenen_toplam) or r1["alacak"] != "0,00":
            raise TahsilatHatasi(
                f"{bagla}: 1. satır ({self.ayar.kom_banka}) Borç {r1['borc']!r} / Alacak {r1['alacak']!r}, "
                f"beklenen Borç {tl(beklenen_toplam)!r} / Alacak '0,00'.")
        return self._bakiye_dogrula(beklenen_toplam, bagla)

    def _fis_baslat(self, tarih: str) -> None:
        super()._fis_baslat(tarih)
        self._satir_ekle(self.ayar.kom_banka, self.ayar.kom_aciklama, Decimal("0.00"), Decimal("0.00"), None)
        self._banka_detay_sec(1)

    def _kisi_yaz(self, k, dh: DetayHesap) -> None:
        self._satir_ekle(self.ayar.kom_gelir, self.ayar.kom_aciklama, Decimal("0.00"), k.tutar, dh)

    def _fis_dogrula(self, eski_id: str, toplam: Decimal, kisi: int, bagla: str) -> dict:
        d = self._durum()
        if d["islemTuru"] != "Guncelleme" or not d["duzenlenecek"]:
            raise TahsilatHatasi(f"{bagla}: fiş güncelleme modunda açılmadı (mod={d['islemTuru']}, "
                                 f"düzenlenebilir={d['duzenlenecek']}).")
        if eski_id and d["fisId"] and d["fisId"] != eski_id:
            raise TahsilatHatasi(f"{bagla}: açılan fiş ({d['fisId']}) az önce kaydedilen fiş ({eski_id}) değil!")
        if d["borcTop"] != tl(toplam) or d["alacakTop"] != tl(toplam):
            raise TahsilatHatasi(f"{bagla}: yüklenen fiş toplamı Borç {d['borcTop']} / Alacak {d['alacakTop']}, "
                                 f"beklenen {tl(toplam)}.")
        if not d["sayfali"]:
            banka = [r for r in d["satirlar"] if r["hesapno"] == self.hbanka and r["detayid"]]
            kom = [r for r in d["satirlar"] if r["hesapno"] == self.hgelir and r["detayid"]]
            if len(banka) != 1 or len(kom) != kisi:
                raise TahsilatHatasi(f"{bagla}: yüklenen fişte {len(banka)} adet {self.ayar.kom_banka} / {len(kom)} "
                                     f"adet {self.ayar.kom_gelir} dolu satır var, beklenen 1 / {kisi}.")
        return d

    def _ara_kayit(self, toplam: Decimal, kisi: int) -> None:
        self._banka_bakiye_dengele(toplam, "Ara kayıt öncesi")
        if self._tarih:
            self._aciklama_dogrula(self._tarih)
        d0 = self._durum()
        eski_id = d0["fisId"]
        self.log(f"Ara kayıt: Kaydet() çağrılıyor ({kisi} kişi, {tl(toplam)} TL)...")
        d = self._kaydet("Ara kayıt")
        self.sonuc.ara_kayit += 1
        if d["islemTuru"] == "Yeni":
            self._onceki_fisi_ac(eski_id)
        else:
            self.p.wait_for_timeout(300)                      # FisCagirArka 50ms focus zamanlayıcısı bitsin
            self.log("Fiş aynı ekranda yeniden yüklendi (güncelleme).")
        if self._tarih:
            self._aciklama_dogrula(self._tarih)
        self._fis_dogrula(eski_id, toplam, kisi, "Ara kayıt sonrası")
        self.log(f"Ara kayıt tamam; komisyon fişi {kisi} kişiyle yeniden yüklendi.")

    def _son_saglama(self, girdiler: list, beklenen_toplam: Decimal) -> dict:
        d = self._banka_bakiye_dengele(beklenen_toplam, "Son sağlama")
        if not d["sayfali"]:
            banka = [r for r in d["satirlar"] if r["hesapno"] == self.hbanka and r["detayid"]]
            kom = [r for r in d["satirlar"] if r["hesapno"] == self.hgelir and r["detayid"]]
            if len(banka) != 1 or len(kom) != len(girdiler):
                raise TahsilatHatasi(
                    f"Son sağlama: ekranda {len(banka)} adet {self.ayar.kom_banka} ve {len(kom)} adet "
                    f"{self.ayar.kom_gelir} dolu satır, beklenen 1 ve {len(girdiler)}.")
            if sum((tr_decimal(r["alacak"]) for r in kom), Decimal("0")) != beklenen_toplam:
                raise TahsilatHatasi(f"Son sağlama: {self.ayar.kom_gelir} satırlarının Alacak toplamı "
                                     f"beklenenle eşleşmiyor.")
        return d


# ---------------------------------------------------------------------------
# FAZ 4 — Normal Takip (TAKIP) ve Takip Tahsilatı (TKTH) fişi otomasyonu
# ---------------------------------------------------------------------------

def takip_aciklama(dh: DetayHesap, ad_soyad: str = "") -> str:
    """Normal Takip satır açıklaması: 'TAKİP {ortak_no_sifirsiz} {AD SOYAD}'."""
    no = (dh.KOD or "").lstrip("0") or "0"
    ad = tr_upper((ad_soyad or dh.ACIKLAMA or "").strip())
    return f"TAKİP {no} {ad}".strip()


def tkth_aciklama(dh: DetayHesap, ad_soyad: str = "") -> str:
    """Takip Tahsilatı satır açıklaması: 'TK.TH.{ortak_no_sifirsiz} {AD SOYAD}'."""
    no = (dh.KOD or "").lstrip("0") or "0"
    ad = tr_upper((ad_soyad or dh.ACIKLAMA or "").strip())
    return f"TK.TH.{no} {ad}".strip()


def tkth_faiz_bol(odeme: Decimal, kalan_borc: Decimal) -> tuple[Decimal, Decimal]:
    """
    Takip Tahsilatı faiz bölme kuralı (strict Decimal):
      - odeme <= 0                -> (0.00, 0.00)
      - kalan_borc <= 0           -> (0.00, odeme)                [120.02.001 açılmaz, tamamı 649.01]
      - odeme <= kalan_borc       -> (odeme, 0.00)                [649.01 açılmaz, tamamı 120.02.001]
      - odeme > kalan_borc > 0    -> (kalan_borc, odeme - kalan)  [borç sıfırlanır, kalanı 649.01]
    """
    kurus = Decimal("0.01")
    sifir = Decimal("0.00")
    od = odeme.quantize(kurus)
    kb = max(sifir, kalan_borc.quantize(kurus))
    if od <= sifir:
        return (sifir, sifir)
    if kb == sifir:
        return (sifir, od)
    if od <= kb:
        return (od, sifir)
    return (kb, (od - kb).quantize(kurus))


_JS_BANKA_DETAY_COZ = r"""(a) => new Promise((resolve, reject) => {
    const hedef = String(a.kod).replace(/^0+/, '') || '0';
    const tips = (a.tips && a.tips.length) ? a.tips.map(String).filter(Boolean) : ['5'];
    const govde = { hesapKod: String(a.kod), firmaYilId: FirmaYilId, firmaId: FirmaId, tips: tips };
    const hazirla = (x) => ({
        ID: String(x.ID),
        KOD: String(x.KOD || ''),
        ACIKLAMA: String(x.ACIKLAMA || ''),
        TIP: String(x.TIP || tips[0] || '5')
    });
    jQuery.ajax({
        type: 'post', url: 'Default.aspx/DetayHesapBulTus',
        contentType: 'application/json; charset=utf8;',
        data: jQuery.toJSON ? jQuery.toJSON(govde) : JSON.stringify(govde),
        dataType: 'json',
        success: function (msg) {
            const liste = (msg && msg.d) ? msg.d : [];
            const eslesen = liste.filter(x => (String(x.KOD || '').replace(/^0+/, '') || '0') === hedef);
            if (eslesen.length >= 1) { resolve(hazirla(eslesen[0])); return; }
            if (liste.length === 1) { resolve(hazirla(liste[0])); return; }
            const v2 = { firmaId: FirmaId, firmaYilId: FirmaYilId, kod: String(a.kod), aciklama: '',
                         grup: '', tip: tips[0] || '5', sayfa: 1, sayfalamaAdeti: 50 };
            jQuery.ajax({
                type: 'post', url: 'Default.aspx/DetayHesapListesi',
                contentType: 'application/json; charset=utf8;',
                data: jQuery.toJSON ? jQuery.toJSON(v2) : JSON.stringify(v2),
                dataType: 'html',
                success: function (htmlStr) {
                    const re = /DetayHesapSec\(\s*['"]?([^'",)]+)['"]?\s*,\s*\{([^}]+)\}\s*\)/g;
                    let m, adaylar = [];
                    while ((m = re.exec(htmlStr)) !== null) {
                        const obj = m[2];
                        const al = k => {
                            const r = new RegExp(k + "\\s*:\\s*['\"]?([^'\",}]+)['\"]?", "i").exec(obj);
                            return r ? r[1].trim() : '';
                        };
                        adaylar.push({ ID: al('ID') || m[1], KOD: al('KOD'), ACIKLAMA: al('ACIKLAMA'), TIP: al('TIP') || tips[0] || '5' });
                    }
                    const tam = adaylar.filter(x => (String(x.KOD || '').replace(/^0+/, '') || '0') === hedef);
                    if (tam.length >= 1) { resolve(hazirla(tam[0])); return; }
                    if (adaylar.length === 1) { resolve(hazirla(adaylar[0])); return; }
                    reject(new Error('Banka Detay Hesap (' + a.kod + ') bulunamadı.'));
                },
                error: function (x) { reject(new Error('DetayHesapListesi HTTP ' + (x ? x.status : '?'))); }
            });
        },
        error: function (x) { reject(new Error('DetayHesapBulTus HTTP ' + (x ? x.status : '?'))); }
    });
})"""

_JS_DETAY_BAKIYE_OKU = r"""(a) => new Promise((resolve, reject) => {
    const govde = {
        firmaId: FirmaId,
        firmaYilId: FirmaYilId,
        hesapId: String(a.hesapId),
        detayHesapId: String(a.detayHesapId)
    };
    jQuery.ajax({
        type: 'post',
        url: 'Default.aspx/HesapBilgi',
        contentType: 'application/json; charset=utf8;',
        data: jQuery.toJSON ? jQuery.toJSON(govde) : JSON.stringify(govde),
        dataType: 'json',
        success: function (msg) {
            const d = (msg && msg.d) ? msg.d : {};
            const dh = d.DetayHesap || {};
            const varMi = dh && dh.ID != null;
            const bakNum = varMi && dh.BAKIYE != null ? Number(dh.BAKIYE) : 0;
            try {
                if (typeof jQuery !== 'undefined') {
                    if (d.Hesap) {
                        jQuery('#FBHesap').html((d.Hesap.HESAPKOD || '') + ' - ' + (d.Hesap.HESAPAD || ''));
                    }
                    if (varMi) {
                        jQuery('#FBDetayHesap').html((dh.KOD || '') + ' ' + (dh.ACIKLAMA || ''));
                        if (typeof Number.prototype.formatMoney === 'function') {
                            jQuery('#FBDetayBorcB').html(bakNum > 0 ? bakNum.formatMoney(2, ',', '.') : '0,00');
                            jQuery('#FBDetayAlacakB').html(bakNum < 0 ? (bakNum * -1).formatMoney(2, ',', '.') : '0,00');
                        }
                    } else {
                        jQuery('#FBDetayHesap').html('&nbsp;');
                        jQuery('#FBDetayBorcB').html('0,00');
                        jQuery('#FBDetayAlacakB').html('0,00');
                    }
                }
            } catch (e) {}
            resolve({
                bulundu: !!varMi,
                detayId: varMi ? String(dh.ID) : '',
                kod: varMi ? String(dh.KOD || '') : '',
                aciklama: varMi ? String(dh.ACIKLAMA || '') : '',
                bakiye: varMi ? bakNum.toFixed(2) : '0.00',
                borcBakiye: (varMi && bakNum > 0) ? bakNum.toFixed(2) : '0.00',
                alacakBakiye: (varMi && bakNum < 0) ? (bakNum * -1).toFixed(2) : '0.00',
                domBorc: (document.getElementById('FBDetayBorcB') || {}).textContent || '',
                domAlacak: (document.getElementById('FBDetayAlacakB') || {}).textContent || ''
            });
        },
        error: function (x) {
            reject(new Error('HesapBilgi HTTP ' + (x ? x.status : '?')));
        }
    });
})"""


class TakipMotoru(TahsilatMotoru):
    """
    Normal Takip (TAKIP) ve Takip Tahsilatı (TKTH) fiş motoru.
    KRİTİK KURALLAR:
      - KOM kayıtlarını ASLA kabul etmez (ayrı Mahsup Fişine girilir).
      - Her zaman önce TÜM Normal Takip (TAKIP) kayıtlarını, ardından TÜM Takip Tahsilatı (TKTH) kayıtlarını yazar.
      - Tüm parasal hesaplar Decimal ile yapılır.
    """

    FIS_ADI = "Takip"
    FIS_TIPI = "TAKİP"

    def __init__(self, p, dialoglar: list, log=print, durdur: threading.Event | None = None, olay=None,
                 ayar: Ayarlar | None = None):
        super().__init__(p, dialoglar, log, durdur, olay, ayar)
        self._aktif_girdiler: list = []
        self._banka_detaylar: dict[tuple[str, str], DetayHesap] = {}
        self._fis_ici_12002001_delta: dict[str, Decimal] = {}

    @staticmethod
    def _guclendirme_kalemleri(k: Kayit) -> list[Decimal]:
        kurus = Decimal("0.01")
        sifir = Decimal("0.00")
        if k.guclendirme_kalemleri:
            return [x.quantize(kurus) for x in k.guclendirme_kalemleri if x > sifir]
        if k.guclendirme > sifir:
            return [k.guclendirme.quantize(kurus)]
        return []

    @staticmethod
    def _dogrula_girdi(girdiler: list, tarih: str, beklenen_toplam: Decimal) -> None:
        if not girdiler:
            raise TahsilatHatasi("Yazılacak takip kaydı yok.")
        if not re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", tarih or ""):
            raise TahsilatHatasi(f"İşlem tarihi GG.AA.YYYY biçiminde olmalı: {tarih!r}")
        kurus = Decimal("0.01")
        sifir = Decimal("0.00")
        for k, dh in girdiler:
            if k.txn not in ("TAKIP", "TKTH"):
                raise TahsilatHatasi(
                    "Takip fişine yalnızca TAKIP ve TKTH kayıtları yazılabilir; "
                    "KOM kayıtları ayrı fişe girilmelidir."
                )
            if dh is None or not dh.ID or not dh.KOD:
                raise TahsilatHatasi(f"{k.ad_soyad}: ortak eşleşmesi eksik.")
            if k.atlandi or k.tutar <= sifir:
                raise TahsilatHatasi(f"{k.ad_soyad}: tutar 0 veya atlanmış kayıt fişe gönderilemez.")
            if k.anapara < sifir or k.guclendirme < sifir or k.faiz < sifir:
                raise TahsilatHatasi(f"{k.ad_soyad}: anapara, güçlendirme veya faiz negatif olamaz.")
            if k.guclendirme_kalemleri:
                if any(x < sifir for x in k.guclendirme_kalemleri):
                    raise TahsilatHatasi(f"{k.ad_soyad}: güçlendirme kalemi negatif olamaz.")
                kalem_top = sum(k.guclendirme_kalemleri, sifir).quantize(kurus)
                if kalem_top != k.guclendirme.quantize(kurus):
                    raise TahsilatHatasi(
                        f"{k.ad_soyad}: güçlendirme kalemleri toplamı ({tl(kalem_top)}) ≠ "
                        f"güçlendirme ({tl(k.guclendirme)})."
                    )
            bek_toplam = (k.anapara + k.guclendirme + k.faiz).quantize(kurus)
            if bek_toplam != k.tutar.quantize(kurus):
                raise TahsilatHatasi(
                    f"{k.ad_soyad}: anapara + güçlendirme + faiz toplamı ({tl(bek_toplam)}) ≠ tutar ({tl(k.tutar)})."
                )
        if sum((k.tutar for k, _ in girdiler), sifir) != beklenen_toplam:
            raise TahsilatHatasi("Girdi toplamı beklenen toplamla eşleşmiyor.")

    def _hesap_kodlari(self) -> list[str]:
        kodlar: list[str] = []

        def _ekle(kod: str) -> None:
            if kod and kod not in kodlar:
                kodlar.append(kod)

        for k, _ in self._aktif_girdiler:
            if k.anapara > Decimal("0.00"):
                _ekle(self.ayar.takip_bloke_sermaye)
                _ekle(self.ayar.takip_bloke_takip)
            if k.guclendirme > Decimal("0.00"):
                _ekle(self.ayar.takip_guclendirme_fonu)
                _ekle(self.ayar.takip_guclendirme_takip)
            if k.faiz > Decimal("0.00"):
                _ekle(self.ayar.takip_vadesiz_mevduat)
                _ekle(self.ayar.takip_mevduat_alacagi)
                if k.txn == "TKTH":
                    _ekle(self.ayar.takip_gecmis_faiz)
        return kodlar

    def _banka_detay_coz(self, hesap_kodu: str, detay_kodu: str) -> DetayHesap:
        hk = hesap_rakamlari(hesap_kodu)
        hedef = (detay_kodu or "").strip().lstrip("0") or "0"
        anahtar = (hk, hedef)
        if anahtar in self._banka_detaylar:
            return self._banka_detaylar[anahtar]
        tips_attr = (self.hesaplar[hk].get("DETAYHESAPTIP") or "5").strip()
        tips = [t for t in tips_attr.split(";") if t] or ["5"]
        bilgi = self.p.evaluate(_JS_BANKA_DETAY_COZ, {"kod": detay_kodu.strip(), "tips": tips})
        self._ajax_bekle()
        if not bilgi or not bilgi.get("ID"):
            raise TahsilatHatasi(f"{hesap_kodu} için Detay Hesap '{detay_kodu}' bulunamadı.")
        bulunan_kod = (str(bilgi.get("KOD") or "").lstrip("0") or "0")
        if bulunan_kod != hedef:
            raise TahsilatHatasi(
                f"{hesap_kodu} için beklenen detay '{detay_kodu}', dönen '{bilgi.get('KOD')}'."
            )
        dh = DetayHesap(
            ID=str(bilgi["ID"]),
            KOD=str(bilgi["KOD"]),
            ACIKLAMA=str(bilgi.get("ACIKLAMA") or ""),
            TIP=int(bilgi.get("TIP") or 5),
        )
        self._banka_detaylar[anahtar] = dh
        self.log(f"Banka detay çözüldü: {hesap_kodu} -> {dh.KOD} {dh.ACIKLAMA}".strip())
        return dh

    def _detay_borc_bakiyesi_oku(self, hesap_kodu: str, dh: DetayHesap) -> Decimal:
        hk = hesap_rakamlari(hesap_kodu)
        hesap_id = self.hesaplar[hk]["HESAPID"]
        res = self.p.evaluate(_JS_DETAY_BAKIYE_OKU, {"hesapId": hesap_id, "detayHesapId": str(dh.ID)})
        self._ajax_bekle()
        if not isinstance(res, dict):
            raise TahsilatHatasi(f"{hesap_kodu} / {dh.KOD} bakiye bilgisi okunamadı.")
        ham_borc = res.get("borcBakiye")
        if ham_borc not in (None, ""):
            try:
                borc_bak = Decimal(str(ham_borc)).quantize(Decimal("0.01"))
            except InvalidOperation as e:
                raise TahsilatHatasi(f"Geçersiz bakiye değeri: {ham_borc!r}") from e
        else:
            borc_bak = tr_decimal(str(res.get("domBorc") or "0,00"))
        delta = self._fis_ici_12002001_delta.get(str(dh.ID), Decimal("0.00"))
        kalan = (borc_bak + delta).quantize(Decimal("0.01"))
        return max(Decimal("0.00"), kalan)

    def _takip_yaz(self, k: Kayit, dh: DetayHesap) -> None:
        sifir = Decimal("0.00")
        aciklama = takip_aciklama(dh, k.ad_soyad)
        if k.anapara > sifir:
            dh_bloke = self._banka_detay_coz(self.ayar.takip_bloke_sermaye, self.ayar.takip_bloke_sermaye_detay)
            self._satir_ekle(self.ayar.takip_bloke_sermaye, aciklama, sifir, k.anapara, dh_bloke)
            self._satir_ekle(self.ayar.takip_bloke_takip, aciklama, k.anapara, sifir, dh)
        guc_kalemleri = self._guclendirme_kalemleri(k)
        if guc_kalemleri:
            dh_guc = self._banka_detay_coz(self.ayar.takip_guclendirme_fonu, self.ayar.takip_guclendirme_fonu_detay)
            for guc_tutar in guc_kalemleri:
                self._satir_ekle(self.ayar.takip_guclendirme_fonu, aciklama, sifir, guc_tutar, dh_guc)
                self._satir_ekle(self.ayar.takip_guclendirme_takip, aciklama, guc_tutar, sifir, dh)
        if k.faiz > sifir:
            dh_vadesiz = self._banka_detay_coz(self.ayar.takip_vadesiz_mevduat, self.ayar.takip_vadesiz_mevduat_detay)
            self._satir_ekle(self.ayar.takip_vadesiz_mevduat, aciklama, sifir, k.faiz, dh_vadesiz)
            self._satir_ekle(self.ayar.takip_mevduat_alacagi, aciklama, k.faiz, sifir, dh)
            self._fis_ici_12002001_delta[str(dh.ID)] = self._fis_ici_12002001_delta.get(str(dh.ID), sifir) + k.faiz

    def _tkth_yaz(self, k: Kayit, dh: DetayHesap) -> None:
        sifir = Decimal("0.00")
        aciklama = tkth_aciklama(dh, k.ad_soyad)
        if k.anapara > sifir:
            dh_bloke = self._banka_detay_coz(self.ayar.takip_bloke_sermaye, self.ayar.takip_bloke_sermaye_detay)
            self._satir_ekle(self.ayar.takip_bloke_sermaye, aciklama, k.anapara, sifir, dh_bloke)
            self._satir_ekle(self.ayar.takip_bloke_takip, aciklama, sifir, k.anapara, dh)
        guc_kalemleri = self._guclendirme_kalemleri(k)
        if guc_kalemleri:
            dh_guc = self._banka_detay_coz(self.ayar.takip_guclendirme_fonu, self.ayar.takip_guclendirme_fonu_detay)
            for guc_tutar in guc_kalemleri:
                self._satir_ekle(self.ayar.takip_guclendirme_fonu, aciklama, guc_tutar, sifir, dh_guc)
                self._satir_ekle(self.ayar.takip_guclendirme_takip, aciklama, sifir, guc_tutar, dh)
        if k.faiz > sifir:
            dh_vadesiz = self._banka_detay_coz(self.ayar.takip_vadesiz_mevduat, self.ayar.takip_vadesiz_mevduat_detay)
            self._satir_ekle(self.ayar.takip_vadesiz_mevduat, aciklama, k.faiz, sifir, dh_vadesiz)
            kalan_borc = self._detay_borc_bakiyesi_oku(self.ayar.takip_mevduat_alacagi, dh)
            mevduat_alacak, gecmis_faiz_alacak = tkth_faiz_bol(k.faiz, kalan_borc)
            self.log(
                f"TK.TH. faiz bölme ({dh.KOD} {k.ad_soyad or dh.ACIKLAMA}): "
                f"ödeme {tl(k.faiz)} TL, kalan borç {tl(kalan_borc)} TL → "
                f"{self.ayar.takip_mevduat_alacagi}={tl(mevduat_alacak)} TL, "
                f"{self.ayar.takip_gecmis_faiz}={tl(gecmis_faiz_alacak)} TL"
            )
            if mevduat_alacak > sifir:
                self._satir_ekle(self.ayar.takip_mevduat_alacagi, aciklama, sifir, mevduat_alacak, dh)
                self._fis_ici_12002001_delta[str(dh.ID)] = (
                    self._fis_ici_12002001_delta.get(str(dh.ID), sifir) - mevduat_alacak
                )
            if gecmis_faiz_alacak > sifir:
                self._satir_ekle(self.ayar.takip_gecmis_faiz, aciklama, sifir, gecmis_faiz_alacak, dh)

    def _fis_dogrula(self, eski_id: str, toplam: Decimal, kisi: int, bagla: str) -> dict:
        d = self._durum()
        if d["islemTuru"] != "Guncelleme" or not d["duzenlenecek"]:
            raise TahsilatHatasi(
                f"{bagla}: fiş güncelleme modunda açılmadı (mod={d['islemTuru']}, "
                f"düzenlenebilir={d['duzenlenecek']})."
            )
        if eski_id and d["fisId"] and d["fisId"] != eski_id:
            raise TahsilatHatasi(f"{bagla}: açılan fiş ({d['fisId']}) az önce kaydedilen fiş ({eski_id}) değil!")
        if d["borcTop"] != tl(toplam) or d["alacakTop"] != tl(toplam):
            raise TahsilatHatasi(
                f"{bagla}: yüklenen fiş toplamı Borç {d['borcTop']} / Alacak {d['alacakTop']}, "
                f"beklenen {tl(toplam)}."
            )
        return d

    def calistir(
        self,
        girdiler: list,
        tarih: str,
        beklenen_toplam: Decimal,
        oto_kaydet: bool,
        *,
        fis_tarihi_guncelle: bool = False,
        manuel_siralar: set[int] | None = None,
    ) -> TahsilatSonucu:
        s = self.sonuc
        self._tarih = tarih
        self._fis_tarihi_guncelle = bool(fis_tarihi_guncelle)
        manuel_set = set(manuel_siralar or ())
        self._banka_detaylar = {}
        self._fis_ici_12002001_delta = {}
        yazilan: list = []
        toplam = Decimal("0.00")
        hedef_toplam = beklenen_toplam
        try:
            self._dogrula_girdi(girdiler, tarih, beklenen_toplam)
            # ÇİFT DOĞRULAMA KİLİDİ: Uyuşmayan kayıtları güvenli şekilde atla, yanlış kişiye ASLA yazma
            gecerli_girdiler = []
            for k, dh in girdiler:
                uyusmazlik = isim_kod_dogrula(k, dh, manuel_onayli=(k.sira in manuel_set))
                if uyusmazlik:
                    self.log(f"⛔ ATLANDI (#{k.sira}): {uyusmazlik}")
                    self.olay("th_durum", k.sira, "İSİM/KOD UYUŞMAZLIĞI (Atlandı)", "hata")
                    s.atlananlar.append(f"#{k.sira} {k.ad_soyad} ({k.uye_must_no or k.ortak_kodu}): {uyusmazlik}")
                    hedef_toplam -= k.tutar
                    continue
                gecerli_girdiler.append((k, dh))

            # ZORUNLU SIRALAMA: Önce TÜM Normal Takip (TAKIP), hemen ardından TÜM Takip Tahsilatı (TKTH)
            takip_girdiler = [(k, dh) for k, dh in gecerli_girdiler if k.txn == "TAKIP"]
            tkth_girdiler = [(k, dh) for k, dh in gecerli_girdiler if k.txn == "TKTH"]
            sirali = takip_girdiler + tkth_girdiler
            self._aktif_girdiler = sirali
            s.toplam_kisi = len(girdiler)

            if not sirali:
                s.mesaj = "Takip fişi: tüm kayıtlar isim/kod uyuşmazlığı nedeniyle güvenli şekilde atlandı."
                return s

            tip_parcalar = []
            if takip_girdiler:
                tip_parcalar.append("TAKİP")
            if tkth_girdiler:
                tip_parcalar.append("TK.TH")
            self.FIS_TIPI = "-".join(tip_parcalar) or "TAKİP"

            self._baslangic_kontrolu(tarih)
            self._fis_baslat(tarih)
            parca = int(self.ayar.parca_kisi or 0)

            for i, (k, dh) in enumerate(sirali):
                self._dur_kontrol()
                d_an = self._durum()
                dolu_satir_sayisi = sum(1 for r in d_an["satirlar"] if r.get("hesapid") or r.get("detayid"))
                parca_doldu = bool(parca and i and i % parca == 0)
                sayfa_siniri = bool(i and not parca and dolu_satir_sayisi >= 90 and not d_an.get("sayfali"))
                if (parca_doldu or sayfa_siniri) and toplam > Decimal("0.00"):
                    self._ara_kayit(toplam, i)
                    self._devam_hazirla()
                if k.txn == "TAKIP":
                    self._takip_yaz(k, dh)
                    tur_etiket = f"TAKİP ({k.kp_no})" if k.kp_no else "TAKİP"
                else:
                    self._tkth_yaz(k, dh)
                    tur_etiket = "TK.TH."
                yazilan.append((k, dh))
                toplam += k.tutar
                s.yazilan, s.yazilan_toplam = len(yazilan), toplam
                self.olay("th_durum", k.sira, "Yazıldı", "ok")
                guc_log = f" + GÜÇ:{tl(k.guclendirme)}" if k.guclendirme > Decimal("0.00") else ""
                self.log(
                    f"✔ {len(yazilan)}/{len(sirali)} [{tur_etiket}] "
                    f"{k.ad_soyad or dh.ACIKLAMA} → {dh.KOD}  "
                    f"AP:{tl(k.anapara)}{guc_log} + F:{tl(k.faiz)} = {tl(k.tutar)} TL"
                )

            self._dur_kontrol()
            d = self._bakiye_dogrula(hedef_toplam, "Son sağlama")
            fis_aciklama = self._aciklama_dogrula(tarih, zorunlu_yenile=True)
            self.log(
                f"Son sağlama TAMAM: Borç {d['borcTop']} = Alacak {d['alacakTop']}, bakiye 0,00 "
                f"(#FisAciklamasi: {fis_aciklama})."
            )

            if oto_kaydet:
                eski_id = self._durum()["fisId"]
                self.log("Otomatik Kaydet açık: Kaydet() çağrılıyor...")
                d_son = self._kaydet("Son kayıt")
                s.kaydedildi = True
                if getattr(self.ayar, "oto_sablon_kaydet", False):
                    self.log("Otomatik Şablon Kaydet açık: kaydedilen fiş TOKBYS'de örnek şablon olarak kaydediliyor...")
                    try:
                        if d_son["islemTuru"] == "Yeni":
                            self._onceki_fisi_ac(eski_id)
                        else:
                            self.p.wait_for_timeout(300)
                        self._sablon_olarak_kaydet(fis_aciklama)
                        s.sablon_kaydedildi = True
                        s.sablon_adi = fis_aciklama
                        self.log(f"Örnek şablon oluşturuldu: '{fis_aciklama}'.")
                        aktif_fis_id = self._durum().get("fisId") or eski_id
                        self._fis_sil(aktif_fis_id)
                        s.fis_silindi = True
                        self.log(f"Şablon oluşturulduktan sonra fiş silindi ({aktif_fis_id}).")
                        self._yeni_fis_ac()
                    except Exception as e_sablon:
                        if s.sablon_kaydedildi and not s.fis_silindi:
                            uyari = f"Şablon oluşturuldu ancak kaydedilen fiş silinemedi: {e_sablon}"
                        else:
                            uyari = f"Fiş kaydedildi ancak örnek şablon oluşturulamadı: {e_sablon}"
                        s.uyarilar.append(uyari)
                        self.log("UYARI: " + uyari)
                ek_sablon = (
                    f" ve '{s.sablon_adi}' örnek şablonu oluşturularak fiş silindi"
                    if (s.sablon_kaydedildi and s.fis_silindi)
                    else (f" ve '{s.sablon_adi}' örnek şablonu oluşturuldu" if s.sablon_kaydedildi else "")
                )
                s.mesaj = (
                    f"{self.FIS_ADI} fişi dolduruldu, KAYDEDİLDİ{ek_sablon} "
                    f"({len(sirali)} kayıt: {len(takip_girdiler)} TAKİP + {len(tkth_girdiler)} TK.TH., "
                    f"{tl(toplam)} TL)."
                )
            else:
                s.mesaj = (
                    f"{self.FIS_ADI} fişi eksiksiz dolduruldu ve bakiye 0,00 "
                    f"({len(takip_girdiler)} TAKİP + {len(tkth_girdiler)} TK.TH.). "
                    "Ekrandan kontrol edip Kaydet'e basabilirsiniz."
                )
            if s.atlananlar:
                s.mesaj += f" ({len(s.atlananlar)} kayıt uyuşmazlık nedeniyle atlandı.)"
            return s
        except IslemDurduruldu:
            s.durduruldu = True
            s.mesaj = (
                f"⛔ Acil durdurma: {len(yazilan)}/{s.toplam_kisi} kayıt yazıldı. "
                "Fiş ekranda KAYDEDİLMEDEN duruyor; kontrol edin."
            )
            return s
        except TahsilatHatasi as e:
            raise TahsilatHatasi(
                f"{e}\n\nİlerleme: {len(yazilan)}/{s.toplam_kisi} kayıt yazıldı "
                f"({tl(toplam)} TL). Ekranı kontrol edin."
            ) from e
        except Exception as e:  # noqa: BLE001
            self.log(f"Beklenmeyen hata detayı: {type(e).__name__}: {e}")
            raise TahsilatHatasi(
                f"İşlem sırasında beklenmeyen bir sorun oluştu.\n\n"
                f"İlerleme: {len(yazilan)}/{s.toplam_kisi} kayıt yazıldı "
                f"({tl(toplam)} TL). Ekranı kontrol edin."
            ) from e


# ---------------------------------------------------------------------------
# FAZ 5 — Maaş Bordrosu (PDF) Mahsup Fişi Otomasyonu
# ---------------------------------------------------------------------------

_JS_PERSONEL_DETAY_COZ = r"""async (a) => {
    const hedef = String(a.kod).replace(/^0+/, '') || '0';
    const izinli = (a.tips && a.tips.length) ? a.tips.map(String).filter(Boolean) : ['1'];
    // Personel (Tip 1) HER ZAMAN önceliklidir — 000001 Ortak (Tip 4) ile karışmasını önler.
    const denemeTipGruplari = [];
    if (izinli.indexOf('1') !== -1 || !a.tips || !a.tips.length) {
        denemeTipGruplari.push(['1']);
    }
    const digerleri = izinli.filter(t => t !== '1');
    if (digerleri.length) {
        denemeTipGruplari.push(digerleri);
    }

    const hazirla = (x, varsTip) => ({
        ID: String(x.ID),
        KOD: String(x.KOD || ''),
        ACIKLAMA: String(x.ACIKLAMA || ''),
        TIP: String(x.TIP != null ? x.TIP : (varsTip || '1'))
    });

    const secEnIyi = (liste, varsTip) => {
        if (!liste || !liste.length) return null;
        const tam = liste.filter(x => (String(x.KOD || '').replace(/^0+/, '') || '0') === hedef);
        const havuz = tam.length ? tam : (liste.length === 1 ? liste : []);
        if (!havuz.length) return null;
        const pers = havuz.find(x => String(x.TIP != null ? x.TIP : '') === '1');
        return hazirla(pers || havuz[0], varsTip);
    };

    const tusAra = (tips) => new Promise((resolve) => {
        const govde = { hesapKod: String(a.kod), firmaYilId: FirmaYilId, firmaId: FirmaId, tips: tips };
        jQuery.ajax({
            type: 'post', url: 'Default.aspx/DetayHesapBulTus',
            contentType: 'application/json; charset=utf8;',
            data: jQuery.toJSON ? jQuery.toJSON(govde) : JSON.stringify(govde),
            dataType: 'json',
            success: (msg) => resolve((msg && msg.d) ? msg.d : []),
            error: () => resolve([])
        });
    });

    const listeAra = (tip) => new Promise((resolve) => {
        const v2 = { firmaId: FirmaId, firmaYilId: FirmaYilId, kod: String(a.kod), aciklama: '',
                     grup: '', tip: tip, sayfa: 1, sayfalamaAdeti: 50 };
        jQuery.ajax({
            type: 'post', url: 'Default.aspx/DetayHesapListesi',
            contentType: 'application/json; charset=utf8;',
            data: jQuery.toJSON ? jQuery.toJSON(v2) : JSON.stringify(v2),
            dataType: 'html',
            success: (htmlStr) => {
                const re = /DetayHesapSec\(\s*['"]?([^'",)]+)['"]?\s*,\s*\{([^}]+)\}\s*\)/g;
                let m, adaylar = [];
                while ((m = re.exec(htmlStr || '')) !== null) {
                    const obj = m[2];
                    const al = k => {
                        const r = new RegExp(k + "\\s*:\\s*['\"]?([^'\",}]+)['\"]?", "i").exec(obj);
                        return r ? r[1].trim() : '';
                    };
                    adaylar.push({ ID: al('ID') || m[1], KOD: al('KOD'), ACIKLAMA: al('ACIKLAMA'), TIP: al('TIP') || tip });
                }
                resolve(adaylar);
            },
            error: () => resolve([])
        });
    });

    for (const grup of denemeTipGruplari) {
        const bulunan = secEnIyi(await tusAra(grup), grup[0]);
        if (bulunan) return bulunan;
        for (const t of grup) {
            const bulunanL = secEnIyi(await listeAra(t), t);
            if (bulunanL) return bulunanL;
        }
    }
    throw new Error('Personel detay hesabı (' + a.kod + ') TOKBYS üzerinde bulunamadı.');
}"""


class MaasMotoru(TahsilatMotoru):
    """
    Maaş Bordrosu (PDF) mahsup fişi motoru.
    - Önce katı Borç == Alacak > 0 ve eşleşmeyen kişi kontrolü yapar.
    - Detay kodu boş olan 770.* satırlarına detay eklemez; dolu satırlarda
      Personel (TIP=1) öncelikli detay hesabı çözer ve önbelleğe alır.
    """

    FIS_ADI = "Maaş Bordrosu"
    FIS_TIPI = "MAAŞ"

    def __init__(self, p, dialoglar: list, log=print, durdur: threading.Event | None = None, olay=None,
                 ayar: Ayarlar | None = None):
        super().__init__(p, dialoglar, log, durdur, olay, ayar)
        self._aktif_satirlar: list = []
        self._personel_detaylar: dict[str, DetayHesap] = {}
        self._fis_aciklama: str = "MAAŞ"

    @staticmethod
    def _dogrula_satirlar(satirlar: list) -> tuple[Decimal, Decimal]:
        if not satirlar:
            raise TahsilatHatasi("Yazılacak maaş bordrosu satırı yok.")
        kurus = Decimal("0.01")
        sifir = Decimal("0.00")
        top_borc = sifir
        top_alacak = sifir
        for s in satirlar:
            if getattr(s, "eslesmedi", False):
                raise TahsilatHatasi(
                    f"Eşleşmeyen kişi satırı var (#{s.sira}: {getattr(s, 'kisi_adi', '') or s.aciklama}). "
                    "Önce Personel Listesi'nden kişiyi ekleyin."
                )
            b = Decimal(str(s.borc)).quantize(kurus)
            a = Decimal(str(s.alacak)).quantize(kurus)
            if b < sifir or a < sifir:
                raise TahsilatHatasi(f"Satır {s.sira}: tutar negatif olamaz.")
            if b == sifir and a == sifir:
                raise TahsilatHatasi(f"Satır {s.sira}: 0,00 TL satır fişe gönderilemez.")
            if not (s.hesap_no or "").strip():
                raise TahsilatHatasi(f"Satır {s.sira}: hesap kodu boş.")
            top_borc = (top_borc + b).quantize(kurus)
            top_alacak = (top_alacak + a).quantize(kurus)
        if top_borc <= sifir or top_borc != top_alacak:
            raise TahsilatHatasi(
                f"DENGE KİLİDİ: Borç ({tl(top_borc)} TL) ≠ Alacak ({tl(top_alacak)} TL). "
                "Fiş doldurma iptal edildi."
            )
        return top_borc, top_alacak

    def _hesap_kodlari(self) -> list[str]:
        kodlar: list[str] = []
        for s in self._aktif_satirlar:
            if s.hesap_no and s.hesap_no not in kodlar:
                kodlar.append(s.hesap_no)
        return kodlar

    def _aciklama_yaz(self, _tarih: str = "") -> str:
        hedef = (self._fis_aciklama or "MAAŞ").strip()
        deger = self.p.evaluate(_JS_ACIKLAMA_YAZ, hedef)
        if deger != hedef:
            raise TahsilatHatasi(f"#FisAciklamasi yazılamadı (beklenen: {hedef!r}, ekranda: {deger!r})")
        return hedef

    def _aciklama_dogrula(self, _tarih: str = "", zorunlu_yenile: bool = False) -> str:
        hedef = (self._fis_aciklama or "MAAŞ").strip()
        if zorunlu_yenile or self._durum()["aciklama"] != hedef:
            self._aciklama_yaz()
        son = self._durum()["aciklama"]
        if son != hedef:
            raise TahsilatHatasi(f"#FisAciklamasi doğrulanamadı (beklenen: {hedef!r}, ekranda: {son!r})")
        return hedef

    def _personel_detay_coz(self, hesap_kodu: str, detay_kodu: str, kisi_adi: str = "") -> DetayHesap:
        hedef = (detay_kodu or "").strip().lstrip("0") or "0"
        if hedef in self._personel_detaylar:
            return self._personel_detaylar[hedef]
        hk = hesap_rakamlari(hesap_kodu)
        tips_attr = (self.hesaplar.get(hk, {}).get("DETAYHESAPTIP") or "1").strip()
        tips = [t for t in tips_attr.split(";") if t] or ["1"]
        bilgi = self.p.evaluate(
            _JS_PERSONEL_DETAY_COZ,
            {"kod": detay_kodu.strip().zfill(6), "tips": tips, "ad": kisi_adi},
        )
        self._ajax_bekle()
        if not bilgi or not bilgi.get("ID"):
            raise TahsilatHatasi(
                f"{hesap_kodu} için personel detay hesabı '{detay_kodu}' ({kisi_adi}) bulunamadı."
            )
        bulunan_kod = (str(bilgi.get("KOD") or "").lstrip("0") or "0")
        if bulunan_kod != hedef:
            raise TahsilatHatasi(
                f"{hesap_kodu} için beklenen personel kodu '{detay_kodu}', dönen '{bilgi.get('KOD')}'."
            )
        dh = DetayHesap(
            ID=str(bilgi["ID"]),
            KOD=str(bilgi["KOD"]),
            ACIKLAMA=str(bilgi.get("ACIKLAMA") or kisi_adi or ""),
            TIP=str(bilgi.get("TIP") or "1"),
        )
        self._personel_detaylar[hedef] = dh
        self.log(f"Personel detay çözüldü: {dh.KOD} {dh.ACIKLAMA} (Tip {dh.TIP})")
        return dh

    def _fis_dogrula(self, eski_id: str, toplam: Decimal, bagla: str) -> dict:
        d = self._durum()
        if d["islemTuru"] != "Guncelleme" or not d["duzenlenecek"]:
            raise TahsilatHatasi(f"{bagla}: fiş güncelleme modunda açılmadı (mod={d['islemTuru']}).")
        if eski_id and d["fisId"] and d["fisId"] != eski_id:
            raise TahsilatHatasi(f"{bagla}: açılan fiş ({d['fisId']}) az önce kaydedilen fiş ({eski_id}) değil!")
        if d["borcTop"] != tl(toplam) or d["alacakTop"] != tl(toplam):
            raise TahsilatHatasi(
                f"{bagla}: yüklenen fiş toplamı Borç {d['borcTop']} / Alacak {d['alacakTop']}, "
                f"beklenen {tl(toplam)}."
            )
        return d

    def calistir(
        self,
        satirlar: list,
        fis_aciklama: str,
        oto_kaydet: bool,
        *,
        fis_tarihi: str = "",
        fis_tarihi_guncelle: bool = False,
    ) -> TahsilatSonucu:
        s = self.sonuc
        self._aktif_satirlar = list(satirlar)
        self._personel_detaylar = {}
        self._fis_aciklama = (fis_aciklama or "MAAŞ").strip() or "MAAŞ"
        self._fis_tarihi_guncelle = bool(fis_tarihi_guncelle and fis_tarihi)
        self._tarih = (fis_tarihi or "").strip()
        s.toplam_kisi = len(satirlar)
        yazilan = 0
        toplam_borc = Decimal("0.00")

        try:
            top_borc, _top_alacak = self._dogrula_satirlar(satirlar)
            self._baslangic_kontrolu(self._tarih)
            if self._fis_tarihi_guncelle:
                self._tarih_yaz(self._tarih)
            hedef_acik = self._aciklama_yaz()
            self._hesaplari_coz()
            n_sil = self._bos_satirlari_sil()
            self.log(
                f"Maaş bordrosu başlangıç: {n_sil} boş satır temizlendi "
                f"(#FisAciklamasi: {hedef_acik}, {len(satirlar)} satır, {tl(top_borc)} TL)."
            )

            for sat in satirlar:
                self._dur_kontrol()
                dh = (
                    self._personel_detay_coz(sat.hesap_no, sat.detay_kod, getattr(sat, "kisi_adi", ""))
                    if (sat.detay_kod or "").strip()
                    else None
                )
                self._satir_ekle(sat.hesap_no, sat.aciklama, sat.borc, sat.alacak, dh)
                yazilan += 1
                toplam_borc += sat.borc
                s.yazilan = yazilan
                s.yazilan_toplam = toplam_borc
                self.olay("maas_durum", sat.sira, "Yazıldı", "ok")

            self._dur_kontrol()
            d = self._bakiye_dogrula(top_borc, "Son sağlama")
            son_acik = self._aciklama_dogrula(zorunlu_yenile=True)
            self.log(
                f"Maaş son sağlama TAMAM: Borç {d['borcTop']} = Alacak {d['alacakTop']}, "
                f"bakiye 0,00 (#FisAciklamasi: {son_acik})."
            )

            if oto_kaydet:
                eski_id = self._durum()["fisId"]
                self.log("Otomatik Kaydet açık: Kaydet() çağrılıyor...")
                d_son = self._kaydet("Son kayıt")
                s.kaydedildi = True
                if getattr(self.ayar, "oto_sablon_kaydet", False):
                    self.log("Otomatik Şablon Kaydet açık: kaydedilen fiş örnek şablon olarak kaydediliyor...")
                    try:
                        if d_son["islemTuru"] == "Yeni":
                            self._onceki_fisi_ac(eski_id)
                        else:
                            self.p.wait_for_timeout(300)
                        self._sablon_olarak_kaydet(son_acik)
                        s.sablon_kaydedildi = True
                        s.sablon_adi = son_acik
                        self.log(f"Örnek şablon oluşturuldu: '{son_acik}'.")
                        aktif_fis_id = self._durum().get("fisId") or eski_id
                        self._fis_sil(aktif_fis_id)
                        s.fis_silindi = True
                        self.log(f"Şablon oluşturulduktan sonra fiş silindi ({aktif_fis_id}).")
                        self._yeni_fis_ac()
                    except Exception as e_sablon:
                        if s.sablon_kaydedildi and not s.fis_silindi:
                            uyari = f"Şablon oluşturuldu ancak kaydedilen fiş silinemedi: {e_sablon}"
                        else:
                            uyari = f"Fiş kaydedildi ancak örnek şablon oluşturulamadı: {e_sablon}"
                        s.uyarilar.append(uyari)
                        self.log("UYARI: " + uyari)
                ek_sablon = (
                    f" ve '{s.sablon_adi}' örnek şablonu oluşturularak fiş silindi"
                    if (s.sablon_kaydedildi and s.fis_silindi)
                    else (f" ve '{s.sablon_adi}' örnek şablonu oluşturuldu" if s.sablon_kaydedildi else "")
                )
                s.mesaj = (
                    f"Maaş bordrosu fişi dolduruldu, KAYDEDİLDİ{ek_sablon} "
                    f"({yazilan} satır, {tl(top_borc)} TL)."
                )
            else:
                s.mesaj = (
                    f"Maaş bordrosu fişi eksiksiz dolduruldu ve bakiye 0,00 "
                    f"({yazilan} satır, {tl(top_borc)} TL). "
                    "Ekrandan kontrol edip Kaydet'e basabilirsiniz."
                )
            return s
        except IslemDurduruldu:
            s.durduruldu = True
            s.mesaj = (
                f"⛔ Acil durdurma: {yazilan}/{len(satirlar)} satır yazıldı. "
                "Fiş ekranda KAYDEDİLMEDEN duruyor; kontrol edin."
            )
            return s
        except TahsilatHatasi as e:
            raise TahsilatHatasi(
                f"{e}\n\nİlerleme: {yazilan}/{len(satirlar)} satır yazıldı."
            ) from e
        except Exception as e:  # noqa: BLE001
            self.log(f"Beklenmeyen hata detayı: {type(e).__name__}: {e}")
            raise TahsilatHatasi(
                f"Maaş fişi yazılırken beklenmeyen bir sorun oluştu.\n\n"
                f"İlerleme: {yazilan}/{len(satirlar)} satır yazıldı."
            ) from e


# ---------------------------------------------------------------------------
# Arka plan işçisi (Tkinter <-> Playwright köprüsü)
# ---------------------------------------------------------------------------

class TarayiciIscisi(threading.Thread):
    """
    Komutlar: 'baglan', 'eslestir' (list[Kayit]), 'th' (girdiler, tarih, toplam, oto_kaydet), 'cikis'.
    Olaylar (olay_kuyrugu'na): ('log', str) ('baglanti', str) ('baglam', dict)
        ('isleniyor', sira) ('ortak', sira, OrtakSonucu) ('th_durum', sira, metin, etiket)
        ('th_sonuc', TahsilatSonucu) ('bitti', komut) ('hata', komut, str)
    """

    def __init__(self, olay_kuyrugu: queue.Queue, eslesme_kaydi: EslesmeKaydi | None = None):
        super().__init__(daemon=True, name="TarayiciIscisi")
        self.komutlar: queue.Queue = queue.Queue()
        self.olaylar = olay_kuyrugu
        self.durdur = threading.Event()
        self.eslesme_kaydi = eslesme_kaydi
        self.tarayici: TokbysTarayici | None = None

    def gonder(self, komut: str, *args) -> None:
        self.komutlar.put((komut, args))

    def _olay(self, *o) -> None:
        self.olaylar.put(o)

    def run(self) -> None:
        self.tarayici = TokbysTarayici(log=lambda m: self._olay("log", m), eslesme_kaydi=self.eslesme_kaydi)
        while True:
            komut, args = self.komutlar.get()
            if komut == "cikis":
                self.tarayici.kapat()
                break
            self.durdur.clear()
            try:
                getattr(self, f"_k_{komut}")(*args)
                self._olay("bitti", komut)
            except GirisGerekli as e:
                self._olay("baglanti", "Giriş bekleniyor")
                self._olay("hata", komut, str(e))
            except Exception as e:  # noqa: BLE001
                self._olay("hata", komut, f"{type(e).__name__}: {e}")

    def _k_tarayici_ac(self) -> None:
        durum = self.tarayici.tarayici_ac()
        self.tarayici.fis_page = None
        self.tarayici.baglam = {}
        self._olay("baglam", {})
        self._olay("log", f"Tarayıcı açıldı ({durum}).")
        self._olay("baglanti", "Ana menüde (Fiş bekleniyor)")

    def _k_baglan(self, yenile: bool = True) -> None:
        surum = self.tarayici.baglan(yenile=yenile)
        self._olay("log", f"Tarayıcıya bağlanıldı ({surum}).")
        self._olay("baglanti", "Tarayıcı bağlı")
        if self.tarayici.acik_fis_sayfasi_bul() is not None:
            self.tarayici.fis_sayfasi_al()
            self._olay("baglam", dict(self.tarayici.baglam))
            self._olay("baglanti", "Fiş ekranı hazır")
        else:
            self.tarayici.fis_page = None
            self.tarayici.baglam = {}
            self._olay("baglam", {})
            self._olay("baglanti", "Ana menüde (Fiş bekleniyor)")
            self._olay("log", FIS_ACIK_DEGIL_MESAJI)

    def _k_th(
        self,
        girdiler: list,
        tarih: str,
        toplam: Decimal,
        oto_kaydet: bool,
        fis_tarihi_guncelle: bool = False,
        manuel_siralar: set[int] | None = None,
    ) -> None:
        """Faz 2: Tahsilat fişini doldur. girdiler: [(Kayit, DetayHesap), ...]"""
        if not self.tarayici.baglanti_canli_tut():
            raise TarayiciHatasi(TARAYICI_KAPALI_MESAJI)
        self.tarayici.fis_sayfasi_al()
        self._olay("log", f"Tahsilat (TH) başladı: {len(girdiler)} kişi, {tarih}, "
                          f"Otomatik Kaydet={'AÇIK' if oto_kaydet else 'KAPALI (güvenli test modu)'}")
        sonuc = self.tarayici.tahsilat_yaz(
            girdiler, tarih, toplam, oto_kaydet, self.durdur, self._olay,
            fis_tarihi_guncelle=fis_tarihi_guncelle, manuel_siralar=manuel_siralar,
        )
        self._olay("th_sonuc", sonuc)

    def _k_kom(
        self,
        girdiler: list,
        tarih: str,
        toplam: Decimal,
        oto_kaydet: bool,
        fis_tarihi_guncelle: bool = False,
        manuel_siralar: set[int] | None = None,
    ) -> None:
        """Faz 3: Komisyon fişini doldur. girdiler: [(Kayit, DetayHesap), ...]"""
        if not self.tarayici.baglanti_canli_tut():
            raise TarayiciHatasi(TARAYICI_KAPALI_MESAJI)
        self.tarayici.fis_sayfasi_al()
        self._olay("log", f"Komisyon (KOM) başladı: {len(girdiler)} kişi, {tarih}, "
                          f"Otomatik Kaydet={'AÇIK' if oto_kaydet else 'KAPALI (güvenli test modu)'}")
        sonuc = self.tarayici.komisyon_yaz(
            girdiler, tarih, toplam, oto_kaydet, self.durdur, self._olay,
            fis_tarihi_guncelle=fis_tarihi_guncelle, manuel_siralar=manuel_siralar,
        )
        self._olay("th_sonuc", sonuc)

    def _k_takip(
        self,
        girdiler: list,
        tarih: str,
        toplam: Decimal,
        oto_kaydet: bool,
        fis_tarihi_guncelle: bool = False,
        manuel_siralar: set[int] | None = None,
    ) -> None:
        """Faz 4: Normal Takip + Takip Tahsilatı fişini doldur (KOM içermez)."""
        if not self.tarayici.baglanti_canli_tut():
            raise TarayiciHatasi(TARAYICI_KAPALI_MESAJI)
        self.tarayici.fis_sayfasi_al()
        n_t = sum(1 for k, _ in girdiler if k.txn == "TAKIP")
        n_th = sum(1 for k, _ in girdiler if k.txn == "TKTH")
        self._olay("log", f"Takip fişi başladı: {n_t} TAKİP + {n_th} TK.TH., {tarih}, "
                          f"Otomatik Kaydet={'AÇIK' if oto_kaydet else 'KAPALI (güvenli test modu)'}")
        sonuc = self.tarayici.takip_yaz(
            girdiler, tarih, toplam, oto_kaydet, self.durdur, self._olay,
            fis_tarihi_guncelle=fis_tarihi_guncelle, manuel_siralar=manuel_siralar,
        )
        self._olay("th_sonuc", sonuc)

    def _k_maas(
        self,
        satirlar: list,
        fis_aciklama: str,
        oto_kaydet: bool,
        fis_tarihi: str = "",
        fis_tarihi_guncelle: bool = False,
    ) -> None:
        """Faz 5: Maaş Bordrosu (PDF) mahsup fişini doldur."""
        if not self.tarayici.baglanti_canli_tut():
            if cdp_bilgisi() is not None:
                self._k_baglan(yenile=False)
            if not self.tarayici.baglanti_canli_tut():
                raise TarayiciHatasi(TARAYICI_KAPALI_MESAJI)
        self.tarayici.fis_sayfasi_al()
        self._olay(
            "log",
            f"Maaş Bordrosu başladı: {len(satirlar)} satır, açıklama='{fis_aciklama}', "
            f"Otomatik Kaydet={'AÇIK' if oto_kaydet else 'KAPALI (güvenli test modu)'}",
        )
        sonuc = self.tarayici.maas_yaz(
            satirlar, fis_aciklama, oto_kaydet, self.durdur, self._olay,
            fis_tarihi=fis_tarihi, fis_tarihi_guncelle=fis_tarihi_guncelle,
        )
        self._olay("maas_sonuc", sonuc)

    def _k_aday_ara(self, sorgu: str) -> None:
        """BULUNAMADI / KONTROL ET satırlarında elle ortak seçmek için TOKBYS canlı araması."""
        temiz = (sorgu or "").strip()
        if not temiz:
            self._olay("aday_ara_sonuc", sorgu, [])
            return
        if not self.tarayici.baglanti_canli_tut():
            self._olay("log", TARAYICI_KAPALI_MESAJI)
            self._olay("aday_ara_sonuc", sorgu, [])
            return
        self.tarayici.fis_sayfasi_al()
        rakam = re.sub(r"\D", "", temiz)
        sonuc: list[DetayHesap] = []
        gorulen: set[str] = set()

        def _ekle(liste: list[DetayHesap]) -> None:
            for dh in liste:
                if dh.ID not in gorulen:
                    gorulen.add(dh.ID)
                    sonuc.append(dh)

        if rakam and rakam == temiz:
            if len(rakam) <= 6:
                _ekle(self.tarayici.detay_hesap_ara(kod=rakam))
                if not sonuc:
                    _ekle(self.tarayici.detay_hesap_ara(kod=rakam.zfill(4)))
            else:
                _ekle(self.tarayici.detay_hesap_ara(grup=rakam))
                if not sonuc:
                    _ekle(self.tarayici.detay_hesap_ara(grup=rakam.lstrip("0") or "0"))
        else:
            _ekle(self.tarayici.detay_hesap_ara(aciklama=tr_upper(temiz)))
        self._olay("aday_ara_sonuc", sorgu, sonuc)

    def _k_eslestir(self, kayitlar: list[Kayit]) -> None:
        if not self.tarayici.baglanti_canli_tut():
            self._k_baglan()
        self.tarayici.fis_sayfasi_al()
        self.tarayici.fis_baglami()
        self._olay("baglam", dict(self.tarayici.baglam))
        self._olay("baglanti", "Fiş ekranı hazır")
        for k in kayitlar:
            if self.durdur.is_set():
                self._olay("log", "Acil durdurma: eşleştirme kesildi.")
                break
            if k.atlandi:
                continue
            self._olay("isleniyor", k.sira)
            try:
                s = self.tarayici.ortak_bul(k)
            except Exception as e:  # noqa: BLE001
                self._olay("log", f"Ortak sorgulanamadı ({k.ad_soyad or k.ortak_kodu}) [Teknik Detay: {type(e).__name__}: {e}]")
                s = OrtakSonucu(DURUM_HATA, mesaj="Ortak sorgulanamadı, tekrar deneyin")
            self._olay("ortak", k.sira, s)

    def _k_kod_onizle(self, ham_kod: str) -> None:
        """Manuel komisyon penceresinde Ortak Kodu yazılıp Enter'a basılınca anlık isim önizleme."""
        rakam = re.sub(r"\D", "", (ham_kod or "").strip())
        if not rakam:
            return
        try:
            if not self.tarayici.baglanti_canli_tut():
                self._olay("kod_onizle", ham_kod, None)
                return
            self.tarayici.fis_sayfasi_al()
            if len(rakam) <= 6:
                gecici = Kayit(sira=0, islem_tarihi="", uye_must_no="", ad_soyad="", kp_no="",
                               tutar=Decimal("1.00"), txn="KOM", ortak_kodu=rakam.zfill(6))
            else:
                gecici = Kayit(sira=0, islem_tarihi="", uye_must_no=rakam, ad_soyad="", kp_no="",
                               tutar=Decimal("1.00"), txn="KOM")
            sonuc = self.tarayici.ortak_bul(gecici)
            self._olay("kod_onizle", ham_kod, sonuc)
        except Exception:
            self._olay("kod_onizle", ham_kod, None)

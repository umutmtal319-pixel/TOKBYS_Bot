"""
TOKBYS Fiş Otomasyonu — Masaüstü Kontrol Paneli (CustomTkinter).

Çalıştırma:  py app.py   (veya çift tıkla: TOKBYS_Baslat.vbs)
Gereksinim:  py -m pip install customtkinter
"""
from __future__ import annotations

import copy
import json
import math
import os
import queue
import re
import sys
import threading
import time
import tkinter as tk
import warnings
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from tkinter import filedialog, ttk

import customtkinter as ctk

import parser as rapor
import maas_parser
from ayarlar import (Ayarlar, DESTEK_EPOSTA, _uygulama_dizini, ctk_tema_modu,
                     rehber_gosterildi_kaydet, son_islem_kaydet, son_rapor_klasoru_kaydet)
from browser import (DURUM_BULUNAMADI, DURUM_BULUNDU, DURUM_COKLU, DURUM_HATA, DURUM_KONTROL,
                     FIS_ACIK_DEGIL_MESAJI, TARAYICI_KAPALI_MESAJI, DetayHesap, EslesmeKaydi,
                     OrtakSonucu, TarayiciIscisi, fis_aciklama_metni)
from parser import Kayit, RaporSonucu, tl
from updater import (MEVCUT_SURUM, GuncellemeBilgisi, bat_calistir,
                     guncelleme_bat_olustur, guncelleme_indir, guncelleme_kontrol,
                     guncelleme_kontrol_detayli)

# ---- Geliştirici ve İletişim Bilgileri (Kolay Güncellenebilir) ----
GELISTIRICI_ADI = "Umut Özçelik"
GELISTIRICI_ILETISIM = DESTEK_EPOSTA
GELISTIRICI_IMZA = f"Geliştirici: {GELISTIRICI_ADI}  |  İletişim: {GELISTIRICI_ILETISIM}"

# ---- Kalıcı Hafıza Dosyaları ve Eşikler ----
OTURUM_DOSYASI = _uygulama_dizini() / "son_oturum.json"
TASLAK_DOSYASI = _uygulama_dizini() / "son_komisyon_taslak.json"
KOMISYON_ASIRI_TUTAR_ESIK = Decimal("25000.00")


def _varlik_yolu(ad: str) -> Path | None:
    """Paketlenmiş (.exe) ve normal Python çalışması için assets dosya yolunu bulur."""
    adaylar = []
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        adaylar.append(Path(sys._MEIPASS) / "assets" / ad)
    adaylar.append(_uygulama_dizini() / "assets" / ad)
    adaylar.append(Path(os.path.dirname(os.path.abspath(__file__))) / "assets" / ad)
    for yol in adaylar:
        if yol.exists():
            return yol
    return None


def _bildirim_sesi_cal() -> None:
    """Sağ alt bildirimler ve uyarılar için assets/bildirim.mp3 sesini arka planda çalar."""
    if sys.platform != "win32" or "unittest" in sys.modules:
        return
    ses_yol = _varlik_yolu("bildirim.mp3")
    if ses_yol is None:
        return

    def _oynat() -> None:
        try:
            import ctypes
            import time as _time
            winmm = ctypes.windll.winmm
            alias = f"tb_{int(_time.time() * 1000) % 100000}"
            winmm.mciSendStringW(f'open "{ses_yol}" type mpegvideo alias {alias}', None, 0, 0)
            winmm.mciSendStringW(f"play {alias} wait", None, 0, 0)
            winmm.mciSendStringW(f"close {alias}", None, 0, 0)
        except Exception:
            pass

    threading.Thread(target=_oynat, daemon=True, name="BildirimSesi").start()


_TEKNIK_TERIMLER = (
    "playwright",
    "timeouterror",
    "targetclosederror",
    "ssl",
    "json",
    "traceback",
    "nonetype",
    "cdp",
    "attributeerror",
    "keyerror",
    "typeerror",
    "valueerror",
    "runtimeerror",
    "indexerror",
    "nameerror",
    "connectionerror",
    "permissionerror",
    "tclerror",
    "unicodedecodeerror",
    "oserror",
    "urlerror",
    "http",
    "exception",
    "winerror",
    "zipfile",
    "badzipfile",
    "call log",
    "strict mode violation",
    "execution context",
    "frame was detached",
    "locator.",
)


def kullanici_dostu_hata(ham: str | BaseException, baglam: str = "") -> tuple[str, str]:
    """
    Teknik hata metinlerini normal kullanıcının anlayacağı sade Türkçe açıklamaya çevirir.
    Dönüş: (kullanici_mesaji, teknik_detay)
    """
    teknik = f"{type(ham).__name__}: {ham}" if isinstance(ham, BaseException) else str(ham or "").strip()
    kucuk = teknik.lower()

    if any(k in kucuk for k in (
        "targetclosederror",
        "target page, context or browser has been closed",
        "browser has been closed",
        "page has been closed",
        "tarayıcı penceresi kapalı",
        "tarayıcıya bağlı değil",
    )):
        return TARAYICI_KAPALI_MESAJI, teknik

    if any(k in kucuk for k in ("timeouterror", "timed out", "timeout", "waiting for")):
        return (
            "TOKBYS sayfası zamanında yanıt vermedi. İnternet bağlantınızı ve sayfanın açık "
            "olduğunu kontrol edip tekrar deneyin."
        ), teknik

    if "fiş işlemleri ekranı açık değil" in kucuk:
        return FIS_ACIK_DEGIL_MESAJI, teknik

    if any(k in kucuk for k in ("girisgerekli", "oturumu açık değil", "oturumunuz açık değil")):
        return (
            "TOKBYS oturumunuz açık değil. Açılan tarayıcı penceresinde giriş yapıp "
            "ana menüden 'Fiş İşlemleri' ekranını açtıktan sonra tekrar deneyin."
        ), teknik

    if baglam == "guncelleme" or any(k in kucuk for k in ("ssl", "certificate", "urlerror", "getaddrinfo", "urlopen")):
        if any(k in kucuk for k in ("zip", "json", "boş", "badzipfile", "güvensiz")):
            return (
                "İndirilen güncelleme dosyası bozuk veya eksik geldi. İnternet bağlantınızı "
                "kontrol edip biraz sonra tekrar deneyin."
            ), teknik
        return (
            "Güncelleme sunucusuna ulaşılamadı. İnternet bağlantınızı kontrol edip biraz sonra tekrar deneyin."
        ), teknik

    if any(k in kucuk for k in ("permissionerror", "access is denied", "winerror 5", "winerror 32")):
        return (
            "Dosyaya erişim izni alınamadı veya dosya başka bir program tarafından kullanılıyor. "
            "Açık dosyaları kapatıp tekrar deneyin."
        ), teknik

    if baglam == "rapor":
        return (
            "Yüklenen dosya formatı uygun değil, lütfen Halkbank'tan aldığınız geçerli .txt raporunu seçin."
        ), teknik

    if baglam == "komisyon":
        return (
            "Yüklenen komisyon dosyası okunamadı. Lütfen geçerli bir Excel (.xlsx) veya CSV dosyası seçip tekrar deneyin."
        ), teknik

    if any(k in kucuk for k in (
        "execution context",
        "frame was detached",
        "strict mode violation",
        "call log",
        "locator.",
    )):
        return (
            "TOKBYS sayfası işlem sırasında değişti veya yenilendi. Fiş İşlemleri ekranını "
            "kontrol edip işlemi tekrar deneyin."
        ), teknik

    if any(k in kucuk for k in ("playwright", "executable doesn't exist", "cdp", "9222", "chromium")):
        return (
            "Tarayıcı bağlantısı kurulamadı. Google Chrome'un yüklü ve çalışır olduğundan emin olup "
            "tekrar 'Tarayıcıyı Aç' veya 'Tarayıcıya Bağlan' butonuna basın."
        ), teknik

    temiz = re.sub(
        r"^(?:[A-Za-z_][A-Za-z0-9_]*(?:Error|Exception|Hatasi|Gerekli):\s*)+",
        "",
        teknik,
    ).strip()
    if temiz and not any(t in temiz.lower() for t in _TEKNIK_TERIMLER):
        return temiz, teknik

    return (
        "İşlem sırasında beklenmeyen bir sorun oluştu. TOKBYS sayfasının açık olduğunu "
        "kontrol edip işlemi tekrar deneyin."
    ), teknik


def _kod_anahtari(k: Kayit) -> str:
    """Mükerrer kod kontrolü için sıfırlardan arındırılmış ortak kodu veya müşteri no anahtarı."""
    if k.ortak_kodu:
        return f"KOD:{k.ortak_kodu.lstrip('0') or '0'}"
    if k.uye_must_no:
        return f"MUST:{k.uye_must_no.lstrip('0') or '0'}"
    return ""


def eslesmeyen_kayitlar(kayitlar: list[Kayit], ortaklar: dict[int, OrtakSonucu]) -> list[Kayit]:
    """Eşleştirme başlatılmışsa, atlanmamış ve henüz tamamlanmamış (eşleşmemiş) kayıtları döner."""
    if not ortaklar:
        return []
    sonuc: list[Kayit] = []
    for k in kayitlar:
        if k.atlandi:
            continue
        s = ortaklar.get(k.sira)
        if s is None or (s.durum != "ARANIYOR" and not s.tamam):
            sonuc.append(k)
    return sonuc


def tablo_gorunum_sirasi(
    kayitlar: list[Kayit],
    ortaklar: dict[int, OrtakSonucu],
    sorunlular_ustte: bool = False,
) -> list[Kayit]:
    """Orijinal listeyi bozmadan tablo görünümü için kayıt sırasını döner (gerekirse sorunlular üstte)."""
    if not sorunlular_ustte:
        return list(kayitlar)
    sorunlu_siralar = {k.sira for k in eslesmeyen_kayitlar(kayitlar, ortaklar)}
    if not sorunlu_siralar:
        return list(kayitlar)
    ust = [k for k in kayitlar if k.sira in sorunlu_siralar]
    alt = [k for k in kayitlar if k.sira not in sorunlu_siralar]
    return ust + alt


def sorunlu_ozet_metni(
    sorunlular: list[Kayit],
    ortaklar: dict[int, OrtakSonucu],
    ustte: bool,
) -> str:
    """Eşleşmeyen kayıt şeridi için kısa ve anlaşılır durum özeti üretir."""
    sayac: dict[str, int] = {}
    for k in sorunlular:
        s = ortaklar.get(k.sira)
        d = s.durum if s else "BEKLİYOR"
        sayac[d] = sayac.get(d, 0) + 1
    detay = ", ".join(f"{n} {d}" for d, n in sayac.items())
    if ustte:
        return f"⚠ {len(sorunlular)} eşleşmeyen kayıt en üste alındı ({detay}) — düzeltmek için satıra çift tıklayın."
    return f"⚠ {len(sorunlular)} eşleşmeyen kayıt var ({detay}) — üste toplayıp hızlıca düzeltebilirsiniz."


def kagit_fark_hesapla(satirlar: list[Kayit], kagit_toplam_metin: str) -> tuple[str, str]:
    """
    Girilen satırların toplamı ile Kağıt Dip Toplamı arasındaki farkı hesaplar.
    Dönüş: (gösterilecek_metin, ttk_stil_adı)
    """
    ham = (kagit_toplam_metin or "").strip()
    if not ham:
        return "Kağıt Dip Toplamı girilirse Kalan Fark anlık görünür", "Soluk.TLabel"
    try:
        hedef = rapor.tutar_coz(ham)
    except ValueError:
        return "Geçersiz kağıt toplamı biçimi", "SaglamaHata.TLabel"
    if hedef <= Decimal("0.00"):
        return "Kağıt Dip Toplamı girilirse Kalan Fark anlık görünür", "Soluk.TLabel"
    isl = [k for k in satirlar if not k.atlandi]
    toplam = sum((k.tutar for k in isl), Decimal("0.00"))
    fark = hedef - toplam
    if fark == Decimal("0.00"):
        return "Kalan Fark: 0,00 TL  -  TOPLAM EŞLEŞTİ", "SaglamaOk.TLabel"
    isaret = "+" if fark > 0 else "-"
    return f"Kalan Fark: {isaret}{tl(abs(fark))} TL (Kağıt: {tl(hedef)} TL)", "SaglamaHata.TLabel"


# ---- Komisyon Taslak Kaydı (son_komisyon_taslak.json) ----

def taslak_kaydet(satirlar: list[Kayit], tarih: str, kagit_toplam: str = "",
                  ortaklar: dict[int, OrtakSonucu] | None = None,
                  yol: Path | None = None,
                  mod: str | None = None) -> None:
    """Manuel listeyi (KOM veya TH) anında son_komisyon_taslak.json dosyasına yazar (boşsa siler)."""
    yol = TASLAK_DOSYASI if yol is None else yol
    if not satirlar:
        taslak_sil(yol)
        return
    ortaklar = ortaklar or {}
    taslak_mod = mod or (
        "BIRLESIK" if any(k.txn in ("TAKIP", "TKTH") for k in satirlar)
        else ("TH" if all(k.txn != "KOM" for k in satirlar) and any(k.txn for k in satirlar) else "KOM")
    )
    veri = {
        "mod": taslak_mod,
        "tarih": (tarih or "").strip(),
        "kagit_toplam": (kagit_toplam or "").strip(),
        "satirlar": [
            {
                "sira": i + 1,
                "ortak_kodu": k.ortak_kodu,
                "uye_must_no": k.uye_must_no,
                "ad_soyad": k.ad_soyad,
                "kp_no": k.kp_no,
                "anapara": f"{k.anapara:.2f}",
                "faiz": f"{k.faiz:.2f}",
                "guclendirme": f"{k.guclendirme:.2f}",
                "guclendirme_kalemleri": [f"{x:.2f}" for x in k.guclendirme_kalemleri],
                "tutar": f"{k.tutar:.2f}",
                "txn": k.txn or ("KPGK" if taslak_mod == "TH" else "KOM"),
                "dh": (
                    {"ID": ortaklar[k.sira].secilen.ID, "KOD": ortaklar[k.sira].secilen.KOD,
                     "ACIKLAMA": ortaklar[k.sira].secilen.ACIKLAMA, "TIP": ortaklar[k.sira].secilen.TIP}
                    if (k.sira in ortaklar and ortaklar[k.sira].tamam and ortaklar[k.sira].secilen)
                    else None
                ),
            }
            for i, k in enumerate(satirlar)
        ],
    }
    try:
        yol.write_text(json.dumps(veri, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def taslak_yukle(yol: Path | None = None) -> tuple[list[Kayit], str, str, dict[int, DetayHesap]] | None:
    """son_komisyon_taslak.json dosyasından (satirlar, tarih, kagit_toplam, dh_haritasi) döner."""
    yol = TASLAK_DOSYASI if yol is None else yol
    if not yol.exists():
        return None
    try:
        veri = json.loads(yol.read_text(encoding="utf-8"))
        if not isinstance(veri, dict):
            return None
        taslak_mod = str(veri.get("mod") or "KOM").strip().upper()
        varsayilan_txn = "KPGK" if taslak_mod == "TH" else "KOM"
        tarih = str(veri.get("tarih") or date.today().strftime("%d.%m.%Y")).strip()
        kagit_toplam = str(veri.get("kagit_toplam") or "").strip()
        ham_satirlar = veri.get("satirlar") or []
        satirlar: list[Kayit] = []
        dh_haritasi: dict[int, DetayHesap] = {}
        for i, item in enumerate(ham_satirlar, start=1):
            if not isinstance(item, dict):
                continue
            tutar = Decimal(str(item.get("tutar", "0.00")))
            if tutar <= 0:
                continue
            k = Kayit(
                sira=i,
                islem_tarihi=tarih,
                uye_must_no=str(item.get("uye_must_no") or ""),
                ad_soyad=str(item.get("ad_soyad") or ""),
                kp_no=str(item.get("kp_no") or ""),
                tutar=tutar,
                txn=str(item.get("txn") or varsayilan_txn),
                ortak_kodu=str(item.get("ortak_kodu") or ""),
                anapara=Decimal(str(item.get("anapara") or "0.00")),
                faiz=Decimal(str(item.get("faiz") or "0.00")),
                guclendirme=Decimal(str(item.get("guclendirme") or "0.00")),
                guclendirme_kalemleri=[
                    Decimal(str(x)) for x in (item.get("guclendirme_kalemleri") or [])
                ],
            )
            satirlar.append(k)
            dh_v = item.get("dh")
            if isinstance(dh_v, dict) and dh_v.get("ID") and dh_v.get("KOD"):
                dh_haritasi[i] = DetayHesap(
                    ID=str(dh_v["ID"]), KOD=str(dh_v["KOD"]),
                    ACIKLAMA=str(dh_v.get("ACIKLAMA") or k.ad_soyad),
                    TIP=str(dh_v.get("TIP") or "4"),
                )
        if not satirlar:
            return None
        return satirlar, tarih, kagit_toplam, dh_haritasi
    except Exception:
        return None


def taslak_sil(yol: Path | None = None) -> None:
    yol = TASLAK_DOSYASI if yol is None else yol
    try:
        if yol.exists():
            yol.unlink()
    except OSError:
        try:
            yol.write_text("{}", encoding="utf-8")
        except OSError:
            pass


# ---- Ana Ekran ve Komisyon Ekranı "Çık-Gir Hafızası" (son_oturum.json) ----

def _dh_sozluk(dh: DetayHesap | None) -> dict | None:
    if dh is None:
        return None
    return {"ID": dh.ID, "KOD": dh.KOD, "ACIKLAMA": dh.ACIKLAMA, "TIP": dh.TIP, "hucreler": list(dh.hucreler)}


def _dh_coz(v: dict | None) -> DetayHesap | None:
    if not isinstance(v, dict) or not v.get("ID") or not v.get("KOD"):
        return None
    return DetayHesap(
        ID=str(v["ID"]), KOD=str(v["KOD"]), ACIKLAMA=str(v.get("ACIKLAMA") or ""),
        TIP=str(v.get("TIP") or "4"), hucreler=list(v.get("hucreler") or []),
    )


def oturum_kaydet(kayitlar: list[Kayit], mod: str | None, etiket: str,
                  rapor_sonucu: RaporSonucu | None = None,
                  ortaklar: dict[int, OrtakSonucu] | None = None,
                  th_durum: dict[int, tuple[str, str]] | None = None,
                  kagit_toplam: str = "",
                  yol: Path | None = None) -> None:
    """Ana ekrandaki tüm tablo verisini, işlem türünü (TH/KOM), ortak eşleşmelerini ve satır durumlarını kaydeder."""
    yol = OTURUM_DOSYASI if yol is None else yol
    if not kayitlar or not mod:
        oturum_sil(yol)
        return
    ortaklar = ortaklar or {}
    th_durum = th_durum or {}
    rapor_dict = None
    if rapor_sonucu is not None:
        rapor_dict = {
            "sube_toplami_tahsilat": (
                f"{rapor_sonucu.sube_toplami_tahsilat:.2f}"
                if rapor_sonucu.sube_toplami_tahsilat is not None
                else None
            ),
            "sube_toplami_kullandirim": (
                f"{rapor_sonucu.sube_toplami_kullandirim:.2f}"
                if rapor_sonucu.sube_toplami_kullandirim is not None
                else None
            ),
            "hesaplanan_tahsilat": f"{rapor_sonucu.hesaplanan_tahsilat:.2f}",
            "hesaplanan_kullandirim": f"{rapor_sonucu.hesaplanan_kullandirim:.2f}",
            "sagl_tamam": bool(rapor_sonucu.sagl_tamam),
            "uyarilar": list(rapor_sonucu.uyarilar),
            "kodlama": str(rapor_sonucu.kodlama or ""),
        }
    ortak_dict = {}
    for sira, s in ortaklar.items():
        if not s or s.durum == "ARANIYOR":
            continue
        ortak_dict[str(sira)] = {
            "durum": s.durum,
            "kilit": s.kilit,
            "secilen": _dh_sozluk(s.secilen),
            "adaylar": [_dh_sozluk(a) for a in s.adaylar if a is not None],
            "mesaj": s.mesaj,
        }
    durum_dict = {
        str(sira): [metin, etk]
        for sira, (metin, etk) in th_durum.items()
        if metin and metin != "Sırada"
    }
    veri = {
        "mod": mod,
        "etiket": etiket,
        "kagit_toplam": (kagit_toplam or "").strip(),
        "rapor_sonucu": rapor_dict,
        "kayitlar": [
            {
                "sira": k.sira,
                "islem_tarihi": k.islem_tarihi,
                "uye_must_no": k.uye_must_no,
                "ad_soyad": k.ad_soyad,
                "kp_no": k.kp_no,
                "kullandirim": f"{k.kullandirim:.2f}",
                "tutar": f"{k.tutar:.2f}",
                "anapara": f"{k.anapara:.2f}",
                "faiz": f"{k.faiz:.2f}",
                "guclendirme": f"{k.guclendirme:.2f}",
                "guclendirme_kalemleri": [f"{x:.2f}" for x in k.guclendirme_kalemleri],
                "txn": k.txn,
                "kisa_ad": k.kisa_ad,
                "ortak_kodu": k.ortak_kodu,
                "atlandi": k.atlandi,
                "atlama_nedeni": k.atlama_nedeni,
                "uyari": k.uyari,
                "kaynak_satir": k.kaynak_satir,
            }
            for k in kayitlar
        ],
        "ortaklar": ortak_dict,
        "th_durum": durum_dict,
    }
    try:
        yol.write_text(json.dumps(veri, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def oturum_yukle(yol: Path | None = None) -> dict | None:
    """son_oturum.json dosyasından oturum verisini okuyup nesnelere dönüştürür."""
    yol = OTURUM_DOSYASI if yol is None else yol
    if not yol.exists():
        return None
    try:
        veri = json.loads(yol.read_text(encoding="utf-8"))
        if not isinstance(veri, dict) or not veri.get("kayitlar") or not veri.get("mod"):
            return None
        kayitlar: list[Kayit] = []
        for item in veri["kayitlar"]:
            kayitlar.append(
                Kayit(
                    sira=int(item["sira"]),
                    islem_tarihi=str(item.get("islem_tarihi") or ""),
                    uye_must_no=str(item.get("uye_must_no") or ""),
                    ad_soyad=str(item.get("ad_soyad") or ""),
                    kp_no=str(item.get("kp_no") or ""),
                    kullandirim=Decimal(str(item.get("kullandirim") or "0.00")),
                    tutar=Decimal(str(item.get("tutar") or "0.00")),
                    anapara=Decimal(str(item.get("anapara") or "0.00")),
                    faiz=Decimal(str(item.get("faiz") or "0.00")),
                    guclendirme=Decimal(str(item.get("guclendirme") or "0.00")),
                    guclendirme_kalemleri=[
                        Decimal(str(x)) for x in (item.get("guclendirme_kalemleri") or [])
                    ],
                    txn=str(item.get("txn") or ""),
                    kisa_ad=str(item.get("kisa_ad") or ""),
                    ortak_kodu=str(item.get("ortak_kodu") or ""),
                    atlandi=bool(item.get("atlandi", False)),
                    atlama_nedeni=str(item.get("atlama_nedeni") or ""),
                    uyari=str(item.get("uyari") or ""),
                    kaynak_satir=int(item.get("kaynak_satir") or 0),
                )
            )
        rapor_sonucu = None
        rv = veri.get("rapor_sonucu")
        if isinstance(rv, dict):
            sube_tah = rv.get("sube_toplami_tahsilat")
            sube_kul = rv.get("sube_toplami_kullandirim")
            rapor_sonucu = RaporSonucu(
                kayitlar=kayitlar,
                sube_toplami_tahsilat=Decimal(str(sube_tah)) if sube_tah is not None else None,
                sube_toplami_kullandirim=Decimal(str(sube_kul)) if sube_kul is not None else None,
                hesaplanan_tahsilat=Decimal(str(rv.get("hesaplanan_tahsilat") or "0.00")),
                hesaplanan_kullandirim=Decimal(str(rv.get("hesaplanan_kullandirim") or "0.00")),
                sagl_tamam=bool(rv.get("sagl_tamam", False)),
                uyarilar=list(rv.get("uyarilar") or []),
                kodlama=str(rv.get("kodlama") or ""),
            )
        ortaklar: dict[int, OrtakSonucu] = {}
        for k_sira, ov in (veri.get("ortaklar") or {}).items():
            if not isinstance(ov, dict):
                continue
            secilen = _dh_coz(ov.get("secilen"))
            adaylar = [d for d in (_dh_coz(a) for a in (ov.get("adaylar") or [])) if d is not None]
            ortaklar[int(k_sira)] = OrtakSonucu(
                durum=str(ov.get("durum") or ""),
                kilit=str(ov.get("kilit") or ""),
                secilen=secilen,
                adaylar=adaylar,
                mesaj=str(ov.get("mesaj") or ""),
            )
        th_durum: dict[int, tuple[str, str]] = {}
        for k_sira, dv in (veri.get("th_durum") or {}).items():
            if isinstance(dv, (list, tuple)) and len(dv) == 2:
                th_durum[int(k_sira)] = (str(dv[0]), str(dv[1]))
        return {
            "mod": str(veri["mod"]),
            "etiket": str(veri.get("etiket") or ""),
            "kagit_toplam": str(veri.get("kagit_toplam") or ""),
            "kayitlar": kayitlar,
            "rapor_sonucu": rapor_sonucu,
            "ortaklar": ortaklar,
            "th_durum": th_durum,
        }
    except Exception:
        return None


def oturum_sil(yol: Path | None = None) -> None:
    yol = OTURUM_DOSYASI if yol is None else yol
    try:
        if yol.exists():
            yol.unlink()
    except OSError:
        try:
            yol.write_text("{}", encoding="utf-8")
        except OSError:
            pass


# ---- Gün Havuzu (Toplu Halkbank .txt Yükleme ve Gün Seçici) ----

HAVUZ_DOSYASI = _uygulama_dizini() / "gun_havuzu.json"


def _tarih_sirasi(tarih: str) -> tuple[int, int, int]:
    """'GG.AA.YYYY' metnini kronolojik sıralama demetine çevirir."""
    t = (tarih or "").strip()
    if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", t):
        g, a, y = t.split(".")
        return (int(y), int(a), int(g))
    return (9999, 99, 99)


def _kayit_sozluk(k: Kayit) -> dict:
    return {
        "sira": k.sira,
        "islem_tarihi": k.islem_tarihi,
        "uye_must_no": k.uye_must_no,
        "ad_soyad": k.ad_soyad,
        "kp_no": k.kp_no,
        "kullandirim": f"{k.kullandirim:.2f}",
        "tutar": f"{k.tutar:.2f}",
        "anapara": f"{k.anapara:.2f}",
        "faiz": f"{k.faiz:.2f}",
        "guclendirme": f"{k.guclendirme:.2f}",
        "guclendirme_kalemleri": [f"{x:.2f}" for x in k.guclendirme_kalemleri],
        "txn": k.txn,
        "kisa_ad": k.kisa_ad,
        "ortak_kodu": k.ortak_kodu,
        "atlandi": k.atlandi,
        "atlama_nedeni": k.atlama_nedeni,
        "uyari": k.uyari,
        "kaynak_satir": k.kaynak_satir,
    }


def _kayit_coz(item: dict) -> Kayit:
    return Kayit(
        sira=int(item["sira"]),
        islem_tarihi=str(item.get("islem_tarihi") or ""),
        uye_must_no=str(item.get("uye_must_no") or ""),
        ad_soyad=str(item.get("ad_soyad") or ""),
        kp_no=str(item.get("kp_no") or ""),
        kullandirim=Decimal(str(item.get("kullandirim") or "0.00")),
        tutar=Decimal(str(item.get("tutar") or "0.00")),
        anapara=Decimal(str(item.get("anapara") or "0.00")),
        faiz=Decimal(str(item.get("faiz") or "0.00")),
        guclendirme=Decimal(str(item.get("guclendirme") or "0.00")),
        guclendirme_kalemleri=[
            Decimal(str(x)) for x in (item.get("guclendirme_kalemleri") or [])
        ],
        txn=str(item.get("txn") or ""),
        kisa_ad=str(item.get("kisa_ad") or ""),
        ortak_kodu=str(item.get("ortak_kodu") or ""),
        atlandi=bool(item.get("atlandi", False)),
        atlama_nedeni=str(item.get("atlama_nedeni") or ""),
        uyari=str(item.get("uyari") or ""),
        kaynak_satir=int(item.get("kaynak_satir") or 0),
    )


def _rapor_sozluk(r: RaporSonucu) -> dict:
    return {
        "sube_toplami_tahsilat": f"{r.sube_toplami_tahsilat:.2f}" if r.sube_toplami_tahsilat is not None else None,
        "sube_toplami_kullandirim": f"{r.sube_toplami_kullandirim:.2f}" if r.sube_toplami_kullandirim is not None else None,
        "hesaplanan_tahsilat": f"{r.hesaplanan_tahsilat:.2f}",
        "hesaplanan_kullandirim": f"{r.hesaplanan_kullandirim:.2f}",
        "sagl_tamam": bool(r.sagl_tamam),
        "uyarilar": list(r.uyarilar),
        "kodlama": str(r.kodlama or ""),
        "kayitlar": [_kayit_sozluk(k) for k in r.kayitlar],
    }


def _rapor_coz(rv: dict) -> RaporSonucu:
    kayitlar = [_kayit_coz(item) for item in (rv.get("kayitlar") or []) if isinstance(item, dict)]
    sube_tah = rv.get("sube_toplami_tahsilat")
    sube_kul = rv.get("sube_toplami_kullandirim")
    return RaporSonucu(
        kayitlar=kayitlar,
        sube_toplami_tahsilat=Decimal(str(sube_tah)) if sube_tah is not None else None,
        sube_toplami_kullandirim=Decimal(str(sube_kul)) if sube_kul is not None else None,
        hesaplanan_tahsilat=Decimal(str(rv.get("hesaplanan_tahsilat") or "0.00")),
        hesaplanan_kullandirim=Decimal(str(rv.get("hesaplanan_kullandirim") or "0.00")),
        sagl_tamam=bool(rv.get("sagl_tamam", False)),
        uyarilar=list(rv.get("uyarilar") or []),
        kodlama=str(rv.get("kodlama") or ""),
    )


def havuz_yukle(yol: Path | None = None) -> dict[str, dict]:
    yol = HAVUZ_DOSYASI if yol is None else Path(yol)
    if not yol.exists():
        return {}
    try:
        veri = json.loads(yol.read_text(encoding="utf-8"))
        if not isinstance(veri, dict):
            return {}
        ham_gunler = veri.get("gunler") if isinstance(veri.get("gunler"), dict) else {}
        havuz: dict[str, dict] = {}
        for tarih, item in ham_gunler.items():
            if not isinstance(item, dict) or not isinstance(item.get("rapor_sonucu"), dict):
                continue
            rs = _rapor_coz(item["rapor_sonucu"])
            if not rs.kayitlar:
                continue
            t = str(item.get("tarih") or tarih).strip()
            havuz[t] = {
                "tarih": t,
                "rapor_sonucu": rs,
                "kaynaklar": [str(x) for x in (item.get("kaynaklar") or []) if str(x).strip()],
                "islendi": bool(item.get("islendi", False)),
            }
        return havuz
    except Exception:
        return {}


def havuz_kaydet(havuz: dict[str, dict], yol: Path | None = None) -> None:
    yol = HAVUZ_DOSYASI if yol is None else Path(yol)
    if not havuz:
        try:
            if yol.exists():
                yol.unlink()
        except OSError:
            pass
        return
    sirali = sorted(havuz.keys(), key=_tarih_sirasi)
    veri = {
        "gunler": {
            g: {
                "tarih": g,
                "kaynaklar": list(havuz[g].get("kaynaklar") or []),
                "islendi": bool(havuz[g].get("islendi", False)),
                "rapor_sonucu": _rapor_sozluk(havuz[g]["rapor_sonucu"]),
            }
            for g in sirali
        }
    }
    try:
        yol.write_text(json.dumps(veri, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def havuz_rapor_ekle(
    havuz: dict[str, dict],
    sonuc: RaporSonucu,
    dosya_adi: str,
) -> tuple[list[str], list[str]]:
    """Raporu günlerine ayırıp havuza ekler; aynı dosya aynı gün için mükerrer eklenmez."""
    eklenen: list[str] = []
    atlanan: list[str] = []
    gunler = sorted({k.islem_tarihi for k in sonuc.kayitlar if k.islem_tarihi}, key=_tarih_sirasi)
    for gun in gunler:
        sonuc_g = rapor.rapor_gun_filtrele(sonuc, [gun])
        if gun in havuz:
            kaynaklar = list(havuz[gun].get("kaynaklar") or [])
            if dosya_adi in kaynaklar:
                atlanan.append(gun)
                continue
            birlesik = rapor.rapor_birlestir(havuz[gun]["rapor_sonucu"], sonuc_g)
            kaynaklar.append(dosya_adi)
            havuz[gun] = {
                "tarih": gun,
                "rapor_sonucu": birlesik,
                "kaynaklar": kaynaklar,
                "islendi": False,
            }
            eklenen.append(gun)
        else:
            havuz[gun] = {
                "tarih": gun,
                "rapor_sonucu": sonuc_g,
                "kaynaklar": [dosya_adi],
                "islendi": False,
            }
            eklenen.append(gun)
    return eklenen, atlanan


# ---- Tema: Lüks Beyaz (Varsayılan) / Modern Koyu Çift Modlu Renk Sistemi ----
RENK = {
    "zemin": ("#F4F5F8", "#111318"),
    "panel_koyu": ("#FFFFFF", "#161920"),
    "kart": ("#FFFFFF", "#1C2029"),
    "kenar": ("#E6E8EF", "#2A303C"),
    "giris": ("#F8FAFC", "#14171F"),
    "vurgu": ("#1E293B", "#3B82F6"),
    "vurgu_koyu": ("#0F172A", "#2563EB"),
    "baslat": ("#0F766E", "#10B981"),
    "baslat_koyu": ("#115E59", "#059669"),
    "tehlike": ("#DC2626", "#EF4444"),
    "tehlike_koyu": ("#B91C1C", "#DC2626"),
    "ikincil": ("#FFFFFF", "#232834"),
    "ikincil_koyu": ("#F1F5F9", "#2D3342"),
    "yazi": ("#0F172A", "#F1F5F9"),
    "buton_yazi": ("#FFFFFF", "#FFFFFF"),
    "soluk": ("#64748B", "#94A3B8"),
    "alt_yazi": ("#334155", "#CBD5E1"),
    "ok": ("#BBF7D0", "#14532D"),
    "uyari": ("#FED7AA", "#7C2D12"),
    "hata": ("#FECACA", "#7F1D1D"),
    "atlandi": ("#E2E8F0", "#1F2430"),
    "isleniyor": ("#BFDBFE", "#1E3A8A"),
    "zebra": ("#F1F5F9", "#1E232E"),
    "ok_yazi": ("#0F766E", "#34D399"),
    "uyari_yazi": ("#B45309", "#FBBF24"),
    "hata_yazi": ("#B91C1C", "#F87171"),
    "vurgu_yazi": ("#1E3A5F", "#93C5FD"),
    "rozet_bg": ("#F1F5F9", "#232834"),
    "ok_rozet": ("#D1FAE5", "#14532D"),
    "uyari_rozet": ("#FFEDD5", "#7C2D12"),
    "islem_rozet": ("#DBEAFE", "#1E3A8A"),
    "toast_bg": ("#1E293B", "#F1F5F9"),
    "toast_yazi": ("#FFFFFF", "#0F172A"),
}
DURUM_ETIKET = {
    DURUM_BULUNDU: "ok", DURUM_COKLU: "uyari", DURUM_KONTROL: "uyari",
    DURUM_BULUNAMADI: "hata", DURUM_HATA: "hata",
}
STIL_RENK = {
    "SaglamaOk.TLabel": RENK["ok_yazi"],
    "SaglamaHata.TLabel": RENK["hata_yazi"],
    "Soluk.TLabel": RENK["soluk"],
}


def _aktif_koyu_mu() -> bool:
    return ctk.get_appearance_mode().lower() == "dark"


def _renk_sec(renk: str | tuple[str, str]) -> str:
    if isinstance(renk, tuple):
        return renk[1] if _aktif_koyu_mu() else renk[0]
    return renk


def stil_renk(stil: str) -> str | tuple[str, str]:
    return STIL_RENK.get(stil, RENK["soluk"])


def _renk_karistir(renk1: str, renk2: str, oran: float) -> str:
    """İki #RRGGBB rengi oran (0.0..1.0) ile pürüzsüz karıştırır."""
    t = max(0.0, min(1.0, float(oran)))
    r1, g1, b1 = int(renk1[1:3], 16), int(renk1[3:5], 16), int(renk1[5:7], 16)
    r2, g2, b2 = int(renk2[1:3], 16), int(renk2[3:5], 16), int(renk2[5:7], 16)
    r = round(r1 + (r2 - r1) * t)
    g = round(g1 + (g2 - g1) * t)
    b = round(b1 + (b2 - b1) * t)
    return f"#{r:02x}{g:02x}{b:02x}"


def _f(boyut: int = 12, agirlik: str = "normal", aile: str = "Segoe UI") -> ctk.CTkFont:
    olcekli = boyut + (2 if boyut <= 11 else 1)
    return ctk.CTkFont(family=aile, size=olcekli, weight=agirlik)


_DUGME_PALET = {
    "ana": dict(fg_color=RENK["vurgu"], hover_color=RENK["vurgu_koyu"], text_color=RENK["buton_yazi"],
                border_width=0, border_color=RENK["vurgu"]),
    "baslat": dict(fg_color=RENK["baslat"], hover_color=RENK["baslat_koyu"], text_color=RENK["buton_yazi"],
                   border_width=0, border_color=RENK["baslat"]),
    "tehlike": dict(fg_color=("#FEF2F2", "#341B1E"), hover_color=("#FEE2E2", "#472327"),
                    text_color=("#B91C1C", "#FCA5A5"), border_width=1, border_color=("#FECACA", "#6B2D33")),
    "tehlike_dolu": dict(fg_color=RENK["tehlike"], hover_color=RENK["tehlike_koyu"], text_color=RENK["buton_yazi"],
                         border_width=0, border_color=RENK["tehlike"]),
    "ikincil": dict(fg_color=RENK["ikincil"], hover_color=RENK["ikincil_koyu"], text_color=RENK["yazi"],
                    border_width=1, border_color=("#DCE2EC", "#323948")),
    "hayalet": dict(fg_color="transparent", hover_color=("#F1F5F9", "#232834"), text_color=RENK["alt_yazi"],
                    border_width=0, border_color=RENK["kenar"]),
    "uyari": dict(fg_color=("#D97706", "#B45309"), hover_color=("#B45309", "#92400E"),
                  text_color=RENK["buton_yazi"], border_width=0, border_color=("#B45309", "#92400E")),
    "uyari_koyu": dict(fg_color=("#FEF2F2", "#341B1E"), hover_color=("#FEE2E2", "#472327"),
                       text_color=RENK["hata_yazi"], border_width=1, border_color=("#FECACA", "#6B2D33")),
}


def _dugme(master, text: str, command, tur: str = "ana", **kw) -> ctk.CTkButton:
    p = dict(_DUGME_PALET[tur])
    p.update(kw)
    if p.get("image") is None:
        p.pop("image", None)
        p.pop("compound", None)
    yukseklik = p.pop("height", 36)
    boyut = p.pop("font_size", 12)
    yaricap = p.pop("corner_radius", 8)
    agirlik = p.pop("font_weight", "bold" if tur in ("ana", "baslat", "tehlike_dolu", "uyari") else "normal")
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=".*CTkImage.*", category=UserWarning)
        return ctk.CTkButton(master, text=text, command=command, corner_radius=yaricap, height=yukseklik,
                             font=_f(boyut, agirlik), text_color_disabled=("#94A3B8", "#64748B"), **p)


def _girdi_kutusu(master, **kw) -> ctk.CTkEntry:
    p = dict(
        fg_color=RENK["giris"],
        border_color=("#DCE2EC", "#323948"),
        text_color=RENK["yazi"],
        placeholder_text_color=RENK["soluk"],
        border_width=1,
        corner_radius=8,
    )
    p.update(kw)
    return ctk.CTkEntry(master, **p)


def _merkez_konumla(pen: tk.Misc, parent: tk.Misc | None, gen: int, yuk: int) -> None:
    pen.update_idletasks()
    if parent is not None and parent.winfo_exists():
        px, py = parent.winfo_rootx(), parent.winfo_rooty()
        pw, ph = parent.winfo_width(), parent.winfo_height()
        if pw > 1 and ph > 1:
            x = px + max(0, (pw - gen) // 2)
            y = py + max(0, (ph - yuk) // 2)
            pen.geometry(f"{gen}x{yuk}+{x}+{y}")
            return
    sw, sh = pen.winfo_screenwidth(), pen.winfo_screenheight()
    pen.geometry(f"{gen}x{yuk}+{(sw - gen) // 2}+{(sh - yuk) // 2}")


class _Tooltip:
    """Fareyle üzerine gelindiğinde kısa, temaya uyumlu Türkçe açıklama balonu gösterir."""

    def __init__(self, widget: tk.Misc, metin: str, gecikme_ms: int = 320):
        self.widget = widget
        self.metin = metin
        self.gecikme_ms = gecikme_ms
        self._aid: str | None = None
        self._pen: tk.Toplevel | None = None
        for hedef in self._hedefler(widget):
            hedef.bind("<Enter>", self._planla, add="+")
            hedef.bind("<Leave>", self._gizle, add="+")
            hedef.bind("<ButtonPress>", self._gizle, add="+")
            hedef.bind("<Destroy>", self._gizle, add="+")

    @staticmethod
    def _hedefler(w: tk.Misc) -> list[tk.Misc]:
        hedefler = [w]
        for attr in ("_canvas", "_text_label", "_image_label"):
            alt = getattr(w, attr, None)
            if alt is not None and alt not in hedefler:
                hedefler.append(alt)
        return hedefler

    def _planla(self, _evt=None) -> None:
        self._iptal()
        try:
            self._aid = self.widget.after(self.gecikme_ms, self._goster)
        except Exception:
            self._aid = None

    def _iptal(self) -> None:
        if self._aid is not None:
            try:
                self.widget.after_cancel(self._aid)
            except Exception:
                pass
            self._aid = None

    def _goster(self) -> None:
        self._aid = None
        if self._pen is not None or not self.metin:
            return
        try:
            if not self.widget.winfo_exists():
                return
            x = self.widget.winfo_rootx() + 12
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
            pen = tk.Toplevel(self.widget)
            pen.overrideredirect(True)
            try:
                pen.attributes("-topmost", True)
            except Exception:
                pass
            arka = _renk_sec(RENK["toast_bg"])
            yazi = _renk_sec(RENK["toast_yazi"])
            lbl = tk.Label(
                pen, text=self.metin, justify="left", wraplength=280,
                background=arka, foreground=yazi, relief="flat",
                font=("Segoe UI", 9), padx=10, pady=6,
            )
            lbl.pack()
            pen.update_idletasks()
            sw = pen.winfo_screenwidth()
            pw = pen.winfo_reqwidth()
            if x + pw > sw - 12:
                x = max(12, sw - pw - 12)
            pen.geometry(f"+{x}+{y}")
            self._pen = pen
        except Exception:
            self._pen = None

    def _gizle(self, _evt=None) -> None:
        self._iptal()
        if self._pen is not None:
            try:
                if self._pen.winfo_exists():
                    self._pen.destroy()
            except Exception:
                pass
            self._pen = None


# ---- Modern Özel Mesaj Kutusu (tkinter.messagebox yerine) ----

class OzelMesajKutusu(ctk.CTkToplevel):
    """Standart Windows messagebox yerine yumuşak, temiz ve modern bildirim penceresi."""

    _TIP_STIL = {
        "bilgi": ("i", ("#EFF6FF", "#17253B"), ("#1E40AF", "#93C5FD")),
        "uyari": ("!", ("#FFFBEB", "#2E2514"), ("#B45309", "#FBBF24")),
        "hata": ("!", ("#FEF2F2", "#341B1E"), ("#B91C1C", "#F87171")),
        "soru": ("?", ("#F1F5F9", "#232834"), ("#1E293B", "#CBD5E1")),
        "girdi": ("✎", ("#F1F5F9", "#232834"), ("#1E293B", "#CBD5E1")),
    }

    def __init__(self, parent, baslik: str, mesaj: str, tip: str = "bilgi",
                 varsayilan: str = "", vurgu: str = "ana") -> None:
        super().__init__(parent, fg_color=RENK["zemin"])
        self.sonuc: bool | str | None = False if tip == "soru" else None
        self.title(baslik)
        self.resizable(True, True)
        if parent is not None and parent.winfo_exists():
            try:
                if parent.state() == "iconic":
                    parent.deiconify()
            except Exception:
                pass
            self.transient(parent)

        simge, rozet_bg, rozet_yazi = self._TIP_STIL.get(tip, ("i", RENK["rozet_bg"], RENK["yazi"]))
        if tip == "soru":
            if vurgu in ("uyari", "uyari_koyu"):
                simge, rozet_bg, rozet_yazi = ("!", ("#FFFBEB", "#2E2514"), ("#B45309", "#FBBF24"))
            elif vurgu in ("tehlike", "tehlike_dolu", "hata"):
                simge, rozet_bg, rozet_yazi = ("!", ("#FEF2F2", "#341B1E"), ("#B91C1C", "#F87171"))

        kutu = ctk.CTkFrame(self, fg_color=RENK["kart"], corner_radius=12,
                            border_width=1, border_color=RENK["kenar"])
        kutu.pack(fill="both", expand=True, padx=14, pady=14)

        # 1. Üst Başlık Bölümü
        ust = ctk.CTkFrame(kutu, fg_color="transparent")
        ust.pack(side="top", fill="x", padx=22, pady=(18, 10))
        ctk.CTkLabel(
            ust, text=simge, width=32, height=32, corner_radius=16,
            fg_color=rozet_bg, text_color=rozet_yazi, font=_f(14, "bold"),
        ).pack(side="left", padx=(0, 12))
        ctk.CTkLabel(
            ust, text=baslik, font=_f(15, "bold"), text_color=RENK["yazi"], anchor="w",
        ).pack(side="left", fill="x", expand=True)

        # 2. Alt Buton Bölümü (Aşağıya sabitlenmiş - kesilmez)
        alt = ctk.CTkFrame(kutu, fg_color="transparent")
        alt.pack(side="bottom", fill="x", padx=22, pady=(12, 18))

        ctk.CTkFrame(kutu, fg_color=RENK["kenar"], height=1).pack(side="bottom", fill="x", padx=22, pady=(0, 2))

        if tip == "soru":
            btn_vurgu = "tehlike_dolu" if vurgu == "tehlike" else (vurgu if vurgu in _DUGME_PALET else "ana")
            self.btn_evet = _dugme(alt, "Evet", self._onayla, btn_vurgu, width=116, height=36)
            self.btn_evet.pack(side="right")
            self.btn_hayir = _dugme(alt, "Hayır", self._reddet, "ikincil", width=116, height=36)
            self.btn_hayir.pack(side="right", padx=(0, 10))
        elif tip == "girdi":
            _dugme(alt, "İptal", self._reddet, "ikincil", width=108, height=36).pack(side="right")
            _dugme(alt, "Tamam", self._onayla, "ana", width=108, height=36).pack(side="right", padx=(0, 10))
        else:
            _dugme(alt, "Tamam", self._onayla, "ana", width=116, height=36).pack(side="right")

        # 3. Orta İçerik Bölümü
        orta = ctk.CTkFrame(kutu, fg_color="transparent")
        orta.pack(side="top", fill="both", expand=True, padx=22, pady=(2, 10))

        self._girdi_var = tk.StringVar(value=varsayilan)
        ent = None
        if tip == "girdi":
            ent = _girdi_kutusu(orta, textvariable=self._girdi_var, height=38, font=_f(13, "bold"))
            ent.pack(side="bottom", fill="x", pady=(12, 0))

        satirlar = [s for s in (mesaj or "").strip().split("\n") if s is not None]
        uzun_mu = len(mesaj or "") > 280 or len(satirlar) > 6
        if uzun_mu:
            txt = ctk.CTkTextbox(
                orta,
                font=_f(12),
                fg_color=RENK["giris"],
                text_color=RENK["alt_yazi"],
                border_width=1,
                border_color=RENK["kenar"],
                corner_radius=8,
                wrap="word",
            )
            txt.pack(fill="both", expand=True)
            txt.insert("1.0", (mesaj or "").strip())
            txt.configure(state="disabled")
        else:
            lbl = ctk.CTkLabel(
                orta,
                text=(mesaj or "").strip(),
                font=_f(12),
                text_color=RENK["alt_yazi"],
                justify="left",
                anchor="w",
                wraplength=468,
            )
            lbl.pack(fill="both", expand=True, anchor="w")

        self._tip = tip
        self.protocol("WM_DELETE_WINDOW", self._reddet)
        self.bind("<Escape>", lambda _e: self._reddet())
        self.bind("<Return>", lambda _e: self._onayla())
        self.bind("<KP_Enter>", lambda _e: self._onayla())

        self.update_idletasks()
        hesapli_satir = sum(max(1, (len(s) // 52) + 1) for s in satirlar)
        metin_tahmini = min(220, max(60, hesapli_satir * 22))
        toplam_yuk = 160 + metin_tahmini + (48 if tip == "girdi" else 0)

        gen = max(510, min(610, self.winfo_reqwidth() + 28))
        yuk = max(235, min(560, max(toplam_yuk, self.winfo_reqheight() + 18)))
        self.minsize(470, 210)
        _merkez_konumla(self, parent, gen, yuk)
        self.update()
        try:
            self.grab_set()
        except Exception:
            pass
        self.lift()
        self.focus_force()
        self.after(260, lambda: (self.lift(), self.focus_force()) if self.winfo_exists() else None)
        if tip in ("bilgi", "uyari", "hata"):
            _bildirim_sesi_cal()
        if ent is not None:
            ent.focus_set()
            ent.select_range(0, "end")

    def _onayla(self) -> None:
        if self._tip == "soru":
            self.sonuc = True
        elif self._tip == "girdi":
            self.sonuc = self._girdi_var.get()
        else:
            self.sonuc = True
        try:
            self.grab_release()
        except Exception:
            pass
        self.destroy()

    def _reddet(self) -> None:
        if self._tip == "soru":
            self.sonuc = False
        else:
            self.sonuc = None
        try:
            self.grab_release()
        except Exception:
            pass
        self.destroy()

    @staticmethod
    def _odak_geri_ver(parent) -> None:
        if parent is not None:
            try:
                if parent.winfo_exists():
                    parent.lift()
                    parent.focus_set()
            except Exception:
                pass

    @classmethod
    def bilgi(cls, parent, baslik: str, mesaj: str) -> None:
        d = cls(parent, baslik, mesaj, tip="bilgi")
        d.wait_window()
        cls._odak_geri_ver(parent)

    @classmethod
    def uyari(cls, parent, baslik: str, mesaj: str) -> None:
        d = cls(parent, baslik, mesaj, tip="uyari")
        d.wait_window()
        cls._odak_geri_ver(parent)

    @classmethod
    def hata(cls, parent, baslik: str, mesaj: str) -> None:
        d = cls(parent, baslik, mesaj, tip="hata")
        d.wait_window()
        cls._odak_geri_ver(parent)

    @classmethod
    def soru(cls, parent, baslik: str, mesaj: str, vurgu: str = "ana") -> bool:
        d = cls(parent, baslik, mesaj, tip="soru", vurgu=vurgu)
        d.wait_window()
        cls._odak_geri_ver(parent)
        return bool(d.sonuc)

    @classmethod
    def girdi(cls, parent, baslik: str, mesaj: str, varsayilan: str = "") -> str | None:
        d = cls(parent, baslik, mesaj, tip="girdi", varsayilan=varsayilan)
        d.wait_window()
        cls._odak_geri_ver(parent)
        return d.sonuc if isinstance(d.sonuc, str) else None


class Uygulama(ctk.CTk):
    def __init__(self) -> None:
        kayitli_ayar = Ayarlar.yukle()
        ctk.set_appearance_mode(ctk_tema_modu(kayitli_ayar.tema))
        ctk.set_default_color_theme("blue")
        super().__init__(fg_color=RENK["zemin"])
        self.ayar = kayitli_ayar
        self.title("TOKBYS Fiş Giriş Otomasyonu")
        self.geometry("1160x700")
        self.minsize(1020, 640)
        self._ikon_img: tk.PhotoImage | None = None
        self._logo_img: tk.PhotoImage | None = None
        self._lbl_logo: tk.Label | None = None
        self._nemrut_banner_img: tk.PhotoImage | None = None
        self._nemrut_bos_img: tk.PhotoImage | None = None
        self._nemrut_yan_img: tk.PhotoImage | None = None
        self._lbl_nemrut_bos: tk.Label | None = None
        self._bos_canvas: tk.Canvas | None = None
        self._ikonlar: dict[str, tk.PhotoImage] = {}
        try:
            ico_yol = _varlik_yolu("tokbys_icon.ico")
            if ico_yol is not None:
                self.iconbitmap(default=str(ico_yol))
            png256_yol = _varlik_yolu("tokbys_logo_256.png")
            if png256_yol is not None:
                self._ikon_img = tk.PhotoImage(file=str(png256_yol))
                self.iconphoto(True, self._ikon_img)
            logo_yol = _varlik_yolu("tokbys_logo.png")
            if logo_yol is not None:
                self._logo_img = tk.PhotoImage(file=str(logo_yol))
            banner_yol = _varlik_yolu("nemrut_banner.png")
            if banner_yol is not None:
                self._nemrut_banner_img = tk.PhotoImage(file=str(banner_yol))
            bos_yol = _varlik_yolu("nemrut_bos.png")
            if bos_yol is not None:
                self._nemrut_bos_img = tk.PhotoImage(file=str(bos_yol))
            yan_yol = _varlik_yolu("nemrut_yan.png")
            if yan_yol is not None:
                self._nemrut_yan_img = tk.PhotoImage(file=str(yan_yol))
            for ik_ad in ("dosya", "liste", "havuz", "tarayici", "baglan", "eslestir",
                          "baslat", "durdur", "ayar", "yardim", "tur"):
                ik_yol = _varlik_yolu(f"ikon_{ik_ad}.png")
                if ik_yol is not None:
                    self._ikonlar[ik_ad] = tk.PhotoImage(file=str(ik_yol))
        except Exception:
            pass

        self.olaylar: queue.Queue = queue.Queue()
        self.eslesme_kaydi = EslesmeKaydi()
        self.isci = TarayiciIscisi(self.olaylar, self.eslesme_kaydi)
        self.isci.start()

        self.kayitlar: list[Kayit] = []
        self.rapor_sonucu: RaporSonucu | None = None
        self.mod: str | None = None            # "TH" / "KOM"
        self.ortaklar: dict[int, OrtakSonucu] = {}
        self.th_durum: dict[int, tuple[str, str]] = {}   # sira -> (Durum metni, renk etiketi)
        self.gun_havuzu: dict[str, dict] = havuz_yukle()
        self._gecmis_kayitlar: list[dict] = []           # Ctrl+Z geri alma yığını
        self.baglam: dict = {}
        self.mesgul = False

        ilk_son_islem = kayitli_ayar.son_islem_bilgisi or "Henüz tamamlanan işlem yok"

        self.oto_kaydet = tk.BooleanVar(value=False)   # Güvenli Test Modu: varsayılan KAPALI
        self.takip_normal_sec = tk.BooleanVar(value=True)
        self.takip_tahsilat_sec = tk.BooleanVar(value=True)
        self.dosya_yazi = tk.StringVar(value="Henüz liste yüklenmedi")
        self.son_islem_yazi = tk.StringVar(value=f"Son İşlem: {ilk_son_islem}")
        self.baglanti_yazi = tk.StringVar(value="Bağlı değil")
        self.ilerleme_yazi = tk.StringVar(value="0 / 0")
        self.son_log_yazi = tk.StringVar(value="Hazır — Sol menüden liste yükleyerek başlayın.")
        self.ara_var = tk.StringVar()
        self._ara_son_metin = ""
        self._ara_son_index = -1
        self._ara_vurgulu_iid: str | None = None
        self._sorunlular_ustte: bool = False
        self._tur_kart: ctk.CTkFrame | None = None
        self._tur_adim: int = 0
        self._tur_vurgulu_btn = None
        self._tur_eski_kenar = None
        self._tur_ornek_yuklendi: bool = False
        self._tur_ilk_acilis: bool = False
        self._log_acik = False
        self._temizlik_no = 0          # Her "Listeyi Temizle"de artar; eski pencerelerin listeyi geri getirmesini önler
        self._toast_cerceve: ctk.CTkFrame | None = None
        self._kod_onizle_cb = None                     # Komisyon penceresi anlık önizleme callback'i
        self._aday_ara_cb = None                       # Ortak seçici canlı TOKBYS arama callback'i
        self._maas_durum_cb = None                     # Maaş bordrosu penceresi satır durum callback'i
        self._maas_sonuc_cb = None                     # Maaş bordrosu penceresi sonuç/kilit callback'i
        self._maas_pen = None                          # Açık Maaş bordrosu penceresi referansı
        self._maas_hazir_mi: bool = False              # Açık Maaş penceresinde dengeli bordro hazır mı
        self._ana_sayfa_gorunumu: bool = False         # True ise liste yüklü olsa bile 4 kartlı ekran görünür
        self._acik_pencereler: dict[str, ctk.CTkToplevel] = {}  # Tek-örnek modal pencereler
        self._dosya_seciliyor: bool = False            # Dosya seçici çift açılış kilidi
        self._son_atlanan_kayitlar: list[str] = []     # Başlamadan atlanan uyuşmaz/eksik kayıtlar
        self._kagit_toplam_son = ""
        self._aktif_islem: tuple[str, str] | None = None

        # Mikro-animasyon durumları ve zamanlayıcı kimlikleri (after_cancel için)
        self._kapaniyor = False
        self.bekleyen_guncelleme: GuncellemeBilgisi | None = None
        self.hazir_guncelleme_yolu: Path | None = None
        self._guncelleme_indiriliyor = False
        self._guncelleme_pen = None
        self._guncelleme_prog = None
        self._guncelleme_yazi_var = tk.StringVar(value="Hazırlanıyor...")
        self._anim_ids: dict[str, str | None] = {
            "sayac": None,
            "prog": None,
            "nabiz": None,
            "olay": None,
            "guncelleme": None,
            "toast": None,
            "rehber": None,
        }
        self._prog_mevcut: float = 0.0
        self._prog_hedef: float = 0.0
        self._nabiz_faz: float = 0.0
        self._kpi_mevcut: dict[str, Decimal] = {
            "isl": Decimal("0"),
            "top": Decimal("0.00"),
            "sube": Decimal("0.00"),
            "bul": Decimal("0"),
        }

        self._stil()
        self._arayuz()
        self._butonlari_guncelle()
        self.bind("<Control-z>", self._geri_al)
        self.bind("<Control-Z>", self._geri_al)
        self.bind("<FocusIn>", self._modal_one_getir)
        self.bind("<Button-1>", self._modal_one_getir)
        self.protocol("WM_DELETE_WINDOW", self._kapat)
        self._anim_ids["olay"] = self.after(100, self._olaylari_isle)
        self._nabiz_baslat()
        self._log("Hazır. Liste yükleyin, tarayıcıdan Fiş İşlemleri'ni açın ve fişi başlatın.")
        self._oturum_baslangicta_yukle()
        self._anim_ids["guncelleme"] = self.after(600, self._guncelleme_kontrol_baslat)
        if not kayitli_ayar.rehber_gosterildi and "unittest" not in sys.modules:
            self._anim_ids["rehber"] = self.after(450, self._ilk_acilis_rehberi)

    def _pencere_one_getir_varsa(self, anahtar: str) -> bool:
        """Aynı modal pencere zaten açıksa ikinciyi açmadan öne getirir."""
        p = self._acik_pencereler.get(anahtar)
        if p is None:
            return False
        try:
            if p.winfo_exists():
                p.deiconify()
                p.lift()
                p.focus_force()
                return True
        except Exception:
            pass
        self._acik_pencereler.pop(anahtar, None)
        return False

    def _modal_one_getir(self, _evt=None) -> None:
        """Windows'ta açık modal pencere ana pencerenin arkasında kalıp tıklamayı kilitlemesin."""
        if self._kapaniyor or not self.winfo_exists():
            return
        try:
            aktif_grab = self.grab_current()
        except Exception:
            return
        if aktif_grab is None or aktif_grab is self:
            return
        try:
            if aktif_grab.winfo_exists():
                aktif_grab.deiconify()
                aktif_grab.lift()
                aktif_grab.focus_force()
            else:
                self.grab_release()
        except Exception:
            try:
                self.grab_release()
            except Exception:
                pass

    # ------------------------------------------------------------------ stil
    def _stil(self) -> None:
        """CTk'nin karşılığı olmayan tablo (Treeview) için Açık/Koyu temaya uyumlu modern ttk stili."""
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure(
            "Treeview",
            rowheight=38,
            background=_renk_sec(RENK["kart"]),
            fieldbackground=_renk_sec(RENK["kart"]),
            foreground=_renk_sec(RENK["yazi"]),
            borderwidth=0,
            relief="flat",
            font=("Segoe UI", 11),
        )
        s.configure(
            "Treeview.Heading",
            font=("Segoe UI Semibold", 10),
            background=_renk_sec(RENK["giris"]),
            foreground=_renk_sec(RENK["soluk"]),
            bordercolor=_renk_sec(RENK["kenar"]),
            borderwidth=0,
            relief="flat",
            padding=(10, 9),
        )
        s.map("Treeview.Heading", background=[("active", _renk_sec(RENK["ikincil_koyu"]))])

        def _harita(opt):
            return [e for e in s.map("Treeview", query_opt=opt) if e[:2] != ("!disabled", "!selected")]

        s.map(
            "Treeview",
            foreground=_harita("foreground") + [("selected", _renk_sec(RENK["buton_yazi"]))],
            background=_harita("background") + [("selected", _renk_sec(RENK["vurgu"]))],
        )

    def _tablo_etiketlerini_guncelle(self) -> None:
        if not hasattr(self, "tablo"):
            return
        koyu = _aktif_koyu_mu()
        durum_yazi = {
            "ok": ("#064E3B", "#ECFDF5"),
            "uyari": ("#7C2D12", "#FFEDD5"),
            "hata": ("#7F1D1D", "#FEE2E2"),
            "isleniyor": ("#1E3A8A", "#DBEAFE"),
            "atlandi": RENK["soluk"],
            "zebra": RENK["yazi"],
        }
        for etiket in ("ok", "uyari", "hata", "atlandi", "isleniyor", "zebra"):
            self.tablo.tag_configure(
                etiket, background=_renk_sec(RENK[etiket]), foreground=_renk_sec(durum_yazi[etiket])
            )
        self.tablo.tag_configure(
            "bulunan",
            background=("#93C5FD", "#1D4ED8")[1 if koyu else 0],
            foreground=_renk_sec(RENK["yazi"]),
        )

    def _tema_uygula(self, tema: str) -> None:
        ctk.set_appearance_mode(ctk_tema_modu(tema))
        self._stil()
        self._tablo_etiketlerini_guncelle()
        self._secim_gostergesi_guncelle()
        self._ozeti_guncelle()
        if self._lbl_logo is not None and self._lbl_logo.winfo_exists():
            self._lbl_logo.configure(bg=_renk_sec(RENK["panel_koyu"]))
        if self._lbl_nemrut_bos is not None and self._lbl_nemrut_bos.winfo_exists():
            self._lbl_nemrut_bos.configure(bg=_renk_sec(RENK["kart"]))
        if self._bos_canvas is not None and self._bos_canvas.winfo_exists():
            self._bos_canvas.configure(bg=_renk_sec(RENK["kart"]))
        self._nabiz_uygula()
        self._coklu_dekont_goster()

    def _baslik_banner_yerlestir(self, event=None) -> None:
        if (
            self._kapaniyor
            or getattr(self, "_canvas_banner_id", None) is None
            or not hasattr(self, "_baslik_canvas")
            or not self._baslik_canvas.winfo_exists()
        ):
            return
        gen = event.width if event is not None else self._baslik_canvas.winfo_width()
        if gen > 1:
            self._baslik_canvas.coords(self._canvas_banner_id, gen, 36)

    def _baslik_dosya_guncelle(self, *_a) -> None:
        if (
            self._kapaniyor
            or not hasattr(self, "_baslik_canvas")
            or not self._baslik_canvas.winfo_exists()
        ):
            return
        self._baslik_canvas.itemconfigure(self._canvas_dosya_id, text=self.dosya_yazi.get())

    def _coklu_dekont_goster(self) -> None:
        """Ana ekrandaki Çoklu Dekont Modu rozetini ayara göre günceller."""
        if not hasattr(self, "lbl_coklu_mod") or not self.lbl_coklu_mod.winfo_exists():
            return
        if getattr(self.ayar, "coklu_dekont_modu", False):
            self.lbl_coklu_mod.configure(
                text="● Çoklu Dekont Açık",
                fg_color=RENK["ok_rozet"],
                text_color=RENK["ok_yazi"],
            )
        else:
            self.lbl_coklu_mod.configure(
                text="Çoklu Dekont Kapalı",
                fg_color=RENK["rozet_bg"],
                text_color=RENK["soluk"],
            )

    # --------------------------------------------------------------- arayüz
    @staticmethod
    def _kart(master, **kw) -> ctk.CTkFrame:
        p = dict(fg_color=RENK["kart"], corner_radius=12, border_width=1, border_color=RENK["kenar"])
        p.update(kw)
        return ctk.CTkFrame(master, **p)

    def _arayuz(self) -> None:
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._yan_menu()
        self._ana_alan()

        # Alt bilgi (Footer): zarif ince şerit
        alt = ctk.CTkFrame(self, fg_color=RENK["panel_koyu"], corner_radius=0, height=30,
                           border_width=0)
        alt.grid(row=1, column=0, columnspan=2, sticky="ew")
        alt.grid_propagate(False)
        ctk.CTkFrame(alt, fg_color=RENK["kenar"], height=1).pack(side="top", fill="x")
        ctk.CTkLabel(alt, text=f"TOKBYS Fiş Giriş Otomasyonu  •  v{MEVCUT_SURUM}", font=_f(10),
                     text_color=RENK["soluk"]).pack(side="left", padx=20)
        ctk.CTkLabel(alt, text=GELISTIRICI_IMZA, font=_f(10), text_color=RENK["soluk"]
                     ).pack(side="right", padx=20)

    def _bolum_basligi(self, master, metin: str, ust_bosluk: int = 14) -> None:
        ctk.CTkLabel(
            master, text=metin, font=_f(10, "bold"), text_color=RENK["soluk"], anchor="w",
        ).pack(fill="x", padx=18, pady=(ust_bosluk, 6))

    def _yan_menu(self) -> None:
        yan_dis = ctk.CTkFrame(self, fg_color=RENK["panel_koyu"], corner_radius=0, width=256, border_width=0)
        yan_dis.grid(row=0, column=0, sticky="nsew")
        yan_dis.grid_propagate(False)
        yan_dis.pack_propagate(False)

        # Sağ kenar ince ayırıcı çizgi
        ctk.CTkFrame(yan_dis, fg_color=RENK["kenar"], width=1, corner_radius=0).pack(side="right", fill="y")

        yan = ctk.CTkFrame(yan_dis, fg_color="transparent")
        yan.pack(side="left", fill="both", expand=True)

        yan_marka = tk.Canvas(
            yan, width=255, height=82, bg="#0F172A", bd=0, highlightthickness=0,
        )
        yan_marka.pack(fill="x", pady=(0, 2))
        if self._nemrut_yan_img is not None:
            yan_marka.create_image(0, 0, image=self._nemrut_yan_img, anchor="nw")
        if self._logo_img is not None:
            yan_marka.create_image(18, 40, image=self._logo_img, anchor="w")
        else:
            yan_marka.create_rectangle(18, 23, 22, 57, fill="#3B82F6", outline="")
        yan_marka.create_text(
            66, 30, text="TOKBYS", anchor="w",
            fill="#FFFFFF", font=("Segoe UI", 14, "bold"),
        )
        yan_marka.create_text(
            66, 52, text="Fiş Giriş Otomasyonu", anchor="w",
            fill="#CBD5E1", font=("Segoe UI", 10),
        )
        self._lbl_logo = None

        # 1) Veri Yükle
        self._bolum_basligi(yan, "1. VERİ YÜKLE", ust_bosluk=5)
        self.btn_txt = _dugme(yan, "Tahsilat (Halkbank .txt)", self._halkbank_yukle, "ana",
                              image=self._ikonlar.get("dosya"), compound="left", height=30)
        self.btn_txt.pack(fill="x", padx=16, pady=(0, 3))
        _Tooltip(self.btn_txt, "Halkbank günlük .txt raporundan otomatik Tahsilat (TH) fişi hazırlar.")
        self.btn_havuz = _dugme(yan, "Kayıtlı Günler", self._gun_havuzu_penceresi, "ikincil",
                                image=self._ikonlar.get("havuz"), compound="left", height=30)
        self.btn_havuz.pack(fill="x", padx=16, pady=(0, 3))
        _Tooltip(self.btn_havuz, "Önceden toplu yüklenmiş Halkbank Tahsilat (.txt) günlerini seçip sırayla fişe aktarmanızı sağlar.")
        self.btn_manuel = _dugme(yan, "KOM • Takip / Elle Gir", self._manuel_liste, "ikincil",
                                 image=self._ikonlar.get("liste"), compound="left", height=30)
        self.btn_manuel.pack(fill="x", padx=16, pady=(0, 3))
        _Tooltip(self.btn_manuel, "Komisyon (KOM), Normal Takip (TAKİP), Takip Tahsilatı (TK.TH.) veya elle liste yapıştırıp fiş hazırlar.")
        self.btn_maas = _dugme(yan, "Maaş Bordrosu (PDF)", self._maas_bordrosu_penceresi, "ikincil",
                               image=self._ikonlar.get("dosya"), compound="left", height=30)
        self.btn_maas.pack(fill="x", padx=16, pady=(0, 3))
        _Tooltip(self.btn_maas, "13 kişilik dijital Maaş Bordrosu PDF dosyasından dengeli Maaş Mahsup Fişi oluşturur.")
        self._havuz_butonu_guncelle()

        # 2) TOKBYS Bağlantısı (iki ayrı buton: sıfırdan aç + bağlan/yenile)
        self._bolum_basligi(yan, "2. TOKBYS BAĞLANTISI", ust_bosluk=5)
        self.btn_tarayici_ac = _dugme(
            yan, "Tarayıcıyı Aç", self._tarayici_ac, "ikincil",
            image=self._ikonlar.get("tarayici"), compound="left", height=30,
        )
        self.btn_tarayici_ac.pack(fill="x", padx=16, pady=(0, 3))
        _Tooltip(self.btn_tarayici_ac, "Chrome'u TOKBYS oturumuyla (9222) sıfırdan açar veya öne getirir.")
        self.btn_baglan = _dugme(
            yan, "Tarayıcıya Bağlan", self._baglan, "ikincil",
            image=self._ikonlar.get("baglan"), compound="left", height=30, font_weight="bold",
        )
        self.btn_baglan.pack(fill="x", padx=16, pady=(0, 2))
        _Tooltip(self.btn_baglan, "Açık TOKBYS tarayıcısına ve Fiş İşlemleri ekranına bağlanır / bağlantıyı yeniler.")

        # 3) Fişe İşle
        self._bolum_basligi(yan, "3. FİŞE İŞLE", ust_bosluk=5)
        self.btn_eslestir = _dugme(
            yan, "Ortakları Eşleştir", self._eslestir, "ikincil",
            image=self._ikonlar.get("eslestir"), compound="left", height=30, font_weight="bold",
        )
        self.btn_eslestir.pack(fill="x", padx=16, pady=(0, 3))
        _Tooltip(
            self.btn_eslestir,
            "Listedeki üye kodlarını ve isimlerini TOKBYS'deki 6 haneli ortak numaralarıyla eşleştirir. (Önce veri yükleyin.)",
        )
        self.btn_baslat = _dugme(
            yan, "Önce Veri Yükleyin", self._aktif_islem_baslat, "ikincil",
            image=self._ikonlar.get("baslat"), compound="left", height=34, font_weight="bold",
        )
        self.btn_baslat.pack(fill="x", padx=16, pady=(0, 5))
        ctk.CTkSwitch(
            yan,
            text="Sonunda Otomatik Kaydet",
            variable=self.oto_kaydet,
            command=self._oto_kaydet_degisti,
            font=_f(11),
            text_color=RENK["alt_yazi"],
            progress_color=RENK["baslat"],
            button_color=("#FFFFFF", "#E2E8F0"),
            button_hover_color=("#F8FAFC", "#CBD5E1"),
            fg_color=("#DCE2EC", "#323948"),
        ).pack(anchor="w", padx=16, pady=(0, 5))
        self.btn_durdur = _dugme(
            yan, "Acil Durdur", self._acil_durdur, "tehlike",
            image=self._ikonlar.get("durdur"), compound="left", height=30, font_weight="bold",
        )
        self.btn_durdur.pack(fill="x", padx=16, pady=(0, 2))

        # Sol menü altı: Ayarlar ve Yardım / Güncelleme (her çözünürlükte tam görünür)
        alt_menu = ctk.CTkFrame(yan, fg_color="transparent")
        alt_menu.pack(side="bottom", fill="x", padx=14, pady=(0, 8))
        ctk.CTkFrame(alt_menu, fg_color=RENK["kenar"], height=1).pack(fill="x", padx=4, pady=(0, 4))
        _dugme(alt_menu, "Ayarlar & Hesap Kodları", self._ayarlar_penceresi, "hayalet",
               image=self._ikonlar.get("ayar"), compound="left", height=28, anchor="w").pack(fill="x", pady=(0, 1))
        _dugme(alt_menu, "Yardım & Güncelleme", self._yardim_oneri_penceresi, "hayalet",
               image=self._ikonlar.get("yardim"), compound="left", height=28, anchor="w").pack(fill="x")

    @staticmethod
    def _ozet_ayrac(master) -> None:
        ctk.CTkFrame(master, fg_color=RENK["kenar"], width=1, height=30).pack(side="left", padx=16, pady=10)

    @staticmethod
    def _ozet_hucre(master, baslik: str, ilk: str):
        cer = ctk.CTkFrame(master, fg_color="transparent")
        cer.pack(side="left", pady=8)
        cap = ctk.CTkLabel(cer, text=baslik, font=_f(10), text_color=RENK["soluk"], anchor="w")
        cap.pack(anchor="w")
        val = ctk.CTkLabel(cer, text=ilk, font=_f(14, "bold"), text_color=RENK["yazi"], anchor="w")
        val.pack(anchor="w")
        return val, cap

    def _ana_alan(self) -> None:
        ana = ctk.CTkFrame(self, fg_color="transparent")
        ana.grid(row=0, column=1, sticky="nsew", padx=20, pady=(16, 12))
        ana.grid_columnconfigure(0, weight=1)
        ana.grid_rowconfigure(2, weight=1)

        # 1) Üst Başlık Alanı (Nemrut gün batımı panoramik kapak + altında ince bilgi şeridi)
        baslik_kart = self._kart(ana)
        baslik_kart.grid(row=0, column=0, sticky="ew")

        self._baslik_canvas = tk.Canvas(
            baslik_kart, height=72, bg="#0F172A", bd=0, highlightthickness=0,
        )
        self._baslik_canvas.pack(fill="x", padx=2, pady=(2, 0))
        self._canvas_banner_id = None
        if self._nemrut_banner_img is not None:
            self._canvas_banner_id = self._baslik_canvas.create_image(
                900, 36, image=self._nemrut_banner_img, anchor="e",
            )
        self._baslik_canvas.create_text(
            18, 25, text="İşlem Listesi", anchor="w",
            fill="#FFFFFF", font=("Segoe UI", 18, "bold"),
        )
        self._canvas_dosya_id = self._baslik_canvas.create_text(
            18, 50, text=self.dosya_yazi.get(), anchor="w",
            fill="#E2E8F0", font=("Segoe UI", 11),
        )
        self._baslik_canvas.bind("<Configure>", self._baslik_banner_yerlestir)
        self.dosya_yazi.trace_add("write", self._baslik_dosya_guncelle)

        ctk.CTkFrame(baslik_kart, fg_color=RENK["kenar"], height=1).pack(fill="x", padx=18)

        bilgi_satir = ctk.CTkFrame(baslik_kart, fg_color="transparent")
        bilgi_satir.pack(fill="x", padx=18, pady=(7, 9))

        sag = ctk.CTkFrame(bilgi_satir, fg_color="transparent")
        sag.pack(side="right")

        self.baglanti_rozet = ctk.CTkFrame(
            sag, fg_color=RENK["rozet_bg"], corner_radius=16, height=30, border_width=0, cursor="hand2",
        )
        self.baglanti_rozet.pack(side="right")
        self.lbl_baglanti_nokta = ctk.CTkLabel(
            self.baglanti_rozet, text="●", font=_f(10), text_color=RENK["soluk"], width=14, cursor="hand2",
        )
        self.lbl_baglanti_nokta.pack(side="left", padx=(12, 4), pady=3)
        self.lbl_baglanti = ctk.CTkLabel(
            self.baglanti_rozet, textvariable=self.baglanti_yazi,
            text_color=RENK["soluk"], font=_f(11, "bold"), cursor="hand2",
        )
        self.lbl_baglanti.pack(side="left", padx=(0, 14), pady=3)
        son_rozet_tik = [0.0]

        def _baglanti_rozet_tikla(_e=None):
            simdi = time.monotonic()
            if self.mesgul or (simdi - son_rozet_tik[0]) < 0.35:
                return "break"
            son_rozet_tik[0] = simdi
            self._baglan()
            return "break"

        for _w_rozet in (self.baglanti_rozet, self.lbl_baglanti_nokta, self.lbl_baglanti):
            _w_rozet.bind("<Button-1>", _baglanti_rozet_tikla)
            _w_rozet.configure(cursor="hand2")
        _Tooltip(self.baglanti_rozet, "TOKBYS'i açmak veya açık Fiş İşlemleri ekranına bağlanmak için tıklayın.")
        self.baglanti_yazi.trace_add("write", self._baglanti_rengi)

        self.btn_guncelle = _dugme(
            sag,
            "Yeni Sürüm Mevcut",
            self._bekleyen_guncelleme_ac,
            "ana",
            height=30,
            corner_radius=15,
            fg_color=("#1D4ED8", "#2D5A3E"),
            hover_color=("#1E40AF", "#234831"),
            border_color=("#1E40AF", "#3A8261"),
            text_color=RENK["buton_yazi"],
        )

        self.lbl_coklu_mod = ctk.CTkLabel(
            sag, text="", font=_f(10, "bold"), corner_radius=10,
            fg_color=RENK["rozet_bg"], padx=10, pady=2, anchor="e",
        )
        self.lbl_coklu_mod.pack(side="right", padx=(0, 8))
        _Tooltip(
            self.lbl_coklu_mod,
            "Aynı üyeye aynı fişte birden fazla dekont/tutar eklenmesine ve farklı tarihlerin tek fişte birleştirilmesine izin verir.",
        )
        self._coklu_dekont_goster()

        self.btn_tur = _dugme(
            sag, "Uygulamalı Tur", lambda: self._tur_baslat(ilk_acilis=False), "ikincil",
            image=self._ikonlar.get("tur"), compound="left",
            height=28, corner_radius=14, font_size=10, width=136,
        )
        self.btn_tur.pack(side="right", padx=(0, 8))

        self.lbl_son_islem = ctk.CTkLabel(
            bilgi_satir, textvariable=self.son_islem_yazi, font=_f(11),
            text_color=RENK["soluk"], anchor="w",
        )
        self.lbl_son_islem.pack(side="left", fill="x", expand=True, padx=(0, 10))

        # 2) Ferah Metrik (KPI) Şeridi (yalnızca çalışma ekranında görünür)
        self.ozet_serit = self._kart(ana)
        self.ozet_serit.grid(row=1, column=0, sticky="ew", pady=(10, 10))
        ozet_ic = ctk.CTkFrame(self.ozet_serit, fg_color="transparent")
        ozet_ic.pack(fill="x", padx=18, pady=2)

        self.lbl_kayit, _ = self._ozet_hucre(ozet_ic, "Kayıt", "—")
        self._ozet_ayrac(ozet_ic)
        self.lbl_toplam, _ = self._ozet_hucre(ozet_ic, "Satır Toplamı", "—")
        self._ozet_ayrac(ozet_ic)
        self.lbl_sube, self.cap_sube = self._ozet_hucre(ozet_ic, "Şube / Kağıt Toplamı", "—")
        self._ozet_ayrac(ozet_ic)
        self.lbl_ortak, _ = self._ozet_hucre(ozet_ic, "Eşleşen", "—")

        self.lbl_saglama = ctk.CTkLabel(
            ozet_ic, text="", font=_f(11, "bold"), text_color=RENK["ok_yazi"],
            corner_radius=10, padx=10, pady=4, anchor="e",
        )
        self.lbl_saglama.pack(side="right", padx=(8, 0))

        # 3) Ana Tablo Kartı (yalnızca çalışma ekranında görünür)
        kart = self._kart(ana)
        self.tablo_kart = kart
        kart.grid(row=2, column=0, sticky="nsew")
        kart.grid_columnconfigure(0, weight=1)
        kart.grid_rowconfigure(3, weight=1)

        ust = ctk.CTkFrame(kart, fg_color="transparent")
        ust.grid(row=0, column=0, sticky="ew", padx=18, pady=(12, 8))
        self.btn_ana_sayfa = _dugme(
            ust, "← Ana Sayfa", self._ana_sayfaya_don, "hayalet",
            width=106, height=30, font_size=11,
        )
        self.btn_ana_sayfa.pack(side="left", padx=(0, 8))
        ctk.CTkLabel(ust, text="Kayıtlar", font=_f(14, "bold"), text_color=RENK["yazi"]).pack(side="left")

        self.ent_ara = _girdi_kutusu(
            ust, textvariable=self.ara_var, width=155, height=30, font=_f(11),
            placeholder_text="İsim / kod bul (Enter)",
        )
        self.ent_ara.pack(side="left", padx=(14, 6))
        self.ent_ara.bind("<Return>", lambda _e: self._kayit_bul())
        self.ent_ara.bind("<KP_Enter>", lambda _e: self._kayit_bul())
        self.btn_bul = _dugme(ust, "Bul", self._kayit_bul, "ikincil", width=58, height=30, font_size=11)
        self.btn_bul.pack(side="left")

        self.btn_mod_gecis = _dugme(
            ust, "Mod: KOM ⇄ TH", self._elle_mod_degistir, "ikincil",
            width=128, height=30, font_size=11,
        )
        _Tooltip(self.btn_mod_gecis, "Elle girilen listede Tahsilat (TH) ve Komisyon (KOM) modu arasında hızlıca geçiş yapar.")

        self.btn_liste_temizle = _dugme(ust, "Listeyi Temizle", self._ekrani_temizle, "tehlike",
                                        width=134, height=30, font_size=11)
        self.btn_liste_temizle.pack(side="right")
        self.btn_sec_sil = _dugme(ust, "Seçilileri Sil", self._secilileri_sil, "ikincil",
                                  width=148, height=30, font_size=11)
        self.btn_sec_sil.pack(side="right", padx=6)
        self.btn_sec_tumu = _dugme(ust, "Tümünü Seç", self._tumunu_sec, "ikincil",
                                   width=112, height=30, font_size=11)
        self.btn_sec_tumu.pack(side="right")

        self.sorunlu_serit = ctk.CTkFrame(
            kart, fg_color=RENK["uyari_rozet"], corner_radius=8,
            border_width=1, border_color=("#FDE68A", "#78350F"),
        )
        self.sorunlu_serit.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 8))
        self.lbl_sorunlu_bilgi = ctk.CTkLabel(
            self.sorunlu_serit, text="", font=_f(11, "bold"),
            text_color=RENK["uyari_yazi"], anchor="w",
        )
        self.lbl_sorunlu_bilgi.pack(side="left", fill="x", expand=True, padx=(12, 8), pady=6)
        self.btn_sorunlu_ustte = _dugme(
            self.sorunlu_serit, "Eşleşmeyenleri Üste Al", self._sorunlu_siralama_degistir,
            "ikincil", width=182, height=28, font_size=11,
        )
        self.btn_sorunlu_ustte.pack(side="right", padx=(0, 8), pady=5)
        self.sorunlu_serit.grid_remove()

        # Birleşik / Takip Ayrı Fiş Çubuğu (yalnızca BIRLESIK modda görünür)
        self.birlesik_serit = ctk.CTkFrame(
            kart, fg_color=RENK["rozet_bg"], corner_radius=8,
            border_width=1, border_color=RENK["kenar"],
        )
        self.birlesik_serit.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 8))
        ctk.CTkLabel(
            self.birlesik_serit, text="Takip Fişi:", font=_f(11, "bold"),
            text_color=RENK["alt_yazi"],
        ).pack(side="left", padx=(12, 8), pady=6)
        self.chk_b_takip = ctk.CTkCheckBox(
            self.birlesik_serit, text="Normal Takip (0)", variable=self.takip_normal_sec,
            font=_f(11, "bold"), text_color=RENK["yazi"],
            fg_color=RENK["baslat"], hover_color=RENK["baslat_koyu"], width=140,
        )
        self.chk_b_takip.pack(side="left", padx=(0, 8), pady=6)
        self.chk_b_tkth = ctk.CTkCheckBox(
            self.birlesik_serit, text="Takip Tahsilatı (0)", variable=self.takip_tahsilat_sec,
            font=_f(11, "bold"), text_color=RENK["yazi"],
            fg_color=RENK["baslat"], hover_color=RENK["baslat_koyu"], width=155,
        )
        self.chk_b_tkth.pack(side="left", padx=(0, 10), pady=6)
        self.btn_takip_baslat = _dugme(
            self.birlesik_serit, "Takip Başlat", self._takip_baslat, "baslat",
            image=self._ikonlar.get("baslat"), compound="left", width=150, height=30, font_size=11,
        )
        self.btn_takip_baslat.pack(side="left", padx=(0, 10), pady=5)
        ctk.CTkFrame(self.birlesik_serit, fg_color=RENK["kenar"], width=1, height=22).pack(
            side="left", padx=(2, 10), pady=5
        )
        self.btn_birlesik_kom = _dugme(
            self.birlesik_serit, "KOM Başlat (0)", self._kom_baslat, "ana",
            image=self._ikonlar.get("baslat"), compound="left", width=165, height=30, font_size=11,
        )
        self.btn_birlesik_kom.pack(side="right", padx=(6, 10), pady=5)
        ctk.CTkLabel(
            self.birlesik_serit, text="Ayrı Fişler:", font=_f(11),
            text_color=RENK["soluk"],
        ).pack(side="right", padx=(0, 2), pady=6)
        self.birlesik_serit.grid_remove()

        tf = ctk.CTkFrame(kart, fg_color="transparent")
        tf.grid(row=3, column=0, sticky="nsew", padx=16)
        kolonlar = (("sec", "☐", 36, "center"),
                    ("sira", "Sıra", 46, "center"), ("must", "Müşteri No", 108, "center"),
                    ("ad", "Ad Soyad", 150, "w"), ("kp", "KP No", 80, "center"),
                    ("tutar", "Tutar", 96, "e"), ("ortak", "Bulunan Ortak Kodu", 145, "w"),
                    ("durum", "Durum", 120, "w"))
        self.tablo = ttk.Treeview(
            tf, columns=[c[0] for c in kolonlar], show="headings", selectmode="extended", height=6
        )
        for anahtar, b, gen, hiza in kolonlar:
            self.tablo.heading(anahtar, text=b)
            min_w = 100 if anahtar == "must" else (40 if anahtar in ("sec", "sira") else 60)
            self.tablo.column(anahtar, width=gen, minwidth=min_w, anchor=hiza, stretch=anahtar in ("ad", "ortak", "durum"))
        self._tablo_etiketlerini_guncelle()
        kaydir = ctk.CTkScrollbar(
            tf, orientation="vertical", command=self.tablo.yview,
            fg_color="transparent", button_color=("#CBD5E1", "#334155"),
            button_hover_color=("#94A3B8", "#475569"), corner_radius=6, width=10,
        )
        self.tablo.configure(yscrollcommand=kaydir.set)
        kaydir.pack(side="right", fill="y", padx=(6, 0))
        self.tablo.pack(side="left", fill="both", expand=True)
        self.tablo.bind("<Button-1>", self._tablo_tikla)
        self.tablo.bind("<Double-1>", self._satir_cift_tik)
        self.tablo.bind("<<TreeviewSelect>>", lambda _e: self._secim_gostergesi_guncelle())
        self.tablo.bind("<Control-a>", lambda _e: (self._tumunu_sec(), "break")[1])
        self.tablo.bind("<Delete>", lambda _e: self._secilileri_sil())

        # 2B) Gerçek 4 Kartlı Açılış Ekranı (liste boşken veya "← Ana Sayfa" basılınca tüm sağ alanı kaplar)
        self.ana_sayfa_cerceve = ctk.CTkFrame(ana, fg_color="transparent")
        as_ust = ctk.CTkFrame(self.ana_sayfa_cerceve, fg_color="transparent")
        as_ust.pack(fill="x", padx=2, pady=(4, 12))
        as_sol = ctk.CTkFrame(as_ust, fg_color="transparent")
        as_sol.pack(side="left")
        ctk.CTkLabel(
            as_sol, text="Ne yapmak istersiniz?", font=_f(16, "bold"),
            text_color=RENK["yazi"], anchor="w",
        ).pack(anchor="w")
        ctk.CTkLabel(
            as_sol, text="Başlamak için aşağıdan bir işlem kartına tıklayın.",
            font=_f(11), text_color=RENK["soluk"], anchor="w",
        ).pack(anchor="w", pady=(1, 0))
        self.btn_listeye_don = _dugme(
            as_ust, "Listeye Dön →", self._listeye_don, "ikincil",
            width=132, height=32, font_size=11,
        )

        grid_4 = ctk.CTkFrame(self.ana_sayfa_cerceve, fg_color="transparent")
        grid_4.pack(fill="both", expand=True)
        grid_4.grid_columnconfigure(0, weight=1, uniform="kart4")
        grid_4.grid_columnconfigure(1, weight=1, uniform="kart4")
        grid_4.grid_rowconfigure(0, weight=1, uniform="kart4r")
        grid_4.grid_rowconfigure(1, weight=1, uniform="kart4r")

        self.kart_havuz_baslik_var = tk.StringVar(value="Kayıtlı Günler")

        def _islem_karti(
            satir: int,
            sutun: int,
            ikon_sembol: str,
            ikon_bg,
            ikon_fg,
            vurgu_kenar,
            etiket: str,
            baslik: str | tk.StringVar,
            aciklama: str,
            komut,
        ) -> ctk.CTkFrame:
            k_frame = ctk.CTkFrame(
                grid_4, fg_color=RENK["kart"], corner_radius=14,
                border_width=1, border_color=RENK["kenar"], cursor="hand2",
            )
            pad_sag = (0, 8) if sutun == 0 else (8, 0)
            pad_alt = (0, 8) if satir == 0 else (8, 0)
            k_frame.grid(row=satir, column=sutun, sticky="nsew", padx=pad_sag, pady=pad_alt)

            ic = ctk.CTkFrame(k_frame, fg_color="transparent", cursor="hand2")
            ic.pack(fill="both", expand=True, padx=22, pady=20)

            ust_k = ctk.CTkFrame(ic, fg_color="transparent", cursor="hand2")
            ust_k.pack(fill="x", anchor="w")
            rozet = ctk.CTkFrame(
                ust_k, fg_color=ikon_bg, corner_radius=12, width=48, height=48, cursor="hand2",
            )
            rozet.pack_propagate(False)
            rozet.pack(side="left")
            lbl_ik = ctk.CTkLabel(
                rozet, text=ikon_sembol, font=("Segoe UI Emoji", 20),
                text_color=ikon_fg, cursor="hand2",
            )
            lbl_ik.pack(expand=True)
            lbl_et = ctk.CTkLabel(
                ust_k, text=etiket, font=_f(9, "bold"),
                fg_color=ikon_bg, text_color=ikon_fg,
                corner_radius=8, padx=9, pady=3, cursor="hand2",
            )
            lbl_et.pack(side="left", padx=(10, 0))
            lbl_ok = ctk.CTkLabel(
                ust_k, text="→", font=_f(18, "bold"), text_color=RENK["soluk"], cursor="hand2",
            )
            lbl_ok.pack(side="right", pady=6)

            lbl_b = ctk.CTkLabel(
                ic,
                text=baslik if isinstance(baslik, str) else "",
                textvariable=baslik if isinstance(baslik, tk.StringVar) else None,
                font=_f(14, "bold"), text_color=RENK["yazi"], anchor="w", cursor="hand2",
            )
            lbl_b.pack(fill="x", anchor="w", pady=(16, 4))

            lbl_a = ctk.CTkLabel(
                ic, text=aciklama, font=_f(11), text_color=RENK["soluk"],
                anchor="w", justify="left", wraplength=340, cursor="hand2",
            )
            lbl_a.pack(fill="x", anchor="w")

            hedefler = [k_frame, ic, ust_k, rozet, lbl_ik, lbl_et, lbl_ok, lbl_b, lbl_a]
            hover_arka = ("#F8FAFC", "#202633")

            def _hover_ac(_e=None) -> None:
                if not k_frame.winfo_exists():
                    return
                k_frame.configure(border_color=vurgu_kenar, border_width=2, fg_color=hover_arka)
                lbl_ok.configure(text_color=ikon_fg)

            def _hover_kapat(_e=None) -> None:
                if not k_frame.winfo_exists():
                    return
                try:
                    px, py = k_frame.winfo_pointerxy()
                    kx, ky = k_frame.winfo_rootx(), k_frame.winfo_rooty()
                    if kx <= px <= kx + k_frame.winfo_width() and ky <= py <= ky + k_frame.winfo_height():
                        return
                except Exception:
                    pass
                k_frame.configure(border_color=RENK["kenar"], border_width=1, fg_color=RENK["kart"])
                lbl_ok.configure(text_color=RENK["soluk"])

            son_tik = [0.0]

            def _tikla(_e=None):
                simdi = time.monotonic()
                if self.mesgul or (simdi - son_tik[0]) < 0.35:
                    return "break"
                son_tik[0] = simdi
                komut()
                return "break"

            for w in hedefler:
                w.bind("<Enter>", _hover_ac, add="+")
                w.bind("<Leave>", _hover_kapat, add="+")
                w.bind("<Button-1>", _tikla)
            return k_frame

        self.kart_txt = _islem_karti(
            0, 0, "📄",
            ("#DBEAFE", "#1E3A8A"), ("#1D4ED8", "#93C5FD"), ("#2563EB", "#60A5FA"),
            "TAHSİLAT (TH)",
            "Halkbank Tahsilat (.txt Yükle)",
            "Günlük Halkbank .txt raporundan otomatik Tahsilat (TH) fişi hazırlar.",
            self._halkbank_yukle,
        )
        self.kart_manuel = _islem_karti(
            0, 1, "📋",
            ("#D1FAE5", "#14532D"), ("#0F766E", "#34D399"), ("#0D9488", "#34D399"),
            "KOM • TAKİP",
            "Komisyon & Takip (Liste Yapıştır)",
            "Ekstre çıktısını yapıştırarak veya elle girerek Komisyon, Takip ve Takip Tahsilatı fişi hazırlar.",
            self._manuel_liste,
        )
        self.kart_maas = _islem_karti(
            1, 0, "📑",
            ("#E0E7FF", "#312E81"), ("#4338CA", "#A5B4FC"), ("#4F46E5", "#818CF8"),
            "MAAŞ FİŞİ",
            "Maaş Bordrosu (PDF)",
            "13 kişilik dijital Maaş Bordrosu PDF dosyasından dengeli Mahsup Fişi oluşturur.",
            self._maas_bordrosu_penceresi,
        )
        self.kart_havuz = _islem_karti(
            1, 1, "📅",
            ("#FEF3C7", "#78350F"), ("#B45309", "#FBBF24"), ("#D97706", "#FBBF24"),
            "TAHSİLAT ARŞİVİ",
            self.kart_havuz_baslik_var,
            "Önceden toplu yüklediğiniz Halkbank Tahsilat günlerinden seçip devam edin.",
            self._gun_havuzu_penceresi,
        )
        self._havuz_butonu_guncelle()

        # İlerleme çubuğu
        alt = ctk.CTkFrame(kart, fg_color="transparent")
        alt.grid(row=4, column=0, sticky="ew", padx=18, pady=(10, 12))
        ctk.CTkLabel(alt, text="İlerleme", font=_f(11, "bold"), text_color=RENK["soluk"]).pack(side="left")
        self.ilerleme_bar = ctk.CTkProgressBar(
            alt, height=6, corner_radius=3, progress_color=RENK["baslat"], fg_color=RENK["rozet_bg"]
        )
        self.ilerleme_bar.set(0)
        self.ilerleme_bar.pack(side="left", fill="x", expand=True, padx=14)
        self.lbl_ilerleme = ctk.CTkLabel(alt, textvariable=self.ilerleme_yazi, font=_f(12, "bold"),
                                         text_color=RENK["yazi"], width=84, anchor="e")
        self.lbl_ilerleme.pack(side="right")

        # 4) Katlanır Olay Günlüğü (Varsayılan: tek satır temiz durum şeridi)
        self.log_kart = self._kart(ana, corner_radius=10)
        self.log_kart.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        log_ust = ctk.CTkFrame(self.log_kart, fg_color="transparent")
        log_ust.pack(fill="x", padx=14, pady=6)
        ctk.CTkLabel(log_ust, text="●", font=_f(9), text_color=RENK["baslat"], width=12).pack(side="left")
        ctk.CTkLabel(
            log_ust, textvariable=self.son_log_yazi, font=_f(11),
            text_color=RENK["alt_yazi"], anchor="w",
        ).pack(side="left", fill="x", expand=True, padx=(6, 10))
        self.btn_log_ac = _dugme(
            log_ust, "Olay Günlüğü ▾", self._log_cekmece_ac_kapa, "hayalet",
            width=128, height=26, font_size=11,
        )
        self.btn_log_ac.pack(side="right")

        self.log_kutu = ctk.CTkTextbox(
            self.log_kart, height=96, font=("Consolas", 11), fg_color=RENK["giris"],
            text_color=RENK["alt_yazi"], corner_radius=8, border_width=1, border_color=RENK["kenar"]
        )
        self.log_kutu.configure(state="disabled")
        self._bos_durum_guncelle()

    def _ana_sayfaya_don(self) -> None:
        self._ana_sayfa_gorunumu = True
        self._bos_durum_guncelle()

    def _listeye_don(self) -> None:
        if not self.kayitlar:
            return
        self._ana_sayfa_gorunumu = False
        self._bos_durum_guncelle()

    def _bos_durum_guncelle(self) -> None:
        if not hasattr(self, "ana_sayfa_cerceve") or not self.ana_sayfa_cerceve.winfo_exists():
            return
        if not self.kayitlar or self._ana_sayfa_gorunumu:
            if not self.kayitlar:
                self._ana_sayfa_gorunumu = False
            if hasattr(self, "ozet_serit"):
                self.ozet_serit.grid_remove()
            if hasattr(self, "tablo_kart"):
                self.tablo_kart.grid_remove()
            self.ana_sayfa_cerceve.grid(row=1, column=0, rowspan=2, sticky="nsew", pady=(10, 0))
            if hasattr(self, "btn_listeye_don"):
                if self.kayitlar:
                    self.btn_listeye_don.pack(side="right", pady=4)
                else:
                    self.btn_listeye_don.pack_forget()
        else:
            self.ana_sayfa_cerceve.grid_remove()
            if hasattr(self, "ozet_serit"):
                self.ozet_serit.grid(row=1, column=0, sticky="ew", pady=(10, 10))
            if hasattr(self, "tablo_kart"):
                self.tablo_kart.grid(row=2, column=0, sticky="nsew")

    def _log_cekmece_ac_kapa(self) -> None:
        self._log_acik = not self._log_acik
        if self._log_acik:
            self.log_kutu.pack(fill="x", padx=14, pady=(0, 10))
            self.btn_log_ac.configure(text="Gizle ▴")
        else:
            self.log_kutu.pack_forget()
            self.btn_log_ac.configure(text="Olay Günlüğü ▾")

    def _bildirim_goster(self, metin: str, tur: str = "bilgi", sure_ms: int = 2600) -> None:
        """Sağ altta zarif, otomatik kaybolan bildirim şeridi (toast) gösterir."""
        if self._kapaniyor or not self.winfo_exists():
            return
        self._anim_iptal("toast")
        if self._toast_cerceve is not None:
            try:
                if self._toast_cerceve.winfo_exists():
                    self._toast_cerceve.destroy()
            except Exception:
                pass
            self._toast_cerceve = None

        nokta_renk = {
            "ok": ("#10B981", "#34D399"),
            "uyari": ("#F59E0B", "#FBBF24"),
            "hata": ("#EF4444", "#F87171"),
            "bilgi": ("#60A5FA", "#3B82F6"),
        }.get(tur, ("#60A5FA", "#3B82F6"))

        toast = ctk.CTkFrame(
            self, fg_color=RENK["toast_bg"], corner_radius=10,
            border_width=1, border_color=("#334155", "#CBD5E1"),
        )
        ctk.CTkLabel(toast, text="●", font=_f(10), text_color=nokta_renk, width=14).pack(
            side="left", padx=(14, 6), pady=9
        )
        ctk.CTkLabel(toast, text=metin, font=_f(11, "bold"), text_color=RENK["toast_yazi"]).pack(
            side="left", padx=(0, 16), pady=9
        )
        toast.place(relx=1.0, rely=1.0, x=-24, y=-44, anchor="se")
        toast.lift()
        self._toast_cerceve = toast
        _bildirim_sesi_cal()

        def _gizle() -> None:
            self._anim_ids["toast"] = None
            if self._toast_cerceve is not None:
                try:
                    if self._toast_cerceve.winfo_exists():
                        self._toast_cerceve.destroy()
                except Exception:
                    pass
                self._toast_cerceve = None

        self._anim_ids["toast"] = self.after(sure_ms, _gizle)

    def _anim_iptal(self, anahtar: str | None = None) -> None:
        """Belirtilen (veya tüm) after() animasyon zamanlayıcılarını güvenli şekilde iptal eder."""
        anahtarlar = [anahtar] if anahtar is not None else list(self._anim_ids.keys())
        for k in anahtarlar:
            aid = self._anim_ids.get(k)
            if aid is not None:
                try:
                    self.after_cancel(aid)
                except Exception:
                    pass
                self._anim_ids[k] = None

    def _baglanti_rengi(self, *_a) -> None:
        self._nabiz_uygula()

    def _nabiz_uygula(self) -> None:
        """Sağ üstteki bağlantı rozetini sakin, net renklerle günceller."""
        if self._kapaniyor or not self.winfo_exists():
            return
        metin = self.baglanti_yazi.get().strip().lower()
        bagli_degil = metin.startswith("bağlı değil")
        bekleniyor = "bekleniyor" in metin or "ana menü" in metin
        if self.mesgul:
            arka = RENK["islem_rozet"]
            yazi = ("#1E40AF", "#93C5FD")
            nokta = ("#2563EB", "#60A5FA")
        elif bagli_degil:
            arka = RENK["rozet_bg"]
            yazi = RENK["soluk"]
            nokta = ("#94A3B8", "#64748B")
        elif bekleniyor:
            arka = RENK["uyari_rozet"]
            yazi = RENK["uyari_yazi"]
            nokta = ("#D97706", "#FBBF24")
        else:
            arka = RENK["ok_rozet"]
            yazi = RENK["ok_yazi"]
            nokta = ("#0F766E", "#34D399")
        if hasattr(self, "baglanti_rozet"):
            self.baglanti_rozet.configure(fg_color=arka)
        if hasattr(self, "lbl_baglanti_nokta"):
            self.lbl_baglanti_nokta.configure(text_color=nokta)
        self.lbl_baglanti.configure(text_color=yazi)
        if hasattr(self, "btn_baglan") and self.btn_baglan.winfo_exists():
            if not bagli_degil and not bekleniyor:
                self.btn_baglan.configure(
                    text="✓ TOKBYS Bağlı",
                    fg_color=RENK["ok_rozet"],
                    hover_color=("#A7F3D0", "#166534"),
                    text_color=RENK["ok_yazi"],
                    border_width=1,
                    border_color=("#10B981", "#34D399"),
                )
            elif bekleniyor:
                self.btn_baglan.configure(
                    text="Tarayıcıya Bağlan",
                    fg_color=RENK["uyari_rozet"],
                    hover_color=("#FED7AA", "#9A3412"),
                    text_color=RENK["uyari_yazi"],
                    border_width=1,
                    border_color=("#F59E0B", "#D97706"),
                )
            else:
                self.btn_baglan.configure(
                    text="Tarayıcıya Bağlan",
                    fg_color=RENK["ikincil"],
                    hover_color=RENK["ikincil_koyu"],
                    text_color=RENK["yazi"],
                    border_width=1,
                    border_color=("#DCE2EC", "#323948"),
                )

    def _nabiz_baslat(self) -> None:
        self._anim_iptal("nabiz")
        self._nabiz_uygula()

    # ------------------------------------------------------------- yardımcı
    def _log(self, mesaj: str) -> None:
        zamanli = f"[{datetime.now():%H:%M:%S}] {mesaj}"
        self.log_kutu.configure(state="normal")
        self.log_kutu.insert("end", zamanli + "\n")
        self.log_kutu.see("end")
        self.log_kutu.configure(state="disabled")
        ozet = mesaj.replace("\n", " ").strip()
        if len(ozet) > 105:
            ozet = ozet[:102] + "..."
        self.son_log_yazi.set(ozet)

    def _hata_bildir(self, baslik: str, hata: str | BaseException, baglam: str = "", parent=None) -> None:
        """Kullanıcıya sade Türkçe hata mesajı gösterir; teknik detayı yalnızca Olay Günlüğü'ne yazar."""
        mesaj, teknik = kullanici_dostu_hata(hata, baglam=baglam)
        if mesaj == FIS_ACIK_DEGIL_MESAJI or "fiş işlemleri ekranı açık değil" in mesaj.lower():
            self._log(f"BİLGİ: {mesaj}")
            OzelMesajKutusu.uyari(parent or self, "Fiş İşlemleri Açık Değil", mesaj)
            return
        self._log(f"HATA ({baslik}): {mesaj} [Teknik Detay: {teknik}]")
        OzelMesajKutusu.hata(parent or self, baslik, mesaj)

    def _havuz_butonu_guncelle(self) -> None:
        if not hasattr(self, "btn_havuz") or not self.btn_havuz.winfo_exists():
            return
        toplam_gun = len(getattr(self, "gun_havuzu", {}))
        bekleyen = sum(1 for v in getattr(self, "gun_havuzu", {}).values() if not v.get("islendi", False))
        if toplam_gun == 0:
            metin_h = "Kayıtlı Günler"
        elif bekleyen > 0:
            metin_h = f"Kayıtlı Günler ({bekleyen})"
        else:
            metin_h = f"Kayıtlı Günler ({toplam_gun} ✓)"
        self.btn_havuz.configure(text=metin_h)
        if hasattr(self, "kart_havuz_baslik_var"):
            self.kart_havuz_baslik_var.set(metin_h)

    def _birlesik_serit_guncelle(self) -> None:
        if not hasattr(self, "birlesik_serit") or not self.birlesik_serit.winfo_exists():
            return
        if self.mod != "BIRLESIK" or not self.kayitlar:
            self.birlesik_serit.grid_remove()
            return
        isl = [k for k in self.kayitlar if not k.atlandi]
        n_takip = sum(1 for k in isl if k.txn == "TAKIP")
        n_tkth = sum(1 for k in isl if k.txn == "TKTH")
        n_kom = sum(1 for k in isl if k.txn == "KOM")
        self.chk_b_takip.configure(
            text=f"Normal Takip ({n_takip})",
            state="normal" if (n_takip and not self.mesgul) else "disabled",
        )
        self.chk_b_tkth.configure(
            text=f"Takip Tahsilatı ({n_tkth})",
            state="normal" if (n_tkth and not self.mesgul) else "disabled",
        )
        self.btn_takip_baslat.configure(
            state="normal" if ((n_takip or n_tkth) and not self.mesgul) else "disabled"
        )
        self.btn_birlesik_kom.configure(
            text=f"KOM Başlat ({n_kom})",
            state="normal" if (n_kom and not self.mesgul) else "disabled",
        )
        self.birlesik_serit.grid()

    def _elle_mod_degistir(self) -> None:
        """Elle girilen listede Tahsilat (TH) ↔ Komisyon (KOM) modunu hızlıca değiştirir."""
        if self.mesgul or not self.kayitlar or self.mod not in ("TH", "KOM"):
            return
        if self.mod == "TH" and not (self.dosya_yazi.get() or "").startswith("TH | elle"):
            return
        yeni_mod = "TH" if self.mod == "KOM" else "KOM"
        self.mod = yeni_mod
        for k in self.kayitlar:
            if k.txn not in ("TAKIP", "TKTH"):
                k.txn = "KPGK" if yeni_mod == "TH" else "KOM"
        if yeni_mod == "TH":
            top_th = sum((k.tutar for k in self.kayitlar if not k.atlandi), Decimal("0.00"))
            self.rapor_sonucu = rapor.RaporSonucu(
                kayitlar=list(self.kayitlar), sagl_tamam=True,
                sube_toplami_tahsilat=top_th, hesaplanan_tahsilat=top_th,
            )
            self.dosya_yazi.set(f"TH | elle tahsilat listesi ({len(self.kayitlar)} kayıt)")
        else:
            self.rapor_sonucu = None
            self.dosya_yazi.set(f"KOM | komisyon listesi ({len(self.kayitlar)} kayıt)")
        self._tabloyu_doldur(kaydet=True)

    def _aktif_islem_baslat(self) -> None:
        """Tek dinamik Başlat butonu: yüklü listenin türüne göre ilgili fiş akışını çalıştırır."""
        if self.mesgul:
            return
        if not self.kayitlar:
            if getattr(self, "_maas_hazir_mi", False):
                self._maas_bordrosu_penceresi()
            return
        if self.mod == "TH":
            self._th_baslat()
        elif self.mod == "KOM":
            self._kom_baslat()
        elif self.mod == "BIRLESIK":
            takip_var = any(not k.atlandi and k.txn in ("TAKIP", "TKTH") for k in self.kayitlar)
            if takip_var:
                self._takip_baslat()
            else:
                self._kom_baslat()

    def _butonlari_guncelle(self) -> None:
        durum = "disabled" if self.mesgul else "normal"
        if hasattr(self, "btn_tarayici_ac"):
            self.btn_tarayici_ac.configure(state=durum)
        if hasattr(self, "btn_baglan"):
            self.btn_baglan.configure(state=durum)
        if hasattr(self, "btn_havuz"):
            self.btn_havuz.configure(state=durum)
        if hasattr(self, "btn_maas"):
            self.btn_maas.configure(state=durum)
        self.btn_eslestir.configure(state=durum if self.kayitlar else "disabled")

        if hasattr(self, "btn_baslat") and self.btn_baslat.winfo_exists():
            if not self.kayitlar and getattr(self, "_maas_hazir_mi", False):
                self.btn_baslat.configure(
                    state=durum, text="▶ Maaş Fişini Başlat",
                    fg_color=RENK["baslat"], hover_color=RENK["baslat_koyu"],
                    text_color=RENK["buton_yazi"], border_width=0,
                )
            elif not self.kayitlar:
                self.btn_baslat.configure(
                    state="disabled", text="Önce Veri Yükleyin",
                    fg_color=("#E2E8F0", "#262C38"), hover_color=("#E2E8F0", "#262C38"),
                    text_color=("#94A3B8", "#64748B"), border_width=1,
                    border_color=("#CBD5E1", "#334155"),
                )
            else:
                if self.mod == "TH":
                    yazi_b = "▶ Tahsilat (TH) Başlat"
                elif self.mod == "KOM":
                    yazi_b = "▶ Komisyon (KOM) Başlat"
                elif self.mod == "BIRLESIK":
                    takip_var = any(not k.atlandi and k.txn in ("TAKIP", "TKTH") for k in self.kayitlar)
                    yazi_b = "▶ Takip / Tahsilat Başlat" if takip_var else "▶ Komisyon (KOM) Başlat"
                else:
                    yazi_b = "▶ Fişi Başlat"
                self.btn_baslat.configure(
                    state=durum, text=yazi_b,
                    fg_color=RENK["baslat"], hover_color=RENK["baslat_koyu"],
                    text_color=RENK["buton_yazi"], border_width=0,
                )

        if hasattr(self, "btn_durdur") and self.btn_durdur.winfo_exists():
            if self.mesgul:
                self.btn_durdur.configure(
                    state="normal",
                    fg_color=RENK["tehlike"], hover_color=RENK["tehlike_koyu"],
                    text_color=RENK["buton_yazi"], border_width=0,
                )
            else:
                self.btn_durdur.configure(
                    state="disabled",
                    fg_color=("#F1F5F9", "#1E232E"), hover_color=("#F1F5F9", "#1E232E"),
                    text_color=("#94A3B8", "#64748B"), border_width=1,
                    border_color=("#E2E8F0", "#2D3342"),
                )

        if hasattr(self, "btn_mod_gecis") and self.btn_mod_gecis.winfo_exists():
            elle_mi = bool(self.kayitlar) and (
                self.mod == "KOM" or (self.mod == "TH" and (self.dosya_yazi.get() or "").startswith("TH | elle"))
            )
            if elle_mi:
                self.btn_mod_gecis.configure(
                    text=f"Mod: {self.mod} ⇄ {'TH' if self.mod == 'KOM' else 'KOM'}",
                    state=durum,
                )
                self.btn_mod_gecis.pack(side="left", padx=(6, 0))
            else:
                self.btn_mod_gecis.pack_forget()

        liste = "normal" if self.kayitlar else "disabled"
        if hasattr(self, "ent_ara"):
            self.ent_ara.configure(state=liste)
        if hasattr(self, "btn_bul"):
            self.btn_bul.configure(state=liste)
        self.btn_sec_tumu.configure(state=liste)
        self.btn_sec_sil.configure(state=liste if not self.mesgul else "disabled")
        self.btn_liste_temizle.configure(state="normal" if (self.kayitlar and not self.mesgul) else "disabled")
        self.btn_guncelle.configure(state="disabled" if (self.mesgul or self._guncelleme_indiriliyor) else "normal")
        self._birlesik_serit_guncelle()
        self._nabiz_uygula()

    def _ilerleme_guncelle(self, tamamlanan: int | None = None, toplam: int | None = None) -> None:
        isl = [k for k in self.kayitlar if not k.atlandi]
        hedef_toplam = toplam if toplam is not None else len(isl)
        if tamamlanan is None:
            yazilan_sayisi = sum(
                1 for k in isl if self.th_durum.get(k.sira, ("", ""))[0].startswith("Yazıldı")
            )
            if yazilan_sayisi > 0:
                tamamlanan = yazilan_sayisi
            else:
                tamamlanan = sum(1 for k in isl if (s := self.ortaklar.get(k.sira)) and s.tamam)
        maks = max(hedef_toplam, 1)
        hedef_oran = min(tamamlanan, maks) / maks if hedef_toplam > 0 else 0.0
        self.ilerleme_yazi.set(f"{tamamlanan} / {hedef_toplam}")
        self._prog_hedef = max(0.0, min(1.0, float(hedef_oran)))
        self._anim_iptal("prog")

        def _kaydir() -> None:
            self._anim_ids["prog"] = None
            if self._kapaniyor or not self.winfo_exists():
                return
            fark = self._prog_hedef - self._prog_mevcut
            if abs(fark) <= 0.004:
                self._prog_mevcut = self._prog_hedef
                self.ilerleme_bar.set(self._prog_mevcut)
                return
            adim = fark * 0.28
            if abs(adim) < 0.008:
                adim = 0.008 if fark > 0 else -0.008
            self._prog_mevcut = max(0.0, min(1.0, self._prog_mevcut + adim))
            self.ilerleme_bar.set(self._prog_mevcut)
            self._anim_ids["prog"] = self.after(15, _kaydir)

        _kaydir()

    _ilerleme_ayarla = _ilerleme_guncelle

    def _oturumu_kaydet(self) -> None:
        """Mevcut ana ekran tablosunu ve durumunu son_oturum.json'a kaydeder (boşsa temizler)."""
        if not self.kayitlar or not self.mod:
            oturum_sil()
            taslak_sil()
            return
        oturum_kaydet(
            self.kayitlar,
            self.mod,
            self.dosya_yazi.get(),
            rapor_sonucu=self.rapor_sonucu,
            ortaklar=self.ortaklar,
            th_durum=self.th_durum,
            kagit_toplam=self._kagit_toplam_son,
        )
        if self.mod == "KOM":
            tarih = self.kayitlar[0].islem_tarihi if self.kayitlar else date.today().strftime("%d.%m.%Y")
            taslak_kaydet(self.kayitlar, tarih, self._kagit_toplam_son, self.ortaklar)

    def _oturum_baslangicta_yukle(self) -> None:
        """Program açıldığında son_oturum.json (veya son_komisyon_taslak.json) varsa otomatik geri yükler."""
        oturum = oturum_yukle()
        if oturum and oturum.get("kayitlar"):
            self.kayitlar = oturum["kayitlar"]
            self.mod = oturum["mod"]
            self.rapor_sonucu = oturum["rapor_sonucu"]
            self.ortaklar = oturum["ortaklar"]
            self.th_durum = oturum["th_durum"]
            self._kagit_toplam_son = oturum.get("kagit_toplam") or ""
            self.dosya_yazi.set(oturum.get("etiket") or f"{self.mod} | son oturum")
            self._ana_sayfa_gorunumu = False
            self._tabloyu_doldur(kaydet=False)
            isl = [k for k in self.kayitlar if not k.atlandi]
            toplam = sum((k.tutar for k in isl), Decimal("0.00"))
            self._log(f"Son oturum geri yüklendi ({self.mod}): "
                      f"{len(isl)} işlenecek kayıt, toplam {tl(toplam)} TL.")
            return

        yuklenen = taslak_yukle()
        if not yuklenen:
            return
        satirlar, tarih, kagit_top, dh_haritasi = yuklenen
        if not satirlar:
            return
        self._kagit_toplam_son = kagit_top
        for k in satirlar:
            if not k.ad_soyad:
                dh_onb = self.eslesme_kaydi.onbellek_al(k.ortak_kodu or k.uye_must_no)
                if dh_onb:
                    k.ad_soyad = dh_onb.ACIKLAMA
                    dh_haritasi.setdefault(k.sira, dh_onb)
        self._yeni_liste(satirlar, "KOM", f"KOM | komisyon listesi ({len(satirlar)} kayıt)")
        for sira, dh in dh_haritasi.items():
            self.ortaklar[sira] = OrtakSonucu(DURUM_BULUNDU, "kod", dh, [dh])
        for k in self.kayitlar:
            self._satiri_yenile(k)
        self._ozeti_guncelle()
        self._oturumu_kaydet()
        toplam = sum((k.tutar for k in satirlar if not k.atlandi), Decimal("0.00"))
        self._log(f"Son komisyon listesi geri yüklendi: {len(satirlar)} kişi, toplam {tl(toplam)} TL, tarih {tarih}")

    def _kayit(self, sira: int) -> Kayit | None:
        return next((k for k in self.kayitlar if k.sira == sira), None)

    def _satir_degerleri(self, k: Kayit) -> tuple[tuple, str]:
        degerler, etiket = self._satir_degerleri_temel(k)
        th = self.th_durum.get(k.sira)
        if th and not k.atlandi:
            durum_metin = th[0]
            if k.txn in ("TAKIP", "TKTH"):
                detay_parca = []
                if k.anapara > Decimal("0.00"):
                    detay_parca.append(f"AP {tl(k.anapara)}")
                if k.guclendirme > Decimal("0.00"):
                    detay_parca.append(f"GÜÇ {tl(k.guclendirme)}")
                if k.faiz > Decimal("0.00"):
                    detay_parca.append(f"F {tl(k.faiz)}")
                if detay_parca:
                    durum_metin = f"{durum_metin} · {' + '.join(detay_parca)}"
            degerler = degerler[:6] + (durum_metin,)
            etiket = th[1]
        return degerler, etiket

    def _satir_degerleri_temel(self, k: Kayit) -> tuple[tuple, str]:
        s = self.ortaklar.get(k.sira)
        birlesik = self.mod == "BIRLESIK" or k.txn in ("TAKIP", "TKTH")
        if birlesik:
            if k.txn == "TAKIP":
                kp_goster = f"TAKİP · {k.kp_no}" if k.kp_no else "TAKİP"
            elif k.txn == "TKTH":
                kp_goster = "TK.TH."
            else:
                kp_goster = k.txn or "KOM"
            detay_parca = []
            if k.txn in ("TAKIP", "TKTH"):
                if k.anapara > Decimal("0.00"):
                    detay_parca.append(f"AP {tl(k.anapara)}")
                if k.guclendirme > Decimal("0.00"):
                    adet_ek = (
                        f" ({len(k.guclendirme_kalemleri)})"
                        if len(k.guclendirme_kalemleri) > 1
                        else ""
                    )
                    detay_parca.append(f"GÜÇ {tl(k.guclendirme)}{adet_ek}")
                if k.faiz > Decimal("0.00"):
                    detay_parca.append(f"F {tl(k.faiz)}")
            detay_str = f" [{' + '.join(detay_parca)}]" if detay_parca else ""
        else:
            kp_goster = k.kp_no
            detay_str = ""
        if k.atlandi:
            return (k.sira, k.uye_must_no, k.ad_soyad, kp_goster, tl(k.tutar), "-", k.atlama_nedeni), "atlandi"
        if s is None:
            ortak = k.ortak_kodu or "-"
            durum = "Bekliyor" + detay_str + (f" ({k.uyari})" if k.uyari else "")
            return (k.sira, k.uye_must_no, k.ad_soyad, kp_goster, tl(k.tutar), ortak, durum), ("uyari" if k.uyari else "")
        if s.durum == "ARANIYOR":
            return (k.sira, k.uye_must_no, k.ad_soyad, kp_goster, tl(k.tutar), "...", "Aranıyor..."), "isleniyor"
        ortak = f"{s.secilen.KOD}  {s.secilen.ACIKLAMA}" if s.secilen else (
            f"{len(s.adaylar)} aday (çift tıkla)" if s.adaylar else "-")
        durum = s.durum + (f" / {s.kilit}" if s.kilit else "") + (f" - {s.mesaj}" if s.mesaj else "") + detay_str
        return (k.sira, k.uye_must_no, k.ad_soyad, kp_goster, tl(k.tutar), ortak, durum), DURUM_ETIKET.get(s.durum, "")

    def _satiri_yenile(self, k: Kayit) -> None:
        degerler, etiket = self._satir_degerleri(k)
        iid = str(k.sira)
        if etiket:
            etiketler = (etiket,)
        else:
            etiketler = ("zebra",) if (k.sira % 2 == 0) else ()
        if self._ara_vurgulu_iid == iid:
            etiketler = ("bulunan",)
        isaret = "☑" if iid in self.tablo.selection() else "☐"
        degerler = (isaret,) + tuple(degerler)
        if self.tablo.exists(iid):
            self.tablo.item(iid, values=degerler, tags=etiketler)
        else:
            self.tablo.insert("", "end", iid=iid, values=degerler, tags=etiketler)
        self._bos_durum_guncelle()

    def _tablo_tikla(self, event):
        """Satıra tek tıkla işaretleme (Ctrl/Shift gerekmez); başlıktaki kutu hepsini işaretler/kaldırır."""
        bolge = self.tablo.identify_region(event.x, event.y)
        if bolge == "heading":
            if self.tablo.identify_column(event.x) == "#1":
                self._tumunu_sec_veya_kaldir()
                return "break"
            return None
        if bolge not in ("cell", "tree"):
            return None
        if event.state & 0x0005:       # Shift / Ctrl: Windows'un normal çoklu seçimi çalışsın
            return None
        satir = self.tablo.identify_row(event.y)
        if not satir:
            return None
        if satir in self.tablo.selection():
            self.tablo.selection_remove(satir)
        else:
            self.tablo.selection_add(satir)
        self.tablo.focus(satir)
        return "break"

    def _tumunu_sec_veya_kaldir(self) -> None:
        tum = self.tablo.get_children()
        if tum and len(self.tablo.selection()) == len(tum):
            self.tablo.selection_remove(tum)
        else:
            self.tablo.selection_set(tum)

    def _kayit_bul(self) -> None:
        """Tabloda isim, müşteri no, ortak kodu veya tutara göre satır bulur; onay kutularını bozmadan odaklanır."""
        sorgu = (self.ara_var.get() or "").strip()
        eski_iid = self._ara_vurgulu_iid
        if eski_iid is not None:
            self._ara_vurgulu_iid = None
            try:
                eski_k = self._kayit(int(eski_iid))
                if eski_k is not None:
                    self._satiri_yenile(eski_k)
            except Exception:
                pass
        if not sorgu or not self.kayitlar:
            self._ara_son_metin = ""
            self._ara_son_index = -1
            return

        aranan_norm = rapor.normalize_ad(sorgu)
        aranan_ham = sorgu.lower()
        eslesenler: list[Kayit] = []
        for k in self.kayitlar:
            s = self.ortaklar.get(k.sira)
            ortak_ad = s.secilen.ACIKLAMA if (s and s.secilen) else ""
            ortak_kod = s.secilen.KOD if (s and s.secilen) else k.ortak_kodu
            metin_norm = rapor.normalize_ad(f"{k.ad_soyad} {ortak_ad}")
            metin_ham = f"{k.sira} {k.uye_must_no} {k.kp_no} {k.ortak_kodu} {ortak_kod} {tl(k.tutar)}".lower()
            if (aranan_norm and aranan_norm in metin_norm) or (aranan_ham in metin_ham):
                eslesenler.append(k)

        if not eslesenler:
            self._ara_son_metin = sorgu
            self._ara_son_index = -1
            self._bildirim_goster(f"'{sorgu}' için eşleşen kayıt bulunamadı", "uyari", sure_ms=2200)
            return

        if sorgu == self._ara_son_metin:
            self._ara_son_index = (self._ara_son_index + 1) % len(eslesenler)
        else:
            self._ara_son_metin = sorgu
            self._ara_son_index = 0

        hedef = eslesenler[self._ara_son_index]
        iid = str(hedef.sira)
        self._ara_vurgulu_iid = iid
        self._satiri_yenile(hedef)
        if self.tablo.exists(iid):
            self.tablo.see(iid)
            self.tablo.focus(iid)
        if len(eslesenler) > 1:
            self._bildirim_goster(
                f"Bulundu ({self._ara_son_index + 1}/{len(eslesenler)}): #{hedef.sira} {hedef.ad_soyad or hedef.ortak_kodu}",
                "bilgi", sure_ms=1800,
            )

    def _secim_gostergesi_guncelle(self) -> None:
        """Seçili satırlarda ☑ gösterir, başlık kutusunu ve 'Seçilileri Sil' sayacını günceller."""
        if not hasattr(self, "tablo"):
            return
        secili = set(self.tablo.selection())
        tum = self.tablo.get_children()
        for iid in tum:
            isaret = "☑" if iid in secili else "☐"
            if self.tablo.set(iid, "sec") != isaret:
                self.tablo.set(iid, "sec", isaret)
        self.tablo.heading("sec", text="☑" if tum and len(secili) == len(tum) else "☐")
        if hasattr(self, "btn_sec_sil"):
            self.btn_sec_sil.configure(text=f"Seçilileri Sil ({len(secili)})" if secili else "Seçilileri Sil")

    def _tablo_sirala_uygula(self, basa_kaydir: bool = False) -> None:
        """Tablo satırlarını self._sorunlular_ustte ayarına göre görsel olarak sıralar (veriyi bozmaz)."""
        if not hasattr(self, "tablo"):
            return
        sirali = tablo_gorunum_sirasi(self.kayitlar, self.ortaklar, getattr(self, "_sorunlular_ustte", False))
        for idx, k in enumerate(sirali):
            iid = str(k.sira)
            if self.tablo.exists(iid):
                self.tablo.move(iid, "", idx)
        if basa_kaydir and sirali:
            self.tablo.yview_moveto(0.0)
            ilk_iid = str(sirali[0].sira)
            if self.tablo.exists(ilk_iid):
                self.tablo.see(ilk_iid)
                self.tablo.focus(ilk_iid)

    def _sorunlu_serit_guncelle(self) -> None:
        """Eşleşmeyen kayıtlar için tablo üstündeki uyarı şeridini günceller."""
        if not hasattr(self, "sorunlu_serit") or not self.sorunlu_serit.winfo_exists():
            return
        if not self.kayitlar:
            self._sorunlular_ustte = False
            self.sorunlu_serit.grid_remove()
            return
        if getattr(self, "mesgul", False):
            return
        sorunlular = eslesmeyen_kayitlar(self.kayitlar, self.ortaklar)
        if not sorunlular:
            if getattr(self, "_sorunlular_ustte", False):
                self._sorunlular_ustte = False
                self._tablo_sirala_uygula(basa_kaydir=False)
            self.sorunlu_serit.grid_remove()
            return
        ustte = getattr(self, "_sorunlular_ustte", False)
        self.lbl_sorunlu_bilgi.configure(text=sorunlu_ozet_metni(sorunlular, self.ortaklar, ustte))
        self.btn_sorunlu_ustte.configure(text="Normal Sıraya Dön" if ustte else "Eşleşmeyenleri Üste Al")
        self.sorunlu_serit.grid()
        if ustte:
            self._tablo_sirala_uygula(basa_kaydir=False)

    def _sorunlu_siralama_degistir(self) -> None:
        if getattr(self, "mesgul", False):
            return
        self._sorunlular_ustte = not getattr(self, "_sorunlular_ustte", False)
        self._tablo_sirala_uygula(basa_kaydir=True)
        self._sorunlu_serit_guncelle()

    def _tabloyu_doldur(self, kaydet: bool = True) -> None:
        self.tablo.delete(*self.tablo.get_children())
        for k in tablo_gorunum_sirasi(self.kayitlar, self.ortaklar, getattr(self, "_sorunlular_ustte", False)):
            self._satiri_yenile(k)
        self._bos_durum_guncelle()
        self._secim_gostergesi_guncelle()
        self._ozeti_guncelle()
        self._sorunlu_serit_guncelle()
        self._butonlari_guncelle()
        if kaydet:
            self._oturumu_kaydet()

    def _ozeti_guncelle(self, sifirdan: bool = False) -> None:
        self._anim_iptal("sayac")
        isl = [k for k in self.kayitlar if not k.atlandi]
        atl = len(self.kayitlar) - len(isl)
        self._ilerleme_guncelle()
        r = self.rapor_sonucu

        if not self.kayitlar:
            self._kpi_mevcut = {
                "isl": Decimal("0"),
                "top": Decimal("0.00"),
                "sube": Decimal("0.00"),
                "bul": Decimal("0"),
            }
            self.lbl_kayit.configure(text="—")
            self.lbl_toplam.configure(text="—")
            self.lbl_ortak.configure(text="—")
            self.cap_sube.configure(text="Şube / Kağıt Toplamı")
            self.lbl_sube.configure(text="—")
            self.lbl_saglama.configure(text="", fg_color="transparent")
            self._sorunlu_serit_guncelle()
            return

        toplam = sum((k.tutar for k in isl), Decimal("0.00"))
        bulunan = sum(1 for k in isl if (s := self.ortaklar.get(k.sira)) and s.tamam)
        hedef_isl = Decimal(len(isl))
        hedef_bul = Decimal(bulunan)

        hedef_sube: Decimal | None = None
        sube_son_metin = "—"
        if self.mod == "TH" and r is not None:
            self.cap_sube.configure(text="Şube Toplamı")
            if r.sube_toplami_tahsilat is not None:
                hedef_sube = r.sube_toplami_tahsilat
                sube_son_metin = f"{tl(r.sube_toplami_tahsilat)} TL"
            if r.sagl_tamam:
                self.lbl_saglama.configure(
                    text="● Sağlama Tamam", text_color=RENK["ok_yazi"], fg_color=RENK["ok_rozet"]
                )
            else:
                self.lbl_saglama.configure(
                    text="● Sağlama Hatası", text_color=RENK["hata_yazi"], fg_color=RENK["hata"]
                )
        elif self.mod == "BIRLESIK":
            kom_top = sum((k.tutar for k in isl if k.txn == "KOM"), Decimal("0.00"))
            takip_top = sum((k.tutar for k in isl if k.txn in ("TAKIP", "TKTH")), Decimal("0.00"))
            self.cap_sube.configure(text="KOM / Takip Toplamı")
            sube_son_metin = f"KOM: {tl(kom_top)}  |  Takip: {tl(takip_top)}"
            hedef_sube = None
            self.lbl_saglama.configure(text="Ayrı Fişler", text_color=RENK["vurgu_yazi"], fg_color=RENK["rozet_bg"])
        elif self.mod == "KOM" and self._kagit_toplam_son:
            metin_fark, stil_fark = kagit_fark_hesapla(self.kayitlar, self._kagit_toplam_son)
            self.cap_sube.configure(text="Kağıt Toplamı")
            sube_son_metin = f"{self._kagit_toplam_son} TL"
            try:
                hedef_sube = rapor.tutar_coz(self._kagit_toplam_son)
            except ValueError:
                hedef_sube = None
            fark_bg = RENK["ok_rozet"] if stil_fark == "SaglamaOk.TLabel" else (
                RENK["hata"] if stil_fark == "SaglamaHata.TLabel" else RENK["rozet_bg"]
            )
            self.lbl_saglama.configure(text=metin_fark, text_color=stil_renk(stil_fark), fg_color=fark_bg)
        else:
            self.cap_sube.configure(text="Şube / Kağıt Toplamı")
            self.lbl_sube.configure(text="—")
            self.lbl_saglama.configure(text="", fg_color="transparent")

        if sifirdan:
            bas_isl = Decimal("0")
            bas_top = Decimal("0.00")
            bas_sube = Decimal("0.00")
            bas_bul = Decimal("0")
        else:
            bas_isl = self._kpi_mevcut["isl"]
            bas_top = self._kpi_mevcut["top"]
            bas_sube = self._kpi_mevcut["sube"]
            bas_bul = self._kpi_mevcut["bul"]

        toplam_adim = 16
        adim_no = [0]

        def _sayac_adim() -> None:
            self._anim_ids["sayac"] = None
            if self._kapaniyor or not self.winfo_exists():
                return
            adim_no[0] += 1
            if adim_no[0] >= toplam_adim:
                self._kpi_mevcut = {
                    "isl": hedef_isl,
                    "top": toplam,
                    "sube": hedef_sube if hedef_sube is not None else Decimal("0.00"),
                    "bul": hedef_bul,
                }
                self.lbl_kayit.configure(text=f"{len(isl)}" + (f" (+{atl} atlandı)" if atl else ""))
                self.lbl_toplam.configure(text=f"{tl(toplam)} TL")
                self.lbl_ortak.configure(text=f"{bulunan} / {len(isl)}")
                self.lbl_sube.configure(text=sube_son_metin)
                return

            # Kübik ease-out (1 - (1 - t)^3) ile ~320 ms'de akıcı sayma
            t = adim_no[0] / toplam_adim
            oran = Decimal(str(round(1.0 - (1.0 - t) ** 3, 4)))
            anlik_isl = int(round(bas_isl + (hedef_isl - bas_isl) * oran))
            anlik_top = (bas_top + (toplam - bas_top) * oran).quantize(Decimal("0.01"))
            anlik_bul = int(round(bas_bul + (hedef_bul - bas_bul) * oran))
            self._kpi_mevcut["isl"] = Decimal(anlik_isl)
            self._kpi_mevcut["top"] = anlik_top
            self._kpi_mevcut["bul"] = Decimal(anlik_bul)

            self.lbl_kayit.configure(text=f"{anlik_isl}" + (f" (+{atl} atlandı)" if atl else ""))
            self.lbl_toplam.configure(text=f"{tl(anlik_top)} TL")
            self.lbl_ortak.configure(text=f"{anlik_bul} / {len(isl)}")
            if hedef_sube is not None:
                anlik_sube = (bas_sube + (hedef_sube - bas_sube) * oran).quantize(Decimal("0.01"))
                self._kpi_mevcut["sube"] = anlik_sube
                self.lbl_sube.configure(text=f"{tl(anlik_sube)} TL")
            else:
                self.lbl_sube.configure(text=sube_son_metin)

            self._anim_ids["sayac"] = self.after(20, _sayac_adim)

        _sayac_adim()
        self._sorunlu_serit_guncelle()

    # -------------------------------------------------------------- dosyalar
    def _yeni_liste(self, kayitlar: list[Kayit], mod: str | None, etiket: str, sonuc=None) -> None:
        self._anim_iptal("sayac")
        self._anim_iptal("prog")
        self._prog_mevcut = 0.0
        self.ilerleme_bar.set(0.0)
        self._kpi_mevcut = {
            "isl": Decimal("0"),
            "top": Decimal("0.00"),
            "sube": Decimal("0.00"),
            "bul": Decimal("0"),
        }
        self._sorunlular_ustte = False
        self._ana_sayfa_gorunumu = False
        self.kayitlar, self.mod, self.rapor_sonucu = kayitlar, mod, sonuc
        self.ortaklar.clear()
        self.th_durum.clear()
        self.dosya_yazi.set(etiket)
        self._tabloyu_doldur(kaydet=True)

    def _gecmis_yedekle(self) -> None:
        """Silme öncesi mevcut listeyi ve durumları Ctrl+Z geri alma yığına yedekler."""
        if not self.kayitlar:
            return
        self._gecmis_kayitlar.append(
            {
                "kayitlar": copy.deepcopy(self.kayitlar),
                "mod": self.mod,
                "etiket": self.dosya_yazi.get(),
                "rapor_sonucu": copy.deepcopy(self.rapor_sonucu),
                "ortaklar": copy.deepcopy(self.ortaklar),
                "th_durum": copy.deepcopy(self.th_durum),
                "kagit_toplam": self._kagit_toplam_son,
            }
        )
        if len(self._gecmis_kayitlar) > 20:
            self._gecmis_kayitlar.pop(0)

    def _geri_al(self, event=None):
        """Ctrl+Z ile son silinen listeyi / satırları geri yükler ve diske kaydeder."""
        if event is not None:
            odak = self.focus_get()
            if isinstance(odak, (tk.Entry, tk.Text)) and str(odak.cget("state")) != "disabled":
                return None
        if self.mesgul or not self._gecmis_kayitlar:
            return "break" if event is not None else None
        son = self._gecmis_kayitlar.pop()
        self.kayitlar = copy.deepcopy(son["kayitlar"])
        self.mod = son["mod"]
        self.rapor_sonucu = copy.deepcopy(son["rapor_sonucu"])
        self.ortaklar = copy.deepcopy(son["ortaklar"])
        self.th_durum = copy.deepcopy(son["th_durum"])
        self._kagit_toplam_son = son["kagit_toplam"]
        self.dosya_yazi.set(son["etiket"])
        self._tabloyu_doldur(kaydet=True)
        self._log(f"Geri alındı (Ctrl+Z): {len(self.kayitlar)} kayıt geri yüklendi.")
        self._bildirim_goster(f"Geri alındı ({len(self.kayitlar)} kayıt)", "bilgi")
        return "break" if event is not None else None

    def _ekrani_temizle(self) -> None:
        """Tabloyu ve son_oturum.json / taslak dosyalarını temizler."""
        if self.mesgul:
            OzelMesajKutusu.uyari(self, "İşlem Devam Ediyor", "Önce çalışan işlemi durdurun.")
            return
        if self.kayitlar or OTURUM_DOSYASI.exists() or TASLAK_DOSYASI.exists():
            if not OzelMesajKutusu.soru(
                self,
                "Ekranı / Listeyi Sil",
                "Ekrandaki tablo ve kayıtlı son oturum hafızası tamamen silinecek.\n\nOnaylıyor musunuz?",
                vurgu="tehlike",
            ):
                return
        self._gecmis_yedekle()
        self._temizlik_no += 1
        self._sorunlular_ustte = False
        self.kayitlar.clear()
        self.ortaklar.clear()
        self.th_durum.clear()
        self.rapor_sonucu = None
        self.mod = None
        self._kagit_toplam_son = ""
        oturum_sil()
        taslak_sil()
        self.dosya_yazi.set("Henüz liste yüklenmedi")
        self._tabloyu_doldur(kaydet=False)
        self._log("Ekran ve oturum hafızası tamamen temizlendi. (Geri almak için Ctrl+Z)")
        self._bildirim_goster("Liste temizlendi (Ctrl+Z ile geri alınabilir)", "uyari")

    # ------------------------------------------------ tablo seçim / silme
    def _tumunu_sec(self) -> None:
        self._tumunu_sec_veya_kaldir()

    @staticmethod
    def _birlesik_etiket_olustur(liste: list[Kayit]) -> str:
        n_t = sum(1 for k in liste if k.txn == "TAKIP")
        n_th = sum(1 for k in liste if k.txn == "TKTH")
        n_k = sum(1 for k in liste if k.txn == "KOM")
        parcalar = []
        if n_t:
            parcalar.append(f"{n_t} TAKİP")
        if n_th:
            parcalar.append(f"{n_th} TK.TH.")
        if n_k:
            parcalar.append(f"{n_k} KOM")
        return f"BİRLEŞİK | {', '.join(parcalar)}" if parcalar else f"BİRLEŞİK | {len(liste)} kayıt"

    def _secilileri_sil(self) -> None:
        """Tabloda seçili (Ctrl/Shift ile çoklu) satırları listeden çıkarır ve sıra numaralarını günceller."""
        if self.mesgul:
            OzelMesajKutusu.uyari(self, "İşlem Devam Ediyor", "Önce çalışan işlemi durdurun.")
            return
        sec = {int(i) for i in self.tablo.selection()}
        if not sec:
            OzelMesajKutusu.bilgi(
                self,
                "Seçili Olanları Sil",
                "Önce silinecek satırların solundaki kutucuğa tıklayarak işaretleyin.\n(Tüm satırlar için üstteki kutucuğa veya 'Tümünü Seç' butonuna tıklayın.)",
            )
            return
        uyari = ("\n\nTahsilat raporunda satır silinirse işlenecek toplam ŞUBE TOPLAMI ile farklı olur; "
                 "başlatırken ayrıca onay istenir." if self.mod == "TH" else "")
        if not OzelMesajKutusu.soru(
            self,
            "Seçili Olanları Sil",
            f"{len(sec)} satır listeden silinecek. Onaylıyor musunuz?{uyari}",
            vurgu="tehlike",
        ):
            return
        self._gecmis_yedekle()
        kalan = [k for k in self.kayitlar if k.sira not in sec]
        yeni_ortaklar: dict[int, OrtakSonucu] = {}
        yeni_th_durum: dict[int, tuple[str, str]] = {}
        for yeni_sira, k in enumerate(kalan, start=1):
            eski_sira = k.sira
            k.sira = yeni_sira
            if eski_sira in self.ortaklar:
                yeni_ortaklar[yeni_sira] = self.ortaklar[eski_sira]
            if eski_sira in self.th_durum:
                yeni_th_durum[yeni_sira] = self.th_durum[eski_sira]
        self.kayitlar = kalan
        self.ortaklar = yeni_ortaklar
        self.th_durum = yeni_th_durum
        if not self.kayitlar:
            self.rapor_sonucu = None
            self.mod = None
            self._kagit_toplam_son = ""
            oturum_sil()
            taslak_sil()
            self.dosya_yazi.set("Henüz liste yüklenmedi")
            self._tabloyu_doldur(kaydet=False)
        else:
            if self.mod == "BIRLESIK":
                self.dosya_yazi.set(self._birlesik_etiket_olustur(self.kayitlar))
            elif self.mod == "KOM":
                self.dosya_yazi.set(f"KOM | komisyon listesi ({len(self.kayitlar)} kayıt)")
            else:
                guncel_et = re.sub(r"\(\d+\s+kayıt\)", f"({len(self.kayitlar)} kayıt)", self.dosya_yazi.get())
                self.dosya_yazi.set(guncel_et)
            self._tabloyu_doldur(kaydet=True)
        self._log(f"{len(sec)} satır listeden silindi. (Geri almak için Ctrl+Z)")
        self._bildirim_goster(f"{len(sec)} satır silindi", "uyari")

    def _ayarlar_penceresi(self) -> None:
        """Ayarlar: kooperatife özel hesap kodları (ayarlar.json)."""
        if self._pencere_one_getir_varsa("ayarlar"):
            return
        if self.mesgul:
            OzelMesajKutusu.uyari(self, "İşlem Devam Ediyor", "Önce çalışan işlemi durdurun.")
            return
        a = Ayarlar.yukle()
        pen = ctk.CTkToplevel(self, fg_color=RENK["zemin"])
        self._acik_pencereler["ayarlar"] = pen
        pen.title("Ayarlar - Hesap Kodları")
        pen.resizable(True, True)
        pen.minsize(500, 480)
        pen.transient(self)
        pen_timers: list[str] = []

        kutu = self._kart(pen)
        kutu.pack(fill="both", expand=True, padx=16, pady=16)
        ctk.CTkLabel(kutu, text="Hesap Kodları", font=_f(16, "bold"), text_color=RENK["yazi"]).pack(
            side="top", anchor="w", padx=20, pady=(14, 2)
        )
        ctk.CTkLabel(
            kutu, text="Fiş satırları şablonsuz, aşağıdaki hesap kodlarıyla oluşturulur.",
            font=_f(12), text_color=RENK["soluk"],
        ).pack(side="top", anchor="w", padx=20, pady=(0, 8))

        alt = ctk.CTkFrame(kutu, fg_color="transparent")
        alt.pack(side="bottom", fill="x", padx=20, pady=(10, 14))

        icerik = ctk.CTkScrollableFrame(
            kutu, fg_color="transparent",
            scrollbar_button_color=("#CBD5E1", "#334155"),
            scrollbar_button_hover_color=("#94A3B8", "#475569"),
        )
        icerik.pack(side="top", fill="both", expand=True, padx=10, pady=(0, 4))
        icerik.grid_columnconfigure(0, weight=1)

        alanlar = [
            ("TAHSİLAT (TH)", None),
            ("Borç Hesap Kodu", "th_borc"),
            ("Alacak Hesap Kodu", "th_alacak"),
            ("Satır Açıklaması", "th_aciklama"),
            ("KOMİSYON (KOM)", None),
            ("Banka Hesap Kodu", "kom_banka"),
            ("Banka Detay Kodu", "kom_banka_detay"),
            ("Komisyon Gelir Hesap Kodu", "kom_gelir"),
            ("Satır Açıklaması", "kom_aciklama"),
            ("TAKİP / TAKİP TAHSİLATI / GÜÇLENDİRME", None),
            ("Bloke Sermaye Hesap Kodu", "takip_bloke_sermaye"),
            ("Bloke Sermaye Detay Kodu", "takip_bloke_sermaye_detay"),
            ("Bloke Takip Hesap Kodu", "takip_bloke_takip"),
            ("Güçlendirme Fonu Hesap Kodu", "takip_guclendirme_fonu"),
            ("Güçlendirme Fonu Detay Kodu", "takip_guclendirme_fonu_detay"),
            ("Güçlendirme Takip Hesap Kodu", "takip_guclendirme_takip"),
            ("Vadesiz Mevduat Hesap Kodu", "takip_vadesiz_mevduat"),
            ("Vadesiz Mevduat Detay Kodu", "takip_vadesiz_mevduat_detay"),
            ("Mevduat Alacağı (Faiz) Hesap Kodu", "takip_mevduat_alacagi"),
            ("Geçmiş Gün Faiz Geliri Hesap Kodu", "takip_gecmis_faiz"),
            ("GELİŞMİŞ", None),
            ("Parça başına kişi (0 = tek fiş)", "parca_kisi"),
            ("Komisyon Yüksek Tutar Uyarı Limiti (TL)", "komisyon_uyari_limiti"),
        ]
        degiskenler: dict[str, tk.StringVar] = {}
        satir = 0
        for etiket, ad in alanlar:
            if ad is None:
                ctk.CTkLabel(icerik, text=etiket, font=_f(11, "bold"), text_color=RENK["vurgu_yazi"]).grid(
                    row=satir, column=0, columnspan=2, sticky="w", padx=10, pady=(12, 2))
            else:
                ctk.CTkLabel(icerik, text=etiket, font=_f(12), text_color=RENK["yazi"]).grid(
                    row=satir, column=0, sticky="w", padx=(10, 14), pady=3)
                v = tk.StringVar(value=str(getattr(a, ad)))
                degiskenler[ad] = v
                _girdi_kutusu(icerik, textvariable=v, width=190, height=32, font=_f(12)).grid(
                    row=satir, column=1, sticky="e", padx=(0, 10), pady=3)
            satir += 1

        tema_secim_harita = {
            "Açık (Beyaz)": "acik",
            "Koyu (Siyah)": "koyu",
            "Otomatik (Sistem)": "sistem",
        }
        tema_etiket_harita = {v: k for k, v in tema_secim_harita.items()}
        tema_var = tk.StringVar(value=tema_etiket_harita.get((a.tema or "acik").lower(), "Açık (Beyaz)"))
        ctk.CTkLabel(icerik, text="Görünüm Teması", font=_f(12), text_color=RENK["yazi"]).grid(
            row=satir, column=0, sticky="w", padx=(10, 14), pady=4)
        ctk.CTkOptionMenu(
            icerik,
            values=list(tema_secim_harita.keys()),
            variable=tema_var,
            width=190,
            height=34,
            font=_f(12),
            fg_color=RENK["giris"],
            button_color=RENK["ikincil"],
            button_hover_color=RENK["ikincil_koyu"],
            text_color=RENK["yazi"],
            dropdown_fg_color=RENK["kart"],
            dropdown_hover_color=RENK["ikincil"],
            dropdown_text_color=RENK["yazi"],
            corner_radius=8,
        ).grid(row=satir, column=1, sticky="e", padx=(0, 10), pady=4)
        satir += 1

        coklu_var = tk.BooleanVar(value=bool(getattr(a, "coklu_dekont_modu", False)))

        ctk.CTkLabel(icerik, text="Çoklu Dekont Ekleme Modu", font=_f(12), text_color=RENK["yazi"]).grid(
            row=satir, column=0, sticky="w", padx=(10, 14), pady=3)
        ctk.CTkSwitch(
            icerik,
            text="Aktif",
            variable=coklu_var,
            font=_f(11),
            text_color=RENK["alt_yazi"],
            progress_color=RENK["baslat"],
            button_color=("#FFFFFF", "#E2E8F0"),
            button_hover_color=("#F8FAFC", "#CBD5E1"),
            fg_color=("#DCE2EC", "#323948"),
        ).grid(row=satir, column=1, sticky="e", padx=(0, 10), pady=3)
        satir += 1

        oto_sablon_var = tk.BooleanVar(value=bool(getattr(a, "oto_sablon_kaydet", False)))

        ctk.CTkLabel(icerik, text="Otomatik Şablon Kur + Fişi Sil", font=_f(12, "bold"), text_color=RENK["yazi"]).grid(
            row=satir, column=0, sticky="w", padx=(10, 14), pady=(6, 1))
        ctk.CTkSwitch(
            icerik,
            text="Aktif",
            variable=oto_sablon_var,
            font=_f(11),
            text_color=RENK["alt_yazi"],
            progress_color=RENK["baslat"],
            button_color=("#FFFFFF", "#E2E8F0"),
            button_hover_color=("#F8FAFC", "#CBD5E1"),
            fg_color=("#DCE2EC", "#323948"),
        ).grid(row=satir, column=1, sticky="e", padx=(0, 10), pady=(6, 1))
        satir += 1
        ctk.CTkLabel(
            icerik,
            text="⚠ Açıkken fiş şablon olarak kaydedildikten sonra TOKBYS'den SİLİNİR.",
            font=_f(10, "bold"), text_color=RENK["uyari_yazi"], anchor="w",
        ).grid(row=satir, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 8))
        satir += 1

        def kapat() -> None:
            for tid in pen_timers:
                try:
                    pen.after_cancel(tid)
                except Exception:
                    pass
            pen_timers.clear()
            try:
                pen.grab_release()
            except Exception:
                pass
            if pen.winfo_exists():
                pen.destroy()
            OzelMesajKutusu._odak_geri_ver(self)

        def kaydet() -> None:
            yeni = Ayarlar.yukle()
            try:
                for ad, v in degiskenler.items():
                    ham = v.get().strip()
                    if ad == "parca_kisi":
                        setattr(yeni, ad, int(ham or 0))
                    elif ad == "komisyon_uyari_limiti":
                        setattr(yeni, ad, float(ham.replace(",", ".") if ham else 0.0))
                    else:
                        setattr(yeni, ad, ham)
                yeni.coklu_dekont_modu = bool(coklu_var.get())
                yeni.oto_sablon_kaydet = bool(oto_sablon_var.get())
                yeni.tema = tema_secim_harita.get(tema_var.get(), "acik")
                yeni.kaydet()
                self.ayar = yeni
            except ValueError as e:
                self._hata_bildir("Geçersiz Ayar", e, parent=pen)
                return
            self._tema_uygula(yeni.tema)
            self._coklu_dekont_goster()
            mod_str = "AÇIK" if yeni.coklu_dekont_modu else "KAPALI"
            sablon_str = "AÇIK (fiş şablon sonrası silinir)" if yeni.oto_sablon_kaydet else "KAPALI"
            self._log(f"Ayarlar kaydedildi: Çoklu Dekont {mod_str}, Otomatik Şablon Kur + Fişi Sil {sablon_str}.")
            self._bildirim_goster("Ayarlar kaydedildi", "ok")
            kapat()

        def varsayilan() -> None:
            vars_ayar = Ayarlar()
            for ad, v in degiskenler.items():
                v.set(str(getattr(vars_ayar, ad)))
            tema_var.set(tema_etiket_harita.get(vars_ayar.tema, "Açık (Beyaz)"))
            coklu_var.set(vars_ayar.coklu_dekont_modu)
            oto_sablon_var.set(vars_ayar.oto_sablon_kaydet)

        _dugme(alt, "Kaydet", kaydet, "ana", width=124, height=34).pack(side="right")
        _dugme(alt, "Varsayılanlar", varsayilan, "ikincil", width=124, height=34).pack(side="right", padx=(0, 8))
        pen.protocol("WM_DELETE_WINDOW", kapat)
        pen.bind("<Escape>", lambda _e: kapat())

        def _odakla() -> None:
            if not pen.winfo_exists():
                return
            ekran_yuk = pen.winfo_screenheight() or 768
            hedef_yuk = min(640, max(500, ekran_yuk - 100))
            _merkez_konumla(pen, self, 560, hedef_yuk)
            pen.lift()
            try:
                pen.grab_set()
            except Exception:
                pass
            pen.focus_force()
            pen_timers.append(pen.after(260, lambda: pen.lift() if pen.winfo_exists() else None))

        pen_timers.append(pen.after(80, _odakla))

    def _ilk_acilis_rehberi(self) -> None:
        self._anim_ids["rehber"] = None
        if self._kapaniyor or not self.winfo_exists():
            return
        if getattr(self.ayar, "rehber_gosterildi", False):
            return
        self._tur_baslat(ilk_acilis=True)

    def _rehber_penceresi(self, ilk_acilis: bool = False) -> None:
        self._tur_baslat(ilk_acilis=ilk_acilis)

    def _tur_vurgula(self, hedef_btn=None) -> None:
        """Önceki vurgulu butonun kenarlığını geri yükler ve yenisini kehribar çerçeveyle öne çıkarır."""
        if self._tur_vurgulu_btn is not None and self._tur_eski_kenar is not None:
            try:
                if self._tur_vurgulu_btn.winfo_exists():
                    bw, bc = self._tur_eski_kenar
                    self._tur_vurgulu_btn.configure(border_width=bw, border_color=bc)
            except Exception:
                pass
        self._tur_vurgulu_btn = None
        self._tur_eski_kenar = None
        if hedef_btn is not None:
            try:
                if hedef_btn.winfo_exists():
                    self._tur_eski_kenar = (hedef_btn.cget("border_width"), hedef_btn.cget("border_color"))
                    self._tur_vurgulu_btn = hedef_btn
                    hedef_btn.configure(border_width=2, border_color=("#F59E0B", "#FBBF24"))
            except Exception:
                pass

    def _tur_ornek_doldur(self) -> None:
        """Uygulamalı turda kullanıcının renkleri ve çift tıkla seçimi görebilmesi için 3 örnek satır yükler."""
        if self.mesgul:
            return
        if self.kayitlar and not self._tur_ornek_yuklendi:
            OzelMesajKutusu.bilgi(
                self, "Liste Mevcut",
                "Ekranda zaten gerçek bir listeniz var; onu bozmamak için örnek liste yüklenmedi.",
            )
            return
        k1 = Kayit(sira=1, islem_tarihi="06.10.2026", uye_must_no="05061606",
                   ad_soyad="ERDAL ALP (ÖRNEK)", kp_no="0181-KP011785", tutar=Decimal("1250.00"), txn="KPGK")
        k2 = Kayit(sira=2, islem_tarihi="06.10.2026", uye_must_no="04112233",
                   ad_soyad="MEHMET YILMAZ (ÖRNEK)", kp_no="0181-KP010412", tutar=Decimal("850.00"), txn="KPGK")
        k3 = Kayit(sira=3, islem_tarihi="06.10.2026", uye_must_no="09998877",
                   ad_soyad="AYŞE DEMİR (ÖRNEK)", kp_no="0181-KP019001", tutar=Decimal("420.00"), txn="KPGK")
        dh1 = DetayHesap(ID="ORN1", KOD="000101", ACIKLAMA="ERDAL ALP")
        dh2a = DetayHesap(ID="ORN2A", KOD="000201", ACIKLAMA="MEHMET YILMAZ (1. HESAP)",
                          hucreler=["000201", "MEHMET YILMAZ (1. HESAP)", "04112233"])
        dh2b = DetayHesap(ID="ORN2B", KOD="000202", ACIKLAMA="MEHMET YILMAZ (2. HESAP)",
                          hucreler=["000202", "MEHMET YILMAZ (2. HESAP)", "04112233"])
        sonuc = RaporSonucu(
            kayitlar=[k1, k2, k3],
            sube_toplami_tahsilat=Decimal("2520.00"),
            hesaplanan_tahsilat=Decimal("2520.00"),
            sagl_tamam=True,
        )
        self.kayitlar = [k1, k2, k3]
        self.mod = "TH"
        self.rapor_sonucu = sonuc
        self.th_durum.clear()
        self.ortaklar = {
            1: OrtakSonucu(DURUM_BULUNDU, "grup-sıfırlı", dh1, [dh1]),
            2: OrtakSonucu(DURUM_COKLU, "grup-sıfırlı", None, [dh2a, dh2b], "2 aday (çift tıkla)"),
            3: OrtakSonucu(DURUM_BULUNAMADI, "", None, [], "Bulunamadı"),
        }
        self._sorunlular_ustte = True
        self._tur_ornek_yuklendi = True
        self.dosya_yazi.set("ÖRNEK DENEME LİSTESİ (Tur biterken temizlenir)")
        self._tabloyu_doldur(kaydet=False)
        self._tablo_sirala_uygula(basa_kaydir=True)
        self._sorunlu_serit_guncelle()

    def _tur_ornek_temizle(self) -> None:
        if not self._tur_ornek_yuklendi:
            return
        self._tur_ornek_yuklendi = False
        self._sorunlular_ustte = False
        self.kayitlar.clear()
        self.ortaklar.clear()
        self.th_durum.clear()
        self.rapor_sonucu = None
        self.mod = None
        self.dosya_yazi.set("Henüz liste yüklenmedi")
        self._tabloyu_doldur(kaydet=False)

    def _tur_adimlari(self) -> list[dict]:
        return [
            {
                "btn": getattr(self, "btn_txt", None),
                "baslik": "1 / 5  •  1. Veri Yükle",
                "metin": "Ortadaki 4 işlem kartından veya sol menüden Tahsilat (Halkbank .txt), KOM • Takip / Elle Gir, Maaş Bordrosu (PDF) ya da Kayıtlı Günler'i seçin.\nDenemek için aşağıdaki butona basabilirsiniz.",
                "ornek": True,
            },
            {
                "btn": getattr(self, "btn_tarayici_ac", None),
                "baslik": "2 / 5  •  Tarayıcıyı Aç",
                "metin": "'Tarayıcıyı Aç'a basın. Açılan Chrome'da TOKBYS'ye giriş yapıp ana menüden 'Fiş İşlemleri' ekranını açın.",
                "ornek": False,
            },
            {
                "btn": getattr(self, "btn_baglan", None),
                "baslik": "3 / 5  •  Tarayıcıya Bağlan",
                "metin": "Fiş İşlemleri ekranı açılınca 'Tarayıcıya Bağlan'a basın.\nButon yeşil '✓ TOKBYS Bağlı' olduğunda hazırsınız.",
                "ornek": False,
            },
            {
                "btn": getattr(self, "btn_eslestir", None),
                "baslik": "4 / 5  •  3. Ortakları Eşleştir",
                "metin": "Ortak kodlarını bulmak için basın. Turuncu/kırmızı çıkanlar en üste gelir; satıra çift tıklayıp doğru ortağı seçin.",
                "ornek": False,
            },
            {
                "btn": getattr(self, "btn_baslat", None) or getattr(self, "btn_th", None),
                "baslik": "5 / 5  •  Fişi Başlat",
                "metin": "Tek dinamik başlat butonu yüklü listeye göre otomatik güncellenir. 'Sonunda Otomatik Kaydet' kapalıyken son kontrol sizdedir.",
                "ornek": False,
            },
        ]

    def _tur_baslat(self, ilk_acilis: bool = False) -> None:
        """Sol menüdeki gerçek butonları vurgulayarak kısa, uygulamalı adım adım tur gösterir."""
        if self._kapaniyor or not self.winfo_exists():
            return
        self._tur_ilk_acilis = bool(ilk_acilis)
        self._tur_adim = 0
        self._tur_adim_goster(0)

    def _tur_adim_goster(self, idx: int) -> None:
        adimlar = self._tur_adimlari()
        idx = max(0, min(len(adimlar) - 1, idx))
        self._tur_adim = idx
        adim = adimlar[idx]

        self._tur_vurgula(adim["btn"])

        if self._tur_kart is not None:
            try:
                if self._tur_kart.winfo_exists():
                    self._tur_kart.destroy()
            except Exception:
                pass
            self._tur_kart = None

        kart = ctk.CTkFrame(
            self, fg_color=RENK["kart"], corner_radius=12,
            border_width=2, border_color=("#F59E0B", "#FBBF24"), width=450,
        )
        self._tur_kart = kart

        ust = ctk.CTkFrame(kart, fg_color="transparent")
        ust.pack(fill="x", padx=16, pady=(12, 4))
        ctk.CTkLabel(ust, text=adim["baslik"], font=_f(13, "bold"),
                     text_color=RENK["vurgu_yazi"], anchor="w").pack(side="left")
        _dugme(ust, "✕", lambda: self._tur_kapat(kaydet_onay=True), "hayalet",
               width=28, height=26, font_size=11).pack(side="right")

        ctk.CTkLabel(
            kart, text=adim["metin"], font=_f(11),
            text_color=RENK["yazi"], anchor="w", wraplength=416, justify="left",
        ).pack(fill="x", padx=16, pady=(2, 10))

        alt = ctk.CTkFrame(kart, fg_color="transparent")
        alt.pack(fill="x", padx=16, pady=(0, 12))

        if adim["ornek"]:
            _dugme(alt, "Örnek Listeyle Dene", self._tur_ornek_doldur, "ikincil",
                   width=156, height=30, font_size=11).pack(side="left")

        if idx < len(adimlar) - 1:
            _dugme(alt, "İleri →", lambda: self._tur_adim_goster(idx + 1), "baslat",
                   width=94, height=30, font_size=11).pack(side="right")
        else:
            _dugme(alt, "Bitir ✔", lambda: self._tur_kapat(kaydet_onay=True), "baslat",
                   width=94, height=30, font_size=11).pack(side="right")

        if idx > 0:
            _dugme(alt, "← Geri", lambda: self._tur_adim_goster(idx - 1), "ikincil",
                   width=82, height=30, font_size=11).pack(side="right", padx=(0, 6))

        kart.place(relx=1.0, rely=1.0, x=-24, y=-44, anchor="se")
        kart.lift()

    def _tur_kapat(self, kaydet_onay: bool = True) -> None:
        self._tur_vurgula(None)
        self._tur_ornek_temizle()
        if self._tur_kart is not None:
            try:
                if self._tur_kart.winfo_exists():
                    self._tur_kart.destroy()
            except Exception:
                pass
            self._tur_kart = None
        if kaydet_onay and self._tur_ilk_acilis:
            self._tur_ilk_acilis = False
            try:
                self.ayar = rehber_gosterildi_kaydet(True)
            except Exception:
                self.ayar.rehber_gosterildi = True

    def _yardim_oneri_penceresi(self) -> None:
        """Yardım / Öneri iletişim penceresi: destek e-posta adresini gösterir ve tek tıkla kopyalar."""
        if self._pencere_one_getir_varsa("yardim"):
            return
        pen = ctk.CTkToplevel(self, fg_color=RENK["zemin"])
        self._acik_pencereler["yardim"] = pen
        pen.title("Yardım / Öneri")
        pen.geometry("520x285")
        pen.resizable(False, False)
        pen.transient(self)

        kutu = self._kart(pen)
        kutu.pack(fill="both", expand=True, padx=16, pady=16)

        ust_bilgi = ctk.CTkFrame(kutu, fg_color="transparent")
        ust_bilgi.pack(fill="x", padx=20, pady=(16, 4))
        if self._logo_img is not None:
            tk.Label(
                ust_bilgi, image=self._logo_img, bd=0, highlightthickness=0, bg=_renk_sec(RENK["kart"])
            ).pack(side="left", padx=(0, 12))
        baslik_kutu = ctk.CTkFrame(ust_bilgi, fg_color="transparent")
        baslik_kutu.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(baslik_kutu, text="Yardım / Öneri", font=_f(16, "bold"), text_color=RENK["yazi"],
                     anchor="w").pack(anchor="w")
        ctk.CTkLabel(baslik_kutu, text=f"TOKBYS Fiş Giriş Otomasyonu v{MEVCUT_SURUM}", font=_f(11),
                     text_color=RENK["soluk"], anchor="w").pack(anchor="w")
        ctk.CTkLabel(
            kutu,
            text="Görüş, öneri ve destek talepleriniz için aşağıdaki e-posta adresinden iletişime geçebilirsiniz:",
            font=_f(12), text_color=RENK["soluk"], wraplength=390, justify="left",
        ).pack(anchor="w", padx=20, pady=(8, 14))

        eposta_kutu = ctk.CTkFrame(
            kutu, fg_color=RENK["giris"], corner_radius=8, border_width=1, border_color=RENK["kenar"]
        )
        eposta_kutu.pack(fill="x", padx=20, pady=(0, 16))
        ctk.CTkLabel(
            eposta_kutu, text=DESTEK_EPOSTA, font=_f(15, "bold"), text_color=RENK["yazi"]
        ).pack(pady=12, padx=14)

        alt = ctk.CTkFrame(kutu, fg_color="transparent")
        alt.pack(fill="x", padx=20, pady=(0, 16))
        geri_al_id: list[str | None] = [None]

        def kopyala() -> None:
            self.clipboard_clear()
            self.clipboard_append(DESTEK_EPOSTA)
            self.update()
            if geri_al_id[0] is not None:
                try:
                    pen.after_cancel(geri_al_id[0])
                except Exception:
                    pass
            btn_kopyala.configure(
                text="Kopyalandı", fg_color=RENK["baslat"], hover_color=RENK["baslat_koyu"],
                border_color=("#16A34A", "#3A8261"),
            )
            self._log(f"Destek e-posta adresi panoya kopyalandı: {DESTEK_EPOSTA}")

            def _sifirla() -> None:
                geri_al_id[0] = None
                if pen.winfo_exists():
                    btn_kopyala.configure(
                        text="E-Postayı Kopyala",
                        fg_color=RENK["vurgu"],
                        hover_color=RENK["vurgu_koyu"],
                        border_color=RENK["vurgu_koyu"],
                    )

            geri_al_id[0] = pen.after(1800, _sifirla)

        def kapat() -> None:
            if geri_al_id[0] is not None:
                try:
                    pen.after_cancel(geri_al_id[0])
                except Exception:
                    pass
            try:
                pen.grab_release()
            except Exception:
                pass
            if pen.winfo_exists():
                pen.destroy()
            OzelMesajKutusu._odak_geri_ver(self)

        _dugme(alt, "Kapat", kapat, "ikincil", width=80, height=36).pack(side="right")
        btn_kopyala = _dugme(alt, "E-Postayı Kopyala", kopyala, "ana", width=160, height=36)
        btn_kopyala.pack(side="right", padx=(0, 8))
        _dugme(alt, "🔄 Güncelleme Denetle", lambda: self._guncelleme_kontrol_baslat(manuel=True), "ikincil",
               width=170, height=36).pack(side="left")

        pen.protocol("WM_DELETE_WINDOW", kapat)
        pen.bind("<Escape>", lambda _e: kapat())

        def _odakla() -> None:
            if not pen.winfo_exists():
                return
            _merkez_konumla(pen, self, 520, 285)
            pen.lift()
            try:
                pen.grab_set()
            except Exception:
                pass
            btn_kopyala.focus_set()
            pen.after(260, lambda: pen.lift() if pen.winfo_exists() else None)

        pen.after(80, _odakla)

    def _gun_havuzu_penceresi(self) -> None:
        """Toplu Halkbank .txt raporlarını havuzda biriktirip istendiğinde gün seçerek ekrana getirir."""
        if self._pencere_one_getir_varsa("havuz"):
            return
        if self.mesgul:
            OzelMesajKutusu.uyari(self, "İşlem Devam Ediyor", "Önce çalışan işlemi durdurun.")
            return
        pen = ctk.CTkToplevel(self, fg_color=RENK["zemin"])
        self._acik_pencereler["havuz"] = pen
        pen.title("Gün Havuzu — Toplu .txt Yükle & Gün Seç")
        pen.geometry("800x540")
        pen.minsize(660, 440)
        pen.transient(self)

        kutu = self._kart(pen)
        kutu.pack(fill="both", expand=True, padx=16, pady=16)

        ust = ctk.CTkFrame(kutu, fg_color="transparent")
        ust.pack(side="top", fill="x", padx=18, pady=(14, 6))
        sol_baslik = ctk.CTkFrame(ust, fg_color="transparent")
        sol_baslik.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(sol_baslik, text="Gün Havuzu", font=_f(15, "bold"),
                     text_color=RENK["yazi"], anchor="w").pack(anchor="w")
        ozet_var = tk.StringVar(value="")
        ctk.CTkLabel(sol_baslik, textvariable=ozet_var, font=_f(11),
                     text_color=RENK["soluk"], anchor="w").pack(anchor="w")

        # Alt buton barı önce side="bottom" ile sabitlenir (asla kesilmez)
        alt = ctk.CTkFrame(kutu, fg_color="transparent")
        alt.pack(side="bottom", fill="x", padx=18, pady=(8, 14))

        tf = ctk.CTkFrame(kutu, fg_color="transparent")
        tf.pack(side="top", fill="both", expand=True, padx=18, pady=(4, 6))

        kols = (
            ("durum", "Durum", 86, "center"),
            ("tarih", "Tarih", 96, "center"),
            ("kayit", "Kayıt", 64, "center"),
            ("toplam", "Tahsilat Toplamı", 136, "e"),
            ("saglama", "Sağlama", 96, "center"),
            ("dosya", "Kaynak Dosya", 220, "w"),
        )
        tree = ttk.Treeview(tf, columns=[c[0] for c in kols], show="headings", selectmode="extended")
        for a, b, g, h in kols:
            tree.heading(a, text=b)
            tree.column(a, width=g, anchor=h, stretch=a == "dosya")
        tree.tag_configure("ok", background=_renk_sec(RENK["ok"]), foreground=_renk_sec(("#064E3B", "#ECFDF5")))
        tree.tag_configure("uyari", background=_renk_sec(RENK["uyari"]), foreground=_renk_sec(("#7C2D12", "#FFEDD5")))
        sb = ctk.CTkScrollbar(
            tf, orientation="vertical", command=tree.yview,
            fg_color="transparent", button_color=("#CBD5E1", "#334155"),
            button_hover_color=("#94A3B8", "#475569"), corner_radius=6, width=10,
        )
        tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y", padx=(6, 0))
        tree.pack(side="left", fill="both", expand=True)

        def listeyi_yenile() -> None:
            tree.delete(*tree.get_children())
            gunler = sorted(self.gun_havuzu.keys(), key=_tarih_sirasi)
            bekleyen = 0
            genel_top = Decimal("0.00")
            for g in gunler:
                kayit_g = self.gun_havuzu[g]
                rs: RaporSonucu = kayit_g["rapor_sonucu"]
                isl_g = rs.islenecekler
                top_g = sum((k.tutar for k in isl_g), Decimal("0.00"))
                genel_top += top_g
                islendi = bool(kayit_g.get("islendi", False))
                if not islendi:
                    bekleyen += 1
                durum_txt = "İşlendi ✓" if islendi else "Bekliyor"
                sagl_txt = "Tamam" if rs.sagl_tamam else "Kontrol!"
                dosya_txt = ", ".join(kayit_g.get("kaynaklar") or [])
                tag = ("ok",) if islendi else (("uyari",) if not rs.sagl_tamam else ())
                tree.insert(
                    "", "end", iid=g,
                    values=(durum_txt, g, len(isl_g), f"{tl(top_g)} TL", sagl_txt, dosya_txt),
                    tags=tag,
                )
            if gunler:
                ozet_var.set(f"{len(gunler)} gün ({bekleyen} bekliyor)  •  Toplam: {tl(genel_top)} TL")
            else:
                ozet_var.set("Henüz dosya eklenmedi — '+ .txt Dosyaları Ekle' ile toplu yükleyebilirsiniz.")
            self._havuz_butonu_guncelle()

        def kapat() -> None:
            try:
                pen.grab_release()
            except Exception:
                pass
            if pen.winfo_exists():
                pen.destroy()
            OzelMesajKutusu._odak_geri_ver(self)

        def _grab_yenile() -> None:
            if pen.winfo_exists():
                pen.lift()
                pen.focus_force()
                try:
                    pen.grab_set()
                except Exception:
                    pass

        def dosyalar_ekle() -> None:
            try:
                pen.grab_release()
            except Exception:
                pass
            try:
                yollar = filedialog.askopenfilenames(
                    parent=pen,
                    title="Gün Havuzuna Halkbank .txt Raporları Ekle",
                    initialdir=str(self._rapor_baslangic_klasoru()),
                    filetypes=[("Metin raporu", "*.txt"), ("Tüm dosyalar", "*.*")],
                )
            finally:
                _grab_yenile()
            if not yollar:
                return
            son_klasor = str(Path(yollar[0]).resolve().parent)
            try:
                self.ayar = son_rapor_klasoru_kaydet(son_klasor)
            except Exception:
                self.ayar.son_rapor_klasoru = son_klasor

            toplam_eklenen = 0
            toplam_atlanan = 0
            hatalar: list[str] = []
            for yol in yollar:
                ad = Path(yol).name
                try:
                    sonuc = rapor.oku_halkbank_txt(yol)
                    ekl, atl = havuz_rapor_ekle(self.gun_havuzu, sonuc, ad)
                    toplam_eklenen += len(ekl)
                    toplam_atlanan += len(atl)
                except Exception as e:  # noqa: BLE001
                    hatalar.append(f"{ad}: {e}")
            havuz_kaydet(self.gun_havuzu)
            listeyi_yenile()
            ozet_msg = f"Gün havuzuna {len(yollar)} dosyadan {toplam_eklenen} gün eklendi"
            if toplam_atlanan:
                ozet_msg += f" ({toplam_atlanan} mükerrer atlandı)"
            self._log(ozet_msg + ".")
            self._bildirim_goster(ozet_msg, "ok" if not hatalar else "uyari", sure_ms=3200)
            if hatalar:
                try:
                    pen.grab_release()
                except Exception:
                    pass
                try:
                    OzelMesajKutusu.uyari(pen, "Bazı Dosyalar Okunamadı", "\n".join(hatalar[:10]))
                finally:
                    _grab_yenile()

        def secili_gunu_yukle(_evt=None) -> None:
            sec = sorted(tree.selection(), key=_tarih_sirasi)
            if not sec:
                OzelMesajKutusu.uyari(pen, "Gün Seçilmedi", "Lütfen listeden ekrana getirmek istediğiniz günü seçin.")
                return
            birlesik = self.gun_havuzu[sec[0]]["rapor_sonucu"]
            for g in sec[1:]:
                birlesik = rapor.rapor_birlestir(birlesik, self.gun_havuzu[g]["rapor_sonucu"])
            etiket = f"TH | {sec[0]} (Havuz)" if len(sec) == 1 else f"TH | Havuz ({len(sec)} gün: {sec[0]}..{sec[-1]})"
            self._kagit_toplam_son = ""
            self._yeni_liste(list(birlesik.kayitlar), "TH", etiket, birlesik)
            self._log(f"Gün havuzundan yüklendi: {', '.join(sec)} ({len(birlesik.islenecekler)} işlenecek kayıt).")
            self._bildirim_goster(f"{', '.join(sec)} ekrana getirildi", "ok", sure_ms=2600)
            kapat()
            if not birlesik.sagl_tamam:
                OzelMesajKutusu.uyari(
                    self,
                    "Sağlama Hatası",
                    "Seçilen günün rapor sağlaması tutmuyor:\n\n" + "\n".join(birlesik.uyarilar),
                )

        def secili_sil() -> None:
            sec = list(tree.selection())
            if not sec:
                return
            for g in sec:
                self.gun_havuzu.pop(g, None)
            havuz_kaydet(self.gun_havuzu)
            listeyi_yenile()

        def durum_degistir() -> None:
            sec = list(tree.selection())
            if not sec:
                return
            for g in sec:
                if g in self.gun_havuzu:
                    self.gun_havuzu[g]["islendi"] = not bool(self.gun_havuzu[g].get("islendi", False))
            havuz_kaydet(self.gun_havuzu)
            listeyi_yenile()

        def havuzu_temizle() -> None:
            if not self.gun_havuzu:
                return
            try:
                pen.grab_release()
            except Exception:
                pass
            try:
                onay = OzelMesajKutusu.soru(
                    pen, "Havuzu Temizle",
                    "Gün havuzundaki tüm günler silinecek.\n(Ana ekrandaki açık liste silinmez.)\n\nOnaylıyor musunuz?",
                    vurgu="tehlike",
                )
            finally:
                _grab_yenile()
            if not onay:
                return
            self.gun_havuzu.clear()
            havuz_kaydet(self.gun_havuzu)
            listeyi_yenile()

        _dugme(ust, "Havuzu Temizle", havuzu_temizle, "tehlike", width=130, height=32, font_size=11).pack(
            side="right", padx=(6, 0))
        _dugme(ust, "+ .txt Dosyaları Ekle", dosyalar_ekle, "ana", width=180, height=32, font_size=11).pack(
            side="right")

        _dugme(alt, "Seçili Günü Sil", secili_sil, "ikincil", width=130, height=34, font_size=11).pack(side="left")
        _dugme(alt, "İşlendi / Bekliyor", durum_degistir, "ikincil", width=142, height=34, font_size=11).pack(
            side="left", padx=(6, 0))
        _dugme(alt, "✔ Seçili Günü Ekrana Getir", secili_gunu_yukle, "baslat", width=210, height=34, font_size=11).pack(
            side="right")
        _dugme(alt, "Kapat", kapat, "ikincil", width=86, height=34, font_size=11).pack(side="right", padx=(0, 8))

        tree.bind("<Double-1>", secili_gunu_yukle)
        tree.bind("<Return>", secili_gunu_yukle)
        tree.bind("<Delete>", lambda _e: secili_sil())
        pen.protocol("WM_DELETE_WINDOW", kapat)
        pen.bind("<Escape>", lambda _e: kapat())

        listeyi_yenile()

        def _odakla() -> None:
            if not pen.winfo_exists():
                return
            _merkez_konumla(pen, self, 800, 540)
            pen.lift()
            try:
                pen.grab_set()
            except Exception:
                pass
            pen.focus_force()
            pen.after(260, lambda: pen.lift() if pen.winfo_exists() else None)

        pen.after(80, _odakla)

    def _rapor_baslangic_klasoru(self) -> Path:
        kayitli = (getattr(self.ayar, "son_rapor_klasoru", "") or "").strip()
        if kayitli:
            yol = Path(kayitli)
            if yol.is_dir():
                return yol
        return _uygulama_dizini()

    def _halkbank_yukle(self) -> None:
        if getattr(self, "_dosya_seciliyor", False):
            return
        self._dosya_seciliyor = True
        try:
            yol = filedialog.askopenfilename(
                title="Halkbank PKOPI021 raporu",
                initialdir=str(self._rapor_baslangic_klasoru()),
                filetypes=[("Metin raporu", "*.txt"), ("Tüm dosyalar", "*.*")],
            )
            if not yol:
                return
            klasor = str(Path(yol).resolve().parent)
            try:
                self.ayar = son_rapor_klasoru_kaydet(klasor)
            except Exception:
                self.ayar.son_rapor_klasoru = klasor
            self._halkbank_dosya_yukle(yol)
        finally:
            self._dosya_seciliyor = False

    def _gun_secici_penceresi(self, sonuc: RaporSonucu, gunler: list[str]) -> list[str] | None:
        """Birden fazla güne ait tek Halkbank .txt dosyasından yüklenecek günleri seçtirir."""
        pen = ctk.CTkToplevel(self, fg_color=RENK["zemin"])
        pen.title("Rapor Günlerini Seç")
        pen.resizable(True, True)
        pen.minsize(460, 280)
        pen.transient(self)
        secim_sonuc: list[list[str] | None] = [None]

        kutu = self._kart(pen)
        kutu.pack(fill="both", expand=True, padx=16, pady=16)
        ctk.CTkLabel(kutu, text="Çok Günlü Rapor Tespit Edildi", font=_f(15, "bold"),
                     text_color=RENK["yazi"]).pack(side="top", anchor="w", padx=18, pady=(14, 4))
        ctk.CTkLabel(
            kutu,
            text="Yüklemek istediğiniz günleri işaretleyin (varsayılan olarak tüm günler seçilidir):",
            font=_f(12), text_color=RENK["soluk"], wraplength=420, justify="left",
        ).pack(side="top", anchor="w", padx=18, pady=(0, 10))

        # Alt buton barı önce side="bottom" ile sabitlenir; böylece çok gün olsa bile butonlar asla kesilmez
        alt = ctk.CTkFrame(kutu, fg_color="transparent")
        alt.pack(side="bottom", fill="x", padx=18, pady=(6, 14))

        liste_cerceve = ctk.CTkScrollableFrame(
            kutu, fg_color=RENK["giris"], corner_radius=8,
            border_width=1, border_color=RENK["kenar"],
            scrollbar_button_color=("#CBD5E1", "#334155"),
            scrollbar_button_hover_color=("#94A3B8", "#475569"),
        )
        liste_cerceve.pack(side="top", fill="both", expand=True, padx=18, pady=(0, 6))

        gun_varlari: dict[str, tk.BooleanVar] = {}
        for g in gunler:
            satirlar_g = [k for k in sonuc.kayitlar if k.islem_tarihi == g and not k.atlandi]
            top_g = sum((k.tutar for k in satirlar_g), Decimal("0.00"))
            v = tk.BooleanVar(value=True)
            gun_varlari[g] = v
            ctk.CTkCheckBox(
                liste_cerceve,
                text=f"{g}   •   {len(satirlar_g)} kayıt   •   {tl(top_g)} TL",
                variable=v,
                font=_f(12, "bold"),
                text_color=RENK["yazi"],
                fg_color=RENK["baslat"],
                hover_color=RENK["baslat_koyu"],
            ).pack(anchor="w", padx=10, pady=5)

        def kapat() -> None:
            try:
                pen.grab_release()
            except Exception:
                pass
            if pen.winfo_exists():
                pen.destroy()
            OzelMesajKutusu._odak_geri_ver(self)

        def onayla() -> None:
            secilen = [g for g, v in gun_varlari.items() if v.get()]
            if not secilen:
                OzelMesajKutusu.uyari(pen, "Gün Seçilmedi", "Lütfen en az bir gün seçin.")
                return
            secim_sonuc[0] = secilen
            kapat()

        def hepsini_degistir() -> None:
            hepsi_secili = all(v.get() for v in gun_varlari.values())
            for v in gun_varlari.values():
                v.set(not hepsi_secili)

        _dugme(alt, "Tümünü Seç/Bırak", hepsini_degistir, "ikincil", width=140, height=34).pack(side="left")
        _dugme(alt, "Yükle", onayla, "baslat", width=110, height=34).pack(side="right")
        _dugme(alt, "İptal", kapat, "ikincil", width=86, height=34).pack(side="right", padx=(0, 8))

        pen.protocol("WM_DELETE_WINDOW", kapat)
        pen.bind("<Escape>", lambda _e: kapat())
        pen.bind("<Return>", lambda _e: onayla())
        pen.update_idletasks()
        yuk = min(540, max(280, 195 + len(gunler) * 38))
        _merkez_konumla(pen, self, 500, yuk)
        pen.update()
        try:
            pen.grab_set()
        except Exception:
            pass
        pen.focus_force()
        pen.wait_window()
        return secim_sonuc[0]

    def _halkbank_dosya_yukle(self, yol: str | Path, secili_gunler: list[str] | None = None) -> None:
        try:
            sonuc = rapor.oku_halkbank_txt(yol)
        except Exception as e:  # noqa: BLE001
            self._hata_bildir("Rapor Okunamadı", e, baglam="rapor")
            return
        gunler = sorted(
            {k.islem_tarihi for k in sonuc.kayitlar if k.islem_tarihi},
            key=lambda t: (
                tuple(int(x) for x in reversed(t.split(".")))
                if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", t)
                else (9999, 99, 99)
            ),
        )
        if len(gunler) > 1:
            if secili_gunler is None:
                secili_gunler = self._gun_secici_penceresi(sonuc, gunler)
            if not secili_gunler:
                self._log("Rapor yükleme gün seçimi iptal edildi.")
                return
            sonuc = rapor.rapor_gun_filtrele(sonuc, secili_gunler)
        self._kagit_toplam_son = ""
        dosya_adi = Path(yol).name

        # Mükerrer gün uyarısı (Gün Havuzu'nda daha önce işlendi olarak işaretliyse)
        islenmis_gunler = [
            g for g in {k.islem_tarihi for k in sonuc.kayitlar if k.islem_tarihi}
            if getattr(self, "gun_havuzu", {}).get(g, {}).get("islendi", False)
        ]
        if islenmis_gunler:
            if not OzelMesajKutusu.soru(
                self,
                "Daha Önce İşlenmiş Gün",
                f"Seçtiğiniz rapordaki şu gün(ler) daha önce İŞLENDİ olarak kaydedilmiş:\n"
                f"  • {', '.join(sorted(islenmis_gunler))}\n\n"
                f"Yine de yüklemek istiyor musunuz?",
                vurgu="uyari",
            ):
                self._log("Daha önce işlenmiş gün uyarısı nedeniyle rapor yükleme iptal edildi.")
                return

        coklu_aktif = getattr(self.ayar, "coklu_dekont_modu", False)
        if coklu_aktif and self.mod == "TH" and self.kayitlar and self.rapor_sonucu is not None:
            # Çoklu Dekont Modu Açık: Tabloyu sıfırlamadan yeni rapor kayıtlarını altına ekle
            self._gecmis_yedekle()
            birlesik_sonuc = rapor.rapor_birlestir(self.rapor_sonucu, sonuc)
            eski_sayi = len(self.kayitlar)
            yeni_eklenenler = birlesik_sonuc.kayitlar[eski_sayi:]
            self.kayitlar = birlesik_sonuc.kayitlar
            self.rapor_sonucu = birlesik_sonuc

            mevcut_etiket = self.dosya_yazi.get() or "TH"
            if " + " in mevcut_etiket:
                parcalar = mevcut_etiket.split(" + ")
                self.dosya_yazi.set(f"TH | Çoklu Rapor ({len(parcalar) + 1} dosya)")
            elif "Çoklu Rapor" in mevcut_etiket:
                m_sayi = re.search(r"\((\d+) dosya\)", mevcut_etiket)
                n = int(m_sayi.group(1)) + 1 if m_sayi else 2
                self.dosya_yazi.set(f"TH | Çoklu Rapor ({n} dosya)")
            else:
                self.dosya_yazi.set(f"{mevcut_etiket} + {dosya_adi}")

            for k in yeni_eklenenler:
                self._satiri_yenile(k)
            self._ozeti_guncelle()
            self._butonlari_guncelle()
            self._oturumu_kaydet()

            tarihler = sorted({k.islem_tarihi for k in self.kayitlar if k.islem_tarihi})
            en_kucuk = rapor.en_kucuk_tarih_sec(tarihler)
            self._log(f"Çoklu Dekont Modu: Yeni rapor listeye eklendi (+{len(sonuc.kayitlar)} satır, {dosya_adi}). "
                      f"Toplam satır: {len(self.kayitlar)}, tarihler: {', '.join(tarihler)} (fiş tarihi: {en_kucuk}).")
            self._bildirim_goster(f"+{len(sonuc.kayitlar)} kayıt eklendi (Toplam {len(self.kayitlar)})", "ok")
        else:
            # Çoklu Dekont Modu Kapalı (veya liste boş): Standart sıfırlayarak yükleme
            self._yeni_liste(sonuc.kayitlar, "TH", f"TH | {dosya_adi}", sonuc)
            tarihler = sorted({k.islem_tarihi for k in sonuc.kayitlar if k.islem_tarihi})
            self._log(f"Rapor yüklendi: {len(sonuc.kayitlar)} satır, {len(sonuc.islenecekler)} işlenecek, "
                      f"tarih(ler): {', '.join(tarihler)}")
            self._bildirim_goster(f"{len(sonuc.kayitlar)} kayıt yüklendi", "ok")

        for u in sonuc.uyarilar:
            self._log(f"UYARI: {u}")
        if not sonuc.sagl_tamam:
            OzelMesajKutusu.uyari(
                self,
                "Sağlama Hatası",
                "Satır toplamı ŞUBE TOPLAMI ile eşleşmiyor veya ayrıştırılamayan satır var.\n\n"
                + "\n".join(sonuc.uyarilar),
            )

    def _tarih_sor(self, parent=None) -> str:
        t = OzelMesajKutusu.girdi(
            parent or self,
            "İşlem Tarihi",
            "Komisyon fişi işlem tarihini girin (GG.AA.YYYY):",
            varsayilan=date.today().strftime("%d.%m.%Y"),
        )
        return (t or "").strip()

    def _komisyon_yukle(self) -> None:
        yol = filedialog.askopenfilename(title="Komisyon listesi", initialdir=_uygulama_dizini(),
                                         filetypes=[("Excel / CSV", "*.xlsx *.xlsm *.csv"), ("Tüm dosyalar", "*.*")])
        if not yol:
            return
        tarih = self._tarih_sor()
        if not tarih:
            return
        try:
            kayitlar = rapor.oku_komisyon_excel(yol, tarih)
        except Exception as e:  # noqa: BLE001
            self._hata_bildir("Komisyon Listesi Okunamadı", e, baglam="komisyon")
            return
        self._yeni_liste(kayitlar, "KOM", f"KOM | {Path(yol).name}")
        self._log(f"Komisyon listesi yüklendi: {len(kayitlar)} kayıt, toplam "
                  f"{tl(sum((k.tutar for k in kayitlar), Decimal('0.00')))} TL")

    def _ortak_onizle_ara(self, ham_kod: str) -> DetayHesap | None:
        """Ortak Kodu veya Müşteri No'yu yerel önbellekten (ortak_eslesme.json ve aktif bellek) arar."""
        rakam = re.sub(r"\D", "", (ham_kod or "").strip())
        if not rakam:
            return None
        sifirsiz = rakam.lstrip("0") or "0"
        for k in self.kayitlar:
            s = self.ortaklar.get(k.sira)
            if s and s.tamam and s.secilen:
                if (s.secilen.KOD.lstrip("0") or "0") == sifirsiz or (k.uye_must_no.lstrip("0") == sifirsiz):
                    return s.secilen
        dh = self.eslesme_kaydi.onbellek_al(
            rakam, self.baglam.get("FirmaId"), self.baglam.get("FirmaYilId")
        )
        if dh:
            return dh
        if self.isci.tarayici:
            bellek = getattr(self.isci.tarayici, "_bellek", {})
            fk = str(self.baglam.get("FirmaId") or "")
            yk = str(self.baglam.get("FirmaYilId") or "")
            for anahtar in (
                (fk, yk, f"KOD:{sifirsiz}"),
                f"KOD:{sifirsiz}", rakam, sifirsiz,
            ):
                s = bellek.get(anahtar)
                if s and s.tamam and s.secilen:
                    return s.secilen
        return None

    # ---------------------------------------- Elle Liste Penceresi (TH / KOM / Takip)
    def _manuel_liste(self) -> None:
        if self._pencere_one_getir_varsa("manuel"):
            return
        pen = ctk.CTkToplevel(self, fg_color=RENK["zemin"])
        self._acik_pencereler["manuel"] = pen
        pen.title("Elle Liste Gir (TH / KOM / Takip) - Hızlı Giriş & Toplu Yapıştır")
        ekran_yuk = pen.winfo_screenheight() or 768
        hedef_yuk = min(680, max(580, ekran_yuk - 80))
        pen.geometry(f"1040x{hedef_yuk}")
        pen.minsize(920, 560)
        pen.transient(self)
        acilis_temizlik_no = self._temizlik_no
        yuklenen_taslak = taslak_yukle()
        taslak_satirlar, taslak_tarih, taslak_kagit, taslak_dh = (
            yuklenen_taslak if yuklenen_taslak else ([], "", "", {})
        )

        if self.mod in ("KOM", "TH", "BIRLESIK") and self.kayitlar and (
            self.mod in ("KOM", "BIRLESIK") or self.dosya_yazi.get().startswith("TH | elle")
        ):
            varsayilan_tarih = self.kayitlar[0].islem_tarihi or taslak_tarih or date.today().strftime("%d.%m.%Y")
            kaynak_satirlar = self.kayitlar
            varsayilan_kagit = self._kagit_toplam_son or taslak_kagit
        elif taslak_satirlar:
            varsayilan_tarih = taslak_tarih or date.today().strftime("%d.%m.%Y")
            kaynak_satirlar = taslak_satirlar
            varsayilan_kagit = taslak_kagit
        else:
            varsayilan_tarih = date.today().strftime("%d.%m.%Y")
            kaynak_satirlar = []
            varsayilan_kagit = ""

        if self.mod == "BIRLESIK" or any(k.txn in ("TAKIP", "TKTH") for k in kaynak_satirlar):
            baslangic_tur = "Takip / Birleşik"
        elif (
            (self.mod == "TH" and self.dosya_yazi.get().startswith("TH | elle"))
            or (taslak_satirlar and all(k.txn not in ("KOM", "TAKIP", "TKTH") for k in taslak_satirlar))
        ):
            baslangic_tur = "Tahsilat (TH)"
        else:
            baslangic_tur = "Komisyon (KOM)"
        tur_var = tk.StringVar(value=baslangic_tur)
        tarih_var = tk.StringVar(value=varsayilan_tarih)
        kagit_toplam_var = tk.StringVar(value=varsayilan_kagit)

        def islem_turu() -> str:
            secim = tur_var.get() or ""
            if "Takip" in secim or "Birleşik" in secim:
                return "BIRLESIK"
            if "Tahsilat" in secim:
                return "TH"
            return "KOM"
        kod_var = tk.StringVar()
        tutar_var = tk.StringVar()
        onizleme_var = tk.StringVar(value="Ortak kodu yazıp Enter'a basın")
        ozet_var = tk.StringVar(value="Kayıt: 0   |   Canlı Genel Toplam: 0,00 TL")
        fark_var = tk.StringVar(value="")

        dh_haritasi: dict[str, DetayHesap] = {}
        for _sira, dh in taslak_dh.items():
            dh_haritasi[f"KOD:{dh.KOD.lstrip('0') or '0'}"] = dh
        for k in self.kayitlar:
            s = self.ortaklar.get(k.sira)
            if s and s.tamam and s.secilen:
                dh_haritasi[_kod_anahtari(k)] = s.secilen
                dh_haritasi[f"KOD:{s.secilen.KOD.lstrip('0') or '0'}"] = s.secilen

        satirlar: list[Kayit] = []
        for i, k in enumerate(kaynak_satirlar):
            ad = k.ad_soyad
            ortak_kodu = k.ortak_kodu
            dh_onb = self._ortak_onizle_ara(ortak_kodu or k.uye_must_no)
            if dh_onb:
                if not ad:
                    ad = dh_onb.ACIKLAMA
                if ortak_kodu:
                    ortak_kodu = dh_onb.KOD
                dh_haritasi[f"KOD:{dh_onb.KOD.lstrip('0') or '0'}"] = dh_onb
            satirlar.append(
                Kayit(sira=i + 1, islem_tarihi=k.islem_tarihi or varsayilan_tarih,
                      uye_must_no=k.uye_must_no, ad_soyad=ad, kp_no=k.kp_no, tutar=k.tutar,
                      txn=k.txn or "KOM", ortak_kodu=ortak_kodu, atlandi=k.atlandi,
                      atlama_nedeni=k.atlama_nedeni, anapara=k.anapara, faiz=k.faiz,
                      guclendirme=k.guclendirme,
                      guclendirme_kalemleri=list(k.guclendirme_kalemleri))
            )
        duzenlenen_idx: list[int | None] = [None]
        onizlenen_dh: list[tuple[str, DetayHesap] | None] = [None]

        def alan(ana_f, baslik: str) -> ctk.CTkFrame:
            c = ctk.CTkFrame(ana_f, fg_color="transparent")
            ctk.CTkLabel(c, text=baslik, font=_f(10, "bold"), text_color=RENK["soluk"]).pack(anchor="w")
            return c

        # 1) Üst: İşlem Türü (KOM / TH / Takip-Birleşik) + Tarih + Kağıt Dip Toplamı (TL)
        f_ust = self._kart(pen)
        f_ust.pack(fill="x", padx=16, pady=(16, 8))
        g0 = alan(f_ust, "İŞLEM TÜRÜ")
        g0.pack(side="left", padx=(16, 14), pady=12)
        seg_tur = ctk.CTkSegmentedButton(
            g0,
            values=["Komisyon (KOM)", "Tahsilat (TH)", "Takip / Birleşik"],
            variable=tur_var,
            font=_f(11, "bold"),
            height=36,
            selected_color=RENK["baslat"],
            selected_hover_color=RENK["baslat_koyu"],
            unselected_color=RENK["giris"],
            unselected_hover_color=RENK["ikincil_koyu"],
            text_color=RENK["yazi"],
            command=lambda _v: taslagi_ve_oturumu_kaydet() if satirlar else None,
        )
        seg_tur.pack(pady=(4, 0))
        g1 = alan(f_ust, "TARİH (GG.AA.YYYY)")
        g1.pack(side="left", padx=(0, 14), pady=12)
        ent_tarih = _girdi_kutusu(g1, textvariable=tarih_var, width=135, height=36, font=_f(14, "bold"))
        ent_tarih.pack(pady=(4, 0))
        g2 = alan(f_ust, "KAĞIT DİP TOPLAMI (TL)")
        g2.pack(side="left", pady=12)
        ent_kagit = _girdi_kutusu(g2, textvariable=kagit_toplam_var, width=155, height=36, font=_f(14, "bold"))
        ent_kagit.pack(pady=(4, 0))
        ctk.CTkLabel(f_ust, text="Kod  >  Enter  >  Tutar  >  Enter", font=_f(11, "bold"),
                     text_color=RENK["soluk"]).pack(side="right", padx=14)

        # 2) Numpad hızlı giriş (mat koyu gri + vurgu kenarlık)
        f_giris = ctk.CTkFrame(pen, fg_color=RENK["kart"], corner_radius=4, border_width=1, border_color=RENK["vurgu"])
        f_giris.pack(fill="x", padx=16, pady=6)
        g3 = alan(f_giris, "ORTAK KODU / MÜŞTERİ NO")
        g3.pack(side="left", padx=(16, 14), pady=12)
        ent_kod = _girdi_kutusu(g3, textvariable=kod_var, width=180, height=44, font=_f(18, "bold"))
        ent_kod.pack(pady=(4, 0))
        g5 = alan(f_giris, "TUTAR (TL)")
        g5.pack(side="right", padx=16, pady=12)
        ent_tutar = _girdi_kutusu(g5, textvariable=tutar_var, width=170, height=44, font=_f(18, "bold"))
        ent_tutar.pack(pady=(4, 0))
        g4 = alan(f_giris, "ÜYE")
        g4.pack(side="left", fill="x", expand=True, padx=6, pady=12)
        lbl_onizleme = ctk.CTkLabel(g4, textvariable=onizleme_var, text_color=RENK["soluk"], font=_f(13, "bold"),
                                    anchor="w", justify="left")
        lbl_onizleme.pack(anchor="w", fill="x", pady=(12, 0))

        # 3) Orta: Tablo + yanında [Seçiliyi Sil] ve [Listeyi Temizle] (alt barlardan sonra pack edilir)
        f_orta = self._kart(pen)

        f_tablo = ctk.CTkFrame(f_orta, fg_color="transparent")
        f_tablo.pack(side="left", fill="both", expand=True, padx=(12, 0), pady=10)
        kols = (("sira", "Sıra", 44, "center"),
                ("tur", "Tür", 64, "center"),
                ("kod", "Kod / Müşteri No", 115, "center"),
                ("ad", "Ad Soyad", 220, "w"),
                ("kp", "KP No", 90, "center"),
                ("anapara", "Anapara", 100, "e"),
                ("faiz", "Faiz", 100, "e"),
                ("tutar", "Toplam (TL)", 110, "e"))
        tree = ttk.Treeview(f_tablo, columns=[c[0] for c in kols], show="headings", selectmode="browse", height=7)
        for a, b, g, h in kols:
            tree.heading(a, text=b)
            tree.column(a, width=g, anchor=h, stretch=a in ("ad",))
        sb = ctk.CTkScrollbar(
            f_tablo, orientation="vertical", command=tree.yview,
            fg_color=RENK["giris"], button_color=RENK["ikincil"], button_hover_color=RENK["ikincil_koyu"],
            corner_radius=4,
        )
        tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y", padx=(6, 0))
        tree.pack(side="left", fill="both", expand=True)

        f_yan = ctk.CTkFrame(f_orta, fg_color="transparent")
        f_yan.pack(side="right", fill="y", padx=12, pady=12)

        def _birlesik_etiket(liste: list[Kayit]) -> str:
            n_t = sum(1 for k in liste if k.txn == "TAKIP")
            n_th = sum(1 for k in liste if k.txn == "TKTH")
            n_k = sum(1 for k in liste if k.txn == "KOM")
            parcalar = []
            if n_t:
                parcalar.append(f"{n_t} TAKİP")
            if n_th:
                parcalar.append(f"{n_th} TK.TH.")
            if n_k:
                parcalar.append(f"{n_k} KOM")
            return f"BİRLEŞİK | {', '.join(parcalar)}" if parcalar else f"BİRLEŞİK | {len(liste)} kayıt"

        def taslagi_ve_oturumu_kaydet() -> None:
            self._kagit_toplam_son = kagit_toplam_var.get().strip()
            t_str = tarih_var.get().strip()
            birlesik_var = islem_turu() == "BIRLESIK" or any(k.txn in ("TAKIP", "TKTH") for k in satirlar)
            secilen_mod = "BIRLESIK" if birlesik_var else islem_turu()
            gecici_ortaklar: dict[int, OrtakSonucu] = {}
            for i, k in enumerate(satirlar, start=1):
                k.sira = i
                k.islem_tarihi = t_str
                if not birlesik_var and k.txn not in ("TAKIP", "TKTH"):
                    k.txn = "KPGK" if secilen_mod == "TH" else "KOM"
                dh = dh_haritasi.get(_kod_anahtari(k)) or self._ortak_onizle_ara(k.ortak_kodu or k.uye_must_no)
                if dh:
                    gecici_ortaklar[k.sira] = OrtakSonucu(DURUM_BULUNDU, "kod", dh, [dh])
            taslak_kaydet(satirlar, t_str, self._kagit_toplam_son, gecici_ortaklar, mod=secilen_mod)
            # Ana ekranda Halkbank .txt raporu yüklüyse otomatik senkron ile üzerine yazma;
            halkbank_yuklu = (
                self.mod == "TH"
                and bool(self.kayitlar)
                and not (self.dosya_yazi.get() or "").startswith("TH | elle")
            )
            if not halkbank_yuklu and (not self.kayitlar or self.mod in ("KOM", "TH", "BIRLESIK")):
                self.kayitlar = [
                    Kayit(sira=k.sira, islem_tarihi=t_str, uye_must_no=k.uye_must_no,
                          ad_soyad=k.ad_soyad, kp_no=k.kp_no, tutar=k.tutar, txn=k.txn,
                          ortak_kodu=k.ortak_kodu, atlandi=k.atlandi, atlama_nedeni=k.atlama_nedeni,
                          anapara=k.anapara, faiz=k.faiz,
                          guclendirme=k.guclendirme,
                          guclendirme_kalemleri=list(k.guclendirme_kalemleri))
                    for k in satirlar
                ]
                self.mod = secilen_mod if self.kayitlar else None
                if secilen_mod == "TH" and self.kayitlar:
                    toplam_th = sum((k.tutar for k in self.kayitlar if not k.atlandi), Decimal("0.00"))
                    self.rapor_sonucu = rapor.RaporSonucu(
                        kayitlar=list(self.kayitlar), sagl_tamam=True,
                        sube_toplami_tahsilat=toplam_th, hesaplanan_tahsilat=toplam_th,
                    )
                else:
                    self.rapor_sonucu = None
                self.ortaklar = dict(gecici_ortaklar)
                if not self.kayitlar:
                    self.dosya_yazi.set("Henüz liste yüklenmedi")
                elif secilen_mod == "BIRLESIK":
                    self.dosya_yazi.set(_birlesik_etiket(self.kayitlar))
                elif secilen_mod == "TH":
                    self.dosya_yazi.set(f"TH | elle tahsilat listesi ({len(self.kayitlar)} kayıt)")
                else:
                    self.dosya_yazi.set(f"KOM | komisyon listesi ({len(self.kayitlar)} kayıt)")
                self._tabloyu_doldur(kaydet=False)
                if self.kayitlar:
                    oturum_kaydet(
                        self.kayitlar, secilen_mod, self.dosya_yazi.get(),
                        ortaklar=self.ortaklar, th_durum=self.th_durum,
                        kagit_toplam=self._kagit_toplam_son,
                    )
                else:
                    oturum_sil()

        def farki_guncelle(*_args) -> None:
            metin_fark, stil_fark = kagit_fark_hesapla(satirlar, kagit_toplam_var.get())
            fark_var.set(metin_fark)
            lbl_fark.configure(text_color=stil_renk(stil_fark))

        def tabloyu_yenile(secili_idx: int | None = None, kaydet: bool = True) -> None:
            tree.delete(*tree.get_children())
            for i, k in enumerate(satirlar):
                k.sira = i + 1
                kod_goster = k.ortak_kodu if k.ortak_kodu else k.uye_must_no
                if k.txn == "TAKIP":
                    tur_goster, fz_goster = "TAKİP", tl(k.faiz)
                    if k.guclendirme > Decimal("0.00"):
                        ap_goster = (
                            f"{tl(k.anapara)} / G:{tl(k.guclendirme)}"
                            if k.anapara > Decimal("0.00")
                            else f"G:{tl(k.guclendirme)}"
                        )
                    else:
                        ap_goster = tl(k.anapara)
                elif k.txn == "TKTH":
                    tur_goster, fz_goster = "TK.TH.", tl(k.faiz)
                    if k.guclendirme > Decimal("0.00"):
                        ap_goster = (
                            f"{tl(k.anapara)} / G:{tl(k.guclendirme)}"
                            if k.anapara > Decimal("0.00")
                            else f"G:{tl(k.guclendirme)}"
                        )
                    else:
                        ap_goster = tl(k.anapara)
                elif k.txn == "KOM":
                    tur_goster, ap_goster, fz_goster = "KOM", "-", "-"
                else:
                    tur_goster, ap_goster, fz_goster = "TH", "-", "-"
                tree.insert(
                    "", "end", iid=str(i),
                    values=(k.sira, tur_goster, kod_goster, k.ad_soyad or "-", k.kp_no or "-",
                            ap_goster, fz_goster, tl(k.tutar)),
                )
            isl = [k for k in satirlar if not k.atlandi]
            toplam = sum((k.tutar for k in isl), Decimal("0.00"))
            n_t = sum(1 for k in isl if k.txn == "TAKIP")
            n_th = sum(1 for k in isl if k.txn == "TKTH")
            n_k = sum(1 for k in isl if k.txn == "KOM")
            if n_t or n_th:
                ozet_var.set(
                    f"TAKİP: {n_t}   •   TK.TH.: {n_th}   •   KOM: {n_k}   |   "
                    f"Genel Toplam: {tl(toplam)} TL"
                )
            else:
                ozet_var.set(f"Kişi Sayısı: {len(isl)}   |   Canlı Genel Toplam: {tl(toplam)} TL")
            farki_guncelle()
            if kaydet:
                if satirlar:
                    taslagi_ve_oturumu_kaydet()
                else:
                    taslak_sil()
                    if self.mod in ("KOM", "BIRLESIK") or not self.kayitlar:
                        self._gecmis_yedekle()
                        self._kagit_toplam_son = ""
                        oturum_sil()
                        self._yeni_liste([], None, "Henüz liste yüklenmedi")
            if secili_idx is not None and 0 <= secili_idx < len(satirlar):
                tree.selection_set(str(secili_idx))
                tree.focus(str(secili_idx))
                tree.see(str(secili_idx))
            elif satirlar:
                tree.see(str(len(satirlar) - 1))

        def onizleme_goster(ham_kod: str) -> None:
            rakam = re.sub(r"\D", "", (ham_kod or "").strip())
            if not rakam:
                onizlenen_dh[0] = None
                onizleme_var.set("Ortak kodu yazıp Enter'a basın")
                lbl_onizleme.configure(text_color=RENK["soluk"])
                return
            sifirsiz = rakam.lstrip("0") or "0"
            dh = dh_haritasi.get(f"KOD:{sifirsiz}") or dh_haritasi.get(f"MUST:{sifirsiz}") or self._ortak_onizle_ara(rakam)
            if dh:
                onizlenen_dh[0] = (sifirsiz, dh)
                dh_haritasi[f"KOD:{dh.KOD.lstrip('0') or '0'}"] = dh
                onizleme_var.set(f"{dh.KOD} - {dh.ACIKLAMA}")
                lbl_onizleme.configure(text_color=RENK["ok_yazi"])
                return
            onizlenen_dh[0] = None
            if self.isci.tarayici and self.isci.tarayici.bagli_mi():
                onizleme_var.set("TOKBYS'den sorgulanıyor...")
                lbl_onizleme.configure(text_color=RENK["vurgu_yazi"])
                self.isci.gonder("kod_onizle", rakam)
            else:
                onizleme_var.set("KAYITSIZ KOD")
                lbl_onizleme.configure(text_color=RENK["hata_yazi"])

        def canli_onizleme_geldi(sorgu_kod: str, sonuc: OrtakSonucu | None) -> None:
            if not pen.winfo_exists():
                return
            sorgu_s = re.sub(r"\D", "", (sorgu_kod or "")).lstrip("0") or "0"
            aktif_s = re.sub(r"\D", "", kod_var.get()).lstrip("0") or "0"
            if sonuc and sonuc.tamam and sonuc.secilen:
                dh = sonuc.secilen
                dh_haritasi[f"KOD:{dh.KOD.lstrip('0') or '0'}"] = dh
                if sorgu_s == aktif_s and kod_var.get().strip():
                    onizlenen_dh[0] = (sorgu_s, dh)
                    onizleme_var.set(f"{dh.KOD} - {dh.ACIKLAMA}")
                    lbl_onizleme.configure(text_color=RENK["ok_yazi"])
                degisti = False
                for k in satirlar:
                    k_s = (k.ortak_kodu or k.uye_must_no).lstrip("0") or "0"
                    if k_s == sorgu_s and not k.ad_soyad:
                        k.ad_soyad = dh.ACIKLAMA
                        if k.ortak_kodu:
                            k.ortak_kodu = dh.KOD
                        degisti = True
                if degisti:
                    tabloyu_yenile(kaydet=True)
            else:
                if sorgu_s == aktif_s and kod_var.get().strip():
                    onizlenen_dh[0] = None
                    onizleme_var.set("KAYITSIZ KOD")
                    lbl_onizleme.configure(text_color=RENK["hata_yazi"])

        self._kod_onizle_cb = canli_onizleme_geldi

        def duzenleme_iptal() -> None:
            duzenlenen_idx[0] = None
            onizlenen_dh[0] = None
            kod_var.set("")
            tutar_var.set("")
            onizleme_var.set("Ortak kodu yazıp Enter'a basın")
            lbl_onizleme.configure(text_color=RENK["soluk"])
            ent_kod.focus_set()

        def satir_ekle_veya_guncelle(_evt=None):
            idx_mevcut = duzenlenen_idx[0]
            if idx_mevcut is not None and 0 <= idx_mevcut < len(satirlar) and satirlar[idx_mevcut].txn in ("TAKIP", "TKTH"):
                secili_duzenle()
                return "break"
            ham_kod = kod_var.get().strip()
            ham_tutar = tutar_var.get().strip()
            if not ham_kod:
                ent_kod.focus_set()
                return "break"
            if not ham_tutar:
                ent_tutar.focus_set()
                return "break"
            try:
                yeni = rapor._komisyon_kaydi(
                    len(satirlar) + 1, ortak_kodu=ham_kod, tutar=ham_tutar, tarih=tarih_var.get().strip()
                )
                if islem_turu() == "TH":
                    yeni.txn = "KPGK"
            except ValueError as e:
                self._hata_bildir("Hatalı Giriş", e, parent=pen)
                ent_tutar.focus_set()
                ent_tutar.select_range(0, "end")
                return "break"

            # Kalkan 2: Önbellekten / önizlemeden bulunan üye adını satıra işle
            rakam_s = re.sub(r"\D", "", ham_kod).lstrip("0") or "0"
            dh = (
                onizlenen_dh[0][1]
                if (onizlenen_dh[0] and onizlenen_dh[0][0] == rakam_s)
                else (dh_haritasi.get(_kod_anahtari(yeni)) or self._ortak_onizle_ara(ham_kod))
            )
            if dh:
                yeni.ad_soyad = dh.ACIKLAMA
                if yeni.ortak_kodu:
                    yeni.ortak_kodu = dh.KOD
                dh_haritasi[_kod_anahtari(yeni)] = dh

            idx = duzenlenen_idx[0]

            # Kalkan 4: Aşırı Tutar (Nokta Unutma) Uyarısı (> 25.000 TL) - yalnızca KOM'da çalışır
            if yeni.txn == "KOM" and yeni.tutar > KOMISYON_ASIRI_TUTAR_ESIK:
                onay = OzelMesajKutusu.soru(
                    pen,
                    "Aşırı Tutar Uyarısı (Nokta Unutma Kontrolü)",
                    f"Girilen komisyon tutarı 25.000 TL'den büyük: {tl(yeni.tutar)} TL\n"
                    f"(Kuruş noktası/virgülü unutulmuş olabilir mi?)\n\n"
                    f"Yine de bu tutarla eklensin mi?",
                    vurgu="tehlike",
                )
                if not onay:
                    ent_tutar.focus_set()
                    ent_tutar.select_range(0, "end")
                    return "break"
            elif yeni.txn == "KOM":
                # Kalkan 4B: Yüksek Komisyon Tutarı Uyarısı (> komisyon_uyari_limiti) - yalnızca KOM'da çalışır
                esik_ayar = getattr(self.ayar, "komisyon_uyari_limiti", 1000.0)
                try:
                    esik_dec = Decimal(str(esik_ayar).replace(",", "."))
                except Exception:
                    esik_dec = Decimal("1000.00")
                if esik_dec > Decimal("0.00") and yeni.tutar > esik_dec:
                    kimlik = yeni.ad_soyad or (yeni.ortak_kodu or yeni.uye_must_no or "-")
                    onay = OzelMesajKutusu.soru(
                        pen,
                        "Yüksek Komisyon Tutarı Uyarısı",
                        f"Girilen komisyon tutarı {tl(esik_dec)} TL limitinin üzerindedir:\n\n"
                        f"  • Ortak: {kimlik}\n"
                        f"  • Tutar: {tl(yeni.tutar)} TL\n\n"
                        f"Hatalı giriş (fazla sıfır vb.) olmadığından emin misiniz?\n"
                        f"Bu tutarla listeye eklensin mi?",
                        vurgu="uyari",
                    )
                    if not onay:
                        ent_tutar.focus_set()
                        ent_tutar.select_range(0, "end")
                        return "break"

            # Kalkan 5: Mükerrer Ortak Kodu Uyarısı
            yeni_anahtar = _kod_anahtari(yeni)
            mukerrer = next(
                (m for i, m in enumerate(satirlar) if i != idx and _kod_anahtari(m) == yeni_anahtar),
                None,
            )
            if mukerrer is not None:
                if not getattr(self.ayar, "coklu_dekont_modu", False):
                    kod_goster = mukerrer.ortak_kodu or mukerrer.uye_must_no
                    isim_goster = f" ({mukerrer.ad_soyad})" if mukerrer.ad_soyad else ""
                    onay = OzelMesajKutusu.soru(
                        pen,
                        "Mükerrer Kod Uyarısı",
                        f"Bu ortak kodu (#{mukerrer.sira}. satırda: {kod_goster}{isim_goster} - {tl(mukerrer.tutar)} TL) "
                        f"listede zaten var.\n\n"
                        f"Aynı kişiye ikinci bir komisyon satırı olarak eklensin mi?",
                    )
                    if not onay:
                        ent_kod.focus_set()
                        ent_kod.select_range(0, "end")
                        return "break"
                else:
                    self._log(f"Çoklu Dekont Modu: #{mukerrer.sira}. satırdaki ortak için ek dekont eklendi ({tl(yeni.tutar)} TL).")

            if idx is not None and 0 <= idx < len(satirlar):
                if not yeni.ad_soyad and _kod_anahtari(yeni) == _kod_anahtari(satirlar[idx]):
                    yeni.ad_soyad = satirlar[idx].ad_soyad
                satirlar[idx] = yeni
                tabloyu_yenile(idx, kaydet=True)
            else:
                satirlar.append(yeni)
                tabloyu_yenile(len(satirlar) - 1, kaydet=True)
            duzenleme_iptal()
            return "break"

        def kod_enter(_evt=None):
            ham = kod_var.get().strip()
            if not ham:
                return "break"
            onizleme_goster(ham)
            ent_tutar.focus_set()
            ent_tutar.select_range(0, "end")
            return "break"

        def _takip_satir_duzenle(idx: int) -> None:
            k = satirlar[idx]
            dp = ctk.CTkToplevel(pen, fg_color=RENK["zemin"])
            dp.title(f"{k.txn} Satırını Düzenle (#{k.sira})")
            dp.resizable(False, False)
            dp.transient(pen)
            kart_d = self._kart(dp)
            kart_d.pack(fill="both", expand=True, padx=14, pady=14)
            v_must = tk.StringVar(value=k.uye_must_no)
            v_ad = tk.StringVar(value=k.ad_soyad)
            v_kp = tk.StringVar(value=k.kp_no)
            v_ap = tk.StringVar(value=tl(k.anapara))
            guc_mevcut = k.guclendirme_kalemleri or ([k.guclendirme] if k.guclendirme > Decimal("0.00") else [])
            v_guc = tk.StringVar(value="; ".join(tl(x) for x in guc_mevcut) if guc_mevcut else "0,00")
            v_faiz = tk.StringVar(value=tl(k.faiz))
            satir_alanlari = [
                ("Müşteri / Grup Kodu (8 hane)", v_must),
                ("Ad Soyad", v_ad),
                ("KP Kodu (yalnız TAKİP)", v_kp),
                ("Anapara / Bloke (TL)", v_ap),
                ("Güçlendirme (TL, çokluysa ; ile)", v_guc),
                ("Faiz (TL)", v_faiz),
            ]
            for r_i, (et, var) in enumerate(satir_alanlari):
                ctk.CTkLabel(kart_d, text=et, font=_f(11), text_color=RENK["yazi"]).grid(
                    row=r_i, column=0, sticky="w", padx=(16, 10), pady=5
                )
                ent_d = _girdi_kutusu(kart_d, textvariable=var, width=220, height=32, font=_f(12))
                ent_d.grid(row=r_i, column=1, sticky="ew", padx=(0, 16), pady=5)
                if et.startswith("KP") and k.txn == "TKTH":
                    ent_d.configure(state="disabled")

            def _kaydet_d() -> None:
                try:
                    ap = rapor.tutar_coz(v_ap.get() or "0")
                    fz = rapor.tutar_coz(v_faiz.get() or "0")
                    ham_guc = (v_guc.get() or "").strip()
                    g_kalem = []
                    if ham_guc:
                        for p_g in re.split(r"[;|]", ham_guc):
                            p_g = p_g.strip()
                            if not p_g:
                                continue
                            tg = rapor.tutar_coz(p_g)
                            if tg < Decimal("0.00"):
                                raise ValueError("Güçlendirme tutarı negatif olamaz")
                            if tg > Decimal("0.00"):
                                g_kalem.append(tg)
                    if ap < Decimal("0.00") or fz < Decimal("0.00"):
                        raise ValueError("Anapara veya faiz negatif olamaz")
                    guc_top = sum(g_kalem, Decimal("0.00")).quantize(Decimal("0.01"))
                    k.uye_must_no = re.sub(r"\D", "", v_must.get())
                    k.ad_soyad = rapor.tr_upper(v_ad.get().strip())
                    if k.txn == "TAKIP":
                        k.kp_no = rapor.tr_upper(v_kp.get().strip())
                    k.anapara = ap
                    k.guclendirme_kalemleri = g_kalem
                    k.guclendirme = guc_top
                    k.faiz = fz
                    k.tutar = (ap + guc_top + fz).quantize(Decimal("0.01"))
                    k.atlandi = k.tutar == Decimal("0.00")
                    k.atlama_nedeni = "Atlandı (0.00 TL)" if k.atlandi else ""
                except ValueError as e:
                    self._hata_bildir("Hatalı Değer", e, parent=dp)
                    return
                tabloyu_yenile(idx, kaydet=True)
                try:
                    dp.grab_release()
                except Exception:
                    pass
                dp.destroy()

            alt_d = ctk.CTkFrame(kart_d, fg_color="transparent")
            alt_d.grid(row=len(satir_alanlari), column=0, columnspan=2, sticky="e", padx=16, pady=(10, 14))
            _dugme(alt_d, "İptal", lambda: (dp.grab_release(), dp.destroy()), "ikincil", width=86, height=32).pack(side="left", padx=(0, 6))
            _dugme(alt_d, "Kaydet", _kaydet_d, "baslat", width=106, height=32).pack(side="left")
            dp.bind("<Return>", lambda _e: _kaydet_d())
            dp.bind("<Escape>", lambda _e: (dp.grab_release(), dp.destroy()))
            dp.after(50, lambda: (_merkez_konumla(dp, pen, 470, 320), dp.grab_set()) if dp.winfo_exists() else None)

        def secili_duzenle(_evt=None) -> None:
            sec = tree.focus() or (tree.selection()[0] if tree.selection() else "")
            if not sec:
                return
            idx = int(sec)
            k = satirlar[idx]
            if k.txn in ("TAKIP", "TKTH"):
                _takip_satir_duzenle(idx)
                return
            duzenlenen_idx[0] = idx
            kod_giris = k.ortak_kodu.lstrip("0") or "0" if k.ortak_kodu else k.uye_must_no
            kod_var.set(kod_giris)
            tutar_var.set(tl(k.tutar))
            onizleme_goster(kod_giris)
            ent_tutar.focus_set()
            ent_tutar.select_range(0, "end")

        def secili_sil(_evt=None) -> None:
            sec = tree.focus() or (tree.selection()[0] if tree.selection() else "")
            if not sec:
                return
            idx = int(sec)
            del satirlar[idx]
            if duzenlenen_idx[0] == idx:
                duzenleme_iptal()
            tabloyu_yenile(min(idx, len(satirlar) - 1) if satirlar else None, kaydet=True)
            ent_kod.focus_set()

        def tumunu_temizle() -> None:
            if satirlar and not OzelMesajKutusu.soru(
                pen, "Listeyi Temizle", "Listedeki tüm satırlar silinsin mi?", vurgu="tehlike"
            ):
                return
            if self.mod == "KOM" and self.kayitlar:
                self._gecmis_yedekle()
            satirlar.clear()
            kagit_toplam_var.set("")
            self._kagit_toplam_son = ""
            taslak_sil()
            if self.mod == "KOM":
                oturum_sil()
                self._yeni_liste([], None, "Henüz liste yüklenmedi")
            duzenleme_iptal()
            tabloyu_yenile(kaydet=False)

        _dugme(f_yan, "Seçiliyi Sil", secili_sil, "ikincil", width=155).pack(pady=(0, 8))
        _dugme(f_yan, "Listeyi Temizle", tumunu_temizle, "uyari_koyu", width=155).pack()
        ctk.CTkLabel(f_yan, text="İpucu: Satırı düzeltmek\niçin üzerine çift\ntıklayın.", font=_f(11),
                     text_color=RENK["soluk"], justify="center").pack(side="bottom", pady=4)

        for k_ev in ("<Return>", "<KP_Enter>"):
            ent_kod.bind(k_ev, kod_enter)
            ent_tutar.bind(k_ev, satir_ekle_veya_guncelle)
        ent_kod.bind("<FocusOut>", lambda _e: onizleme_goster(kod_var.get()) if kod_var.get().strip() else None)
        kagit_toplam_var.trace_add(
            "write", lambda *_a: (farki_guncelle(), taslagi_ve_oturumu_kaydet() if satirlar else None)
        )
        tarih_var.trace_add("write", lambda *_a: taslagi_ve_oturumu_kaydet() if satirlar else None)
        tree.bind("<Double-1>", secili_duzenle)
        tree.bind("<Delete>", secili_sil)

        f_alt = self._kart(pen)
        f_alt.pack(side="bottom", fill="x", padx=16, pady=(4, 14))
        f_alt_sol = ctk.CTkFrame(f_alt, fg_color="transparent")
        f_alt_sol.pack(side="left", fill="x", expand=True, padx=16, pady=10)
        ctk.CTkLabel(f_alt_sol, textvariable=ozet_var, font=_f(14, "bold"), text_color=RENK["yazi"],
                     anchor="w").pack(anchor="w")
        lbl_fark = ctk.CTkLabel(f_alt_sol, textvariable=fark_var, font=_f(12, "bold"), text_color=RENK["soluk"],
                                anchor="w")
        lbl_fark.pack(anchor="w", pady=(2, 0))

        f_toplu = self._kart(pen)
        f_toplu.pack(side="bottom", fill="x", padx=16, pady=(4, 4))
        f_toplu_ust = ctk.CTkFrame(f_toplu, fg_color="transparent")
        f_toplu_ust.pack(fill="x", padx=16, pady=(8, 4))
        ctk.CTkLabel(
            f_toplu_ust,
            text="Toplu Yapıştır  (TARIH;GG.AA.YYYY  |  KOM;...  |  TAKIP_AP/GUC/FAIZ;...  |  TKTH_AP/GUC/FAIZ;...)",
            font=_f(10, "bold"), text_color=RENK["soluk"],
        ).pack(side="left")
        algilama_var = tk.StringVar(value="")
        lbl_algilama = ctk.CTkLabel(f_toplu_ust, textvariable=algilama_var, font=_f(10, "bold"),
                                    text_color=RENK["vurgu_yazi"])
        lbl_algilama.pack(side="right", padx=(0, 10))
        metin = ctk.CTkTextbox(
            f_toplu, font=("Consolas", 12), height=76, fg_color=RENK["giris"], text_color=RENK["yazi"],
            border_width=1, border_color=RENK["kenar"], corner_radius=4
        )
        metin.pack(fill="x", padx=16, pady=(0, 10))

        def _yapistirma_ozet(_evt=None) -> None:
            ham = metin.get("1.0", "end").strip()
            if not ham:
                algilama_var.set("")
                return
            try:
                en_eski_t, _ = rapor.tarih_komutlarini_coz(ham)
                oniz = rapor.oku_birlesik_liste(ham, en_eski_t or tarih_var.get().strip())
                n_t = sum(1 for k in oniz if k.txn == "TAKIP")
                n_th = sum(1 for k in oniz if k.txn == "TKTH")
                n_k = sum(1 for k in oniz if k.txn == "KOM")
                parca = []
                if en_eski_t:
                    parca.append(f"Tarih: {en_eski_t}")
                if n_t:
                    parca.append(f"{n_t} TAKİP")
                if n_th:
                    parca.append(f"{n_th} TK.TH.")
                if n_k:
                    parca.append(f"{n_k} KOM")
                algilama_var.set("Hazır: " + ", ".join(parca) if parca else "")
                lbl_algilama.configure(text_color=RENK["ok_yazi"])
            except ValueError:
                algilama_var.set("Biçim kontrol edilecek")
                lbl_algilama.configure(text_color=RENK["uyari_yazi"])

        metin.bind("<KeyRelease>", lambda _e: pen.after(20, _yapistirma_ozet))
        metin.bind("<<Paste>>", lambda _e: pen.after(30, _yapistirma_ozet))

        def toplu_ekle() -> bool:
            ham = metin.get("1.0", "end").strip()
            if not ham:
                return True
            try:
                en_eski_tarih, bulunan_tarihler = rapor.tarih_komutlarini_coz(ham)
                hedef_tarih = en_eski_tarih or tarih_var.get().strip()
                eklenen = rapor.oku_birlesik_liste(ham, hedef_tarih)
            except ValueError as e:
                self._hata_bildir("Hatalı Satır", e, parent=pen)
                return False
            if en_eski_tarih:
                tarih_var.set(en_eski_tarih)
                for k_mev in satirlar:
                    k_mev.islem_tarihi = en_eski_tarih
                if len(bulunan_tarihler) > 1:
                    self._log(
                        f"Tarih otomatik ayarlandı (en düşük): {en_eski_tarih} "
                        f"(bulunanlar: {', '.join(bulunan_tarihler)})"
                    )
                else:
                    self._log(f"Tarih otomatik ayarlandı: {en_eski_tarih}")
            takip_var_mi = any(k.txn in ("TAKIP", "TKTH") for k in eklenen)
            if takip_var_mi:
                tur_var.set("Takip / Birleşik")
            for k in eklenen:
                dh = self._ortak_onizle_ara(k.ortak_kodu or k.uye_must_no)
                if dh:
                    if not k.ad_soyad:
                        k.ad_soyad = dh.ACIKLAMA
                    if k.ortak_kodu:
                        k.ortak_kodu = dh.KOD
                    dh_haritasi[_kod_anahtari(k)] = dh
                # Çoklu yapıştırmada aynı TAKIP (must, kp) veya TKTH (must) kaydını birleştir
                mevcut = None
                if k.txn == "TAKIP":
                    anahtar_m = (k.uye_must_no.lstrip("0") or "0", k.kp_no)
                    mevcut = next(
                        (m for m in satirlar if m.txn == "TAKIP" and (m.uye_must_no.lstrip("0") or "0", m.kp_no) == anahtar_m),
                        None,
                    )
                elif k.txn == "TKTH":
                    anahtar_m = k.uye_must_no.lstrip("0") or "0"
                    mevcut = next(
                        (m for m in satirlar if m.txn == "TKTH" and (m.uye_must_no.lstrip("0") or "0") == anahtar_m),
                        None,
                    )
                if mevcut is not None:
                    mevcut.anapara = (mevcut.anapara + k.anapara).quantize(Decimal("0.01"))
                    if k.guclendirme_kalemleri:
                        if not mevcut.guclendirme_kalemleri and mevcut.guclendirme > Decimal("0.00"):
                            mevcut.guclendirme_kalemleri.append(mevcut.guclendirme.quantize(Decimal("0.01")))
                        mevcut.guclendirme_kalemleri.extend(
                            x.quantize(Decimal("0.01")) for x in k.guclendirme_kalemleri if x > Decimal("0.00")
                        )
                    elif k.guclendirme > Decimal("0.00"):
                        if not mevcut.guclendirme_kalemleri and mevcut.guclendirme > Decimal("0.00"):
                            mevcut.guclendirme_kalemleri.append(mevcut.guclendirme.quantize(Decimal("0.01")))
                        mevcut.guclendirme_kalemleri.append(k.guclendirme.quantize(Decimal("0.01")))
                    mevcut.guclendirme = (mevcut.guclendirme + k.guclendirme).quantize(Decimal("0.01"))
                    mevcut.faiz = (mevcut.faiz + k.faiz).quantize(Decimal("0.01"))
                    mevcut.tutar = (mevcut.anapara + mevcut.guclendirme + mevcut.faiz).quantize(Decimal("0.01"))
                    mevcut.atlandi = mevcut.tutar == Decimal("0.00")
                    mevcut.atlama_nedeni = "Atlandı (0.00 TL)" if mevcut.atlandi else ""
                    if not mevcut.ad_soyad and k.ad_soyad:
                        mevcut.ad_soyad = k.ad_soyad
                else:
                    satirlar.append(k)
            metin.delete("1.0", "end")
            if en_eski_tarih:
                algilama_var.set(f"Tarih otomatik ayarlandı: {en_eski_tarih}")
                lbl_algilama.configure(text_color=RENK["ok_yazi"])
            else:
                algilama_var.set("")
            tabloyu_yenile(len(satirlar) - 1, kaydet=True)
            ent_kod.focus_set()
            return True

        def excel_ekle() -> None:
            yol = filedialog.askopenfilename(
                parent=pen,
                title="Excel / CSV komisyon listesi",
                initialdir=str(_uygulama_dizini()),
                filetypes=[("Excel / CSV", "*.xlsx *.xlsm *.csv"), ("Tüm dosyalar", "*.*")],
            )
            if not yol:
                return
            try:
                ek = rapor.oku_komisyon_excel(yol, tarih_var.get().strip())
            except Exception as e:  # noqa: BLE001
                self._hata_bildir("Excel/CSV Okunamadı", e, baglam="komisyon", parent=pen)
                return
            for k in ek:
                dh = self._ortak_onizle_ara(k.ortak_kodu or k.uye_must_no)
                if dh:
                    if not k.ad_soyad:
                        k.ad_soyad = dh.ACIKLAMA
                    if k.ortak_kodu:
                        k.ortak_kodu = dh.KOD
                    dh_haritasi[_kod_anahtari(k)] = dh
                satirlar.append(k)
            tabloyu_yenile(len(satirlar) - 1 if satirlar else None, kaydet=True)
            self._log(f"Excel/CSV listesi eklendi: {Path(yol).name} (+{len(ek)} kayıt)")

        metin.bind("<Control-Return>", lambda _e: (toplu_ekle(), "break")[1])
        btn_toplu_ekle = _dugme(f_toplu_ust, "📥 Tabloya Aktar / Ayrıştır", toplu_ekle, "ana", width=210, height=28)
        btn_toplu_ekle.pack(side="right")
        _dugme(f_toplu_ust, "📊 Excel / CSV", excel_ekle, "ikincil", width=116, height=28, font_size=11).pack(
            side="right", padx=(0, 6)
        )

        def pencere_kapat() -> None:
            self._kod_onizle_cb = None
            # Ana ekranda "Listeyi Temizle" yapıldıysa eski pencere listeyi geri getirmesin
            if satirlar and self._temizlik_no == acilis_temizlik_no:
                taslagi_ve_oturumu_kaydet()
            try:
                pen.grab_release()
            except Exception:
                pass
            pen.destroy()

        pen.protocol("WM_DELETE_WINDOW", pencere_kapat)

        def ana_ekrana_aktar() -> None:
            if not toplu_ekle():
                return
            if kod_var.get().strip() and tutar_var.get().strip():
                satir_ekle_veya_guncelle()
            if not satirlar:
                OzelMesajKutusu.uyari(pen, "Boş Liste", "Hiç kayıt girilmedi.")
                return
            t_str = tarih_var.get().strip()
            birlesik_var = islem_turu() == "BIRLESIK" or any(k.txn in ("TAKIP", "TKTH") for k in satirlar)
            secilen_mod = "BIRLESIK" if birlesik_var else islem_turu()
            for i, k in enumerate(satirlar, start=1):
                k.sira = i
                k.islem_tarihi = t_str
                if not birlesik_var and k.txn not in ("TAKIP", "TKTH"):
                    k.txn = "KPGK" if secilen_mod == "TH" else "KOM"
            self._kagit_toplam_son = kagit_toplam_var.get().strip()
            if secilen_mod == "BIRLESIK":
                self._yeni_liste(list(satirlar), "BIRLESIK", _birlesik_etiket(satirlar))
            elif secilen_mod == "TH":
                toplam_th = sum((k.tutar for k in satirlar if not k.atlandi), Decimal("0.00"))
                rapor_th = rapor.RaporSonucu(
                    kayitlar=list(satirlar),
                    sagl_tamam=True,
                    sube_toplami_tahsilat=toplam_th,
                    hesaplanan_tahsilat=toplam_th,
                )
                self._yeni_liste(
                    list(satirlar), "TH",
                    f"TH | elle tahsilat listesi ({len(satirlar)} kayıt)",
                    rapor_sonucu=rapor_th,
                )
            else:
                self._yeni_liste(list(satirlar), "KOM", f"KOM | komisyon listesi ({len(satirlar)} kayıt)")
            for k in self.kayitlar:
                dh = dh_haritasi.get(_kod_anahtari(k)) or self._ortak_onizle_ara(k.ortak_kodu or k.uye_must_no)
                if dh:
                    self.ortaklar[k.sira] = OrtakSonucu(DURUM_BULUNDU, "kod", dh, [dh])
                    if not k.ad_soyad:
                        k.ad_soyad = dh.ACIKLAMA
                    if k.ortak_kodu:
                        k.ortak_kodu = dh.KOD
                    self._satiri_yenile(k)
            self._ozeti_guncelle()
            self._butonlari_guncelle()
            self._oturumu_kaydet()
            toplam = sum((k.tutar for k in satirlar if not k.atlandi), Decimal("0.00"))
            self._log(f"{secilen_mod} listesi ana ekrana aktarıldı: {len(satirlar)} kayıt, toplam {tl(toplam)} TL, tarih {t_str}")
            self._kod_onizle_cb = None
            pen.destroy()

        btn_aktar = _dugme(f_alt, "✔ Listeyi Ana Ekrana Aktar", ana_ekrana_aktar, "baslat", width=225, height=40)
        btn_aktar.pack(side="right", padx=16, pady=10)
        f_orta.pack(fill="both", expand=True, padx=16, pady=6)
        tabloyu_yenile(kaydet=bool(satirlar))
        pen.after(80, lambda: (pen.lift(), pen.focus_force(), ent_kod.focus_set()) if pen.winfo_exists() else None)

    # -------------------------------------------------------------- işlemler
    def _komut(self, komut: str, *args) -> None:
        self.mesgul = True
        self._butonlari_guncelle()
        self.isci.gonder(komut, *args)

    def _tarayici_ac(self) -> None:
        self._log("Tarayıcı açılıyor...")
        self._komut("tarayici_ac")

    def _baglan(self) -> None:
        self._log("Tarayıcıya ve açık Fiş İşlemleri ekranına bağlanılıyor...")
        self._komut("baglan")

    def _eslestir(self) -> None:
        if not self.kayitlar:
            OzelMesajKutusu.uyari(
                self,
                "Ortakları Eşleştir",
                "Önce 'Halkbank .txt Yükle' veya 'Elle Liste Gir (TH / KOM)' ile liste yükleyin.",
            )
            return
        if self.mod == "TH" and self.rapor_sonucu and not self.rapor_sonucu.sagl_tamam:
            if not OzelMesajKutusu.soru(
                self, "Sağlama Hatası", "Rapor sağlaması tutmuyor. Yine de eşleştirilsin mi?", vurgu="tehlike"
            ):
                return
        self.th_durum.clear()
        for k in self.kayitlar:
            s = self.ortaklar.get(k.sira)
            if s is None or s.kilit != "manuel":
                self.ortaklar.pop(k.sira, None)
            self._satiri_yenile(k)
        isl_sayisi = sum(1 for k in self.kayitlar if not k.atlandi)
        self._ilerleme_guncelle(0, isl_sayisi)
        self._log(f"Tarayıcıya bağlanılıyor ve ortak kodları eşleştiriliyor ({isl_sayisi} kayıt)...")
        bekleyen = [k for k in self.kayitlar if not (self.ortaklar.get(k.sira) and self.ortaklar[k.sira].kilit == "manuel")]
        self._komut("eslestir", bekleyen)

    def _fis_tarihi_kontrol_et(self, hedef_tarih: str) -> bool | None:
        """
        Açık TOKBYS fişinin tarihi (#FisTarih) hedef tarihten farklıysa kullanıcıya sorar.
        Dönüş: True (#FisTarih güncellensin), False (olduğu gibi bırak), None (iptal).
        """
        ekran_tarih = (self.baglam.get("FisTarih") or "").strip()
        if not ekran_tarih or ekran_tarih == hedef_tarih:
            return False
        onay = OzelMesajKutusu.soru(
            self,
            "Fiş Tarihi Uyuşmazlığı",
            f"TOKBYS'de açık fişin tarihi {ekran_tarih}, ancak liste tarihi {hedef_tarih}.\n\n"
            f"Fiş tarihini otomatik olarak {hedef_tarih} yapıp devam edilsin mi?\n"
            f"(Hayır derseniz işlem iptal edilir.)",
            vurgu="tehlike",
        )
        return True if onay else None

    def _mukerrer_yazim_kontrol_et(self, kayit_listesi: list[Kayit]) -> bool:
        """Aynı kayıtların zaten 'Yazıldı' durumunda olup olmadığını kontrol eder."""
        zaten_yazilan = [k for k in kayit_listesi if "Yazıldı" in self.th_durum.get(k.sira, ("", ""))[0]]
        if not zaten_yazilan:
            return True
        return OzelMesajKutusu.soru(
            self,
            "Mükerrer Fiş Uyarısı",
            f"Listede zaten 'Yazıldı' olarak işaretli {len(zaten_yazilan)} kayıt var.\n\n"
            f"Aynı kayıtları tekrar yeni bir fişe yazmak istediğinizden emin misiniz?",
            vurgu="tehlike",
        )

    def _uyusmazlik_sor_ve_filtrele(self, isl: list[Kayit], tur_ad: str) -> list[Kayit] | None:
        """
        Eşleşmeyen veya İSİM/KOD UYUŞMAZLIĞI olan satırları kullanıcıya listeler.
        Hiç hazır kayıt yoksa veya kullanıcı iptal ederse None döner; onaylarsa
        güvenli şekilde yalnızca eşleşen kayıtları döner ve atlananları işaretler.
        """
        hazir = [k for k in isl if self.ortaklar.get(k.sira) and self.ortaklar[k.sira].tamam]
        eksik = [k for k in isl if not (self.ortaklar.get(k.sira) and self.ortaklar[k.sira].tamam)]
        self._son_atlanan_kayitlar = []
        if not eksik:
            return hazir
        satirlar_ozet = []
        for k in eksik[:12]:
            s = self.ortaklar.get(k.sira)
            neden = s.mesaj if (s and s.mesaj) else "Eşleşmedi"
            satirlar_ozet.append(f"  • #{k.sira} {k.ad_soyad or '-'} ({k.uye_must_no or k.ortak_kodu}): {neden}")
        if len(eksik) > 12:
            satirlar_ozet.append(f"  • ... ve {len(eksik) - 12} kayıt daha")
        ornek = "\n".join(satirlar_ozet)
        if not hazir:
            OzelMesajKutusu.hata(
                self,
                "Eşleşmemiş / Uyuşmaz Kayıtlar",
                f"{tur_ad}: tüm kayıtlar ({len(eksik)}) eşleşmedi veya isim/kod uyuşmazlığı var.\n"
                f"Lütfen çift tıklayarak elle düzeltin:\n\n{ornek}",
            )
            return None
        onay = OzelMesajKutusu.soru(
            self,
            "Uyuşmaz / Eşleşmemiş Kayıtları Atla",
            f"{len(eksik)} kayıt eşleşmedi veya İSİM/KOD UYUŞMAZLIĞI nedeniyle güvenli şekilde ATLANACAK:\n\n"
            f"{ornek}\n\n"
            f"Kalan {len(hazir)} doğru kayıtla devam edilsin mi?",
            vurgu="tehlike",
        )
        if not onay:
            return None
        for k in eksik:
            s = self.ortaklar.get(k.sira)
            neden = s.mesaj if (s and s.mesaj) else "Eşleşmedi"
            self.th_durum[k.sira] = ("Atlandı (Uyuşmazlık)", "hata")
            self._son_atlanan_kayitlar.append(f"#{k.sira} {k.ad_soyad or '-'} ({k.uye_must_no or k.ortak_kodu}): {neden}")
            self._log(f"⛔ ATLANDI (#{k.sira}): {neden}")
            self._satiri_yenile(k)
        return hazir

    def _kom_baslat(self) -> None:
        """Faz 3: Komisyon (KOM) fişini doldurma. BIRLESIK modda YALNIZCA KOM satırları ayrı fişe basılır."""
        if self.mod not in ("KOM", "BIRLESIK") or not self.kayitlar:
            OzelMesajKutusu.uyari(self, "Komisyon", "Önce 'Elle Liste Gir (TH / KOM)' üzerinden Komisyon (KOM) listesi oluşturun.")
            return
        if self.mod == "BIRLESIK":
            tum_isl = [k for k in self.kayitlar if not k.atlandi and k.txn == "KOM"]
        else:
            tum_isl = [k for k in self.kayitlar if not k.atlandi]
        if not tum_isl:
            OzelMesajKutusu.uyari(self, "Komisyon", "İşlenecek komisyon (KOM) kaydı yok.")
            return
        isl = self._uyusmazlik_sor_ve_filtrele(tum_isl, "Komisyon")
        if not isl:
            return
        if not self._mukerrer_yazim_kontrol_et(isl):
            return
        tarihler = sorted({k.islem_tarihi for k in isl if k.islem_tarihi})
        if not tarihler:
            t_sor = self._tarih_sor()
            if not t_sor:
                return
            for k in isl:
                k.islem_tarihi = t_sor
            tarihler = [t_sor]
        if len(tarihler) != 1:
            if not getattr(self.ayar, "coklu_dekont_modu", False):
                OzelMesajKutusu.hata(self, "Tarih", f"Listede birden fazla işlem tarihi var: {', '.join(tarihler)}")
                return
            secilen_tarih = rapor.en_kucuk_tarih_sec(tarihler)
            self._log(f"Çoklu Dekont Modu: Farklı günler ({', '.join(tarihler)}) tespit edildi. "
                      f"Fiş tarihi olarak en küçük gün olan {secilen_tarih} seçildi.")
            tarihler = [secilen_tarih]
        tarih_guncelle = self._fis_tarihi_kontrol_et(tarihler[0])
        if tarih_guncelle is None:
            return
        toplam = sum((k.tutar for k in isl), Decimal("0.00"))
        oto = self.oto_kaydet.get()

        oto_sablon = oto and bool(getattr(self.ayar, "oto_sablon_kaydet", False))
        oto_not = (
            "DİKKAT: Otomatik Kaydet AÇIK: fiş doldurulunca kaydedilecek"
            + (" ve örnek şablon kurulduktan sonra FİŞ SİLİNECEK.\n" if oto_sablon else ".\n")
            if oto
            else "Güvenli Test Modu: fiş doldurulacak, KAYDETMEYECEK.\n"
        )
        takip_not = (
            "\nNot: Listedeki TAKİP / TK.TH. satırlarına DOKUNULMAYACAK; "
            "bitince yeni boş fiş açıp 'Takip Başlat' butonuna basın.\n"
            if any(not k.atlandi and k.txn in ("TAKIP", "TKTH") for k in self.kayitlar)
            else ""
        )
        if not OzelMesajKutusu.soru(
                self,
                "Komisyon Fişi (KOM)",
                f"{len(isl)} kişi, {tl(toplam)} TL, tarih {tarihler[0]}\n\n"
                "Fiş İşlemleri penceresindeki YENİ BOŞ FİŞ şablonsuz doldurulacak:\n"
                f"- 1. satır: {self.ayar.kom_banka} (Detay {self.ayar.kom_banka_detay}) - Borç = Toplam\n"
                f"- Alt satırlar: {self.ayar.kom_gelir} ({self.ayar.kom_aciklama}) - Alacak = Üye Komisyonu\n"
                + takip_not + "\n"
                + oto_not
                + "\nBaşlansın mı?"):
            return
        if self.mod != "BIRLESIK":
            self.th_durum = {}
        for k in isl:
            self.th_durum[k.sira] = ("Sırada", "")
        for k in self.kayitlar:
            self._satiri_yenile(k)
        self._ilerleme_guncelle(0, len(isl))
        girdiler = [(k, self.ortaklar[k.sira].secilen) for k in isl]
        manuel_siralar = {k.sira for k in isl if self.ortaklar[k.sira].kilit == "manuel"}
        if getattr(self.ayar, "coklu_dekont_modu", False):
            self._log(f"Çoklu Dekont Modu: {len(isl)} dekont satırı sırayla işlenecek.")
        self._aktif_islem = ("KOM", tarihler[0])
        self._log(f"Komisyon (KOM) başlatılıyor: {len(isl)} kişi, {tl(toplam)} TL, {tarihler[0]}")
        self._komut("kom", girdiler, tarihler[0], toplam, oto, bool(tarih_guncelle), manuel_siralar)

    def _takip_baslat(self) -> None:
        """Faz 4: Normal Takip (TAKIP) ve Takip Tahsilatı (TKTH) satırlarını ayrı tek bir Takip fişine basar."""
        if self.mod != "BIRLESIK" or not self.kayitlar:
            OzelMesajKutusu.uyari(
                self, "Takip",
                "Önce 'Elle Liste Gir (TH / KOM)' penceresinden Takip / TK.TH. listesi aktarın.",
            )
            return
        takip_secili = bool(self.takip_normal_sec.get())
        tkth_secili = bool(self.takip_tahsilat_sec.get())
        if not takip_secili and not tkth_secili:
            OzelMesajKutusu.uyari(self, "Takip", "Lütfen en az bir takip türü seçin (Normal Takip veya Takip Tahsilatı).")
            return
        # ZORUNLU SIRALAMA: Önce TÜM Normal Takip (TAKIP), hemen ardından TÜM Takip Tahsilatı (TKTH). KOM ASLA eklenmez!
        takip_tum = [k for k in self.kayitlar if not k.atlandi and k.txn == "TAKIP"] if takip_secili else []
        tkth_tum = [k for k in self.kayitlar if not k.atlandi and k.txn == "TKTH"] if tkth_secili else []
        tum_isl = takip_tum + tkth_tum
        if not tum_isl:
            OzelMesajKutusu.uyari(self, "Takip", "Seçili türlerde işlenecek takip kaydı yok.")
            return
        isl = self._uyusmazlik_sor_ve_filtrele(tum_isl, "Takip")
        if not isl:
            return
        if not self._mukerrer_yazim_kontrol_et(isl):
            return
        takip_list = [k for k in isl if k.txn == "TAKIP"]
        tkth_list = [k for k in isl if k.txn == "TKTH"]
        isl = takip_list + tkth_list
        tarihler = sorted({k.islem_tarihi for k in isl if k.islem_tarihi})
        if not tarihler:
            t_sor = self._tarih_sor()
            if not t_sor:
                return
            for k in isl:
                k.islem_tarihi = t_sor
            tarihler = [t_sor]
        if len(tarihler) != 1:
            if not getattr(self.ayar, "coklu_dekont_modu", False):
                OzelMesajKutusu.hata(self, "Tarih", f"Listede birden fazla işlem tarihi var: {', '.join(tarihler)}")
                return
            secilen_tarih = rapor.en_kucuk_tarih_sec(tarihler)
            self._log(f"Çoklu Dekont Modu: Farklı günler ({', '.join(tarihler)}) tespit edildi. "
                      f"Fiş tarihi olarak en küçük gün olan {secilen_tarih} seçildi.")
            tarihler = [secilen_tarih]
        tarih_guncelle = self._fis_tarihi_kontrol_et(tarihler[0])
        if tarih_guncelle is None:
            return

        takip_top = sum((k.tutar for k in takip_list), Decimal("0.00"))
        tkth_top = sum((k.tutar for k in tkth_list), Decimal("0.00"))
        toplam = takip_top + tkth_top
        oto = self.oto_kaydet.get()
        oto_sablon = oto and bool(getattr(self.ayar, "oto_sablon_kaydet", False))
        oto_not = (
            "DİKKAT: Otomatik Kaydet AÇIK: fiş doldurulunca kaydedilecek"
            + (" ve örnek şablon kurulduktan sonra FİŞ SİLİNECEK.\n" if oto_sablon else ".\n")
            if oto
            else "Güvenli Test Modu: fiş doldurulacak, KAYDETMEYECEK.\n"
        )
        kom_var = any(not k.atlandi and k.txn == "KOM" for k in self.kayitlar)
        kom_not = (
            "\nNot: Listedeki KOM satırlarına DOKUNULMAYACAK; KOM ayrı fişe girilir.\n"
            if kom_var else ""
        )
        if not OzelMesajKutusu.soru(
            self,
            "Takip Fişi (TAKİP + TK.TH.)",
            f"Tarih: {tarihler[0]}   •   Toplam: {tl(toplam)} TL\n\n"
            f"1) Önce Normal Takip (TAKİP): {len(takip_list)} kayıt ({tl(takip_top)} TL)\n"
            f"2) Ardından Takip Tahsilatı (TK.TH.): {len(tkth_list)} kayıt ({tl(tkth_top)} TL)\n"
            + kom_not + "\n"
            "Fiş İşlemleri penceresindeki YENİ BOŞ FİŞ şablonsuz doldurulacak.\n"
            + oto_not
            + "\nBaşlansın mı?",
        ):
            return
        for k in isl:
            self.th_durum[k.sira] = ("Sırada", "")
        for k in self.kayitlar:
            self._satiri_yenile(k)
        self._ilerleme_guncelle(0, len(isl))
        girdiler = [(k, self.ortaklar[k.sira].secilen) for k in isl]
        manuel_siralar = {k.sira for k in isl if self.ortaklar[k.sira].kilit == "manuel"}
        self._aktif_islem = ("TAKİP", tarihler[0])
        self._log(
            f"Takip fişi başlatılıyor: {len(takip_list)} TAKİP + {len(tkth_list)} TK.TH., "
            f"{tl(toplam)} TL, {tarihler[0]}"
        )
        self._komut("takip", girdiler, tarihler[0], toplam, oto, bool(tarih_guncelle), manuel_siralar)

    def _th_baslat(self) -> None:
        """Faz 2: Tahsilat fişini doldurma. Başlamadan önce tüm ön koşullar kontrol edilir."""
        r = self.rapor_sonucu
        if self.mod != "TH" or r is None or not self.kayitlar:
            OzelMesajKutusu.uyari(self, "Tahsilat", "Önce bir Halkbank .txt raporu yükleyin.")
            return
        saglama_onaylandi = False
        if not r.sagl_tamam:
            if not OzelMesajKutusu.soru(
                self,
                "Sağlama Hatası",
                "Rapor sağlaması tutmuyor:\n\n"
                + "\n".join(r.uyarilar)
                + "\n\nYine de tahsilat fişine devam etmek istiyor musunuz?",
                vurgu="tehlike",
            ):
                return
            saglama_onaylandi = True
        tum_isl = [k for k in self.kayitlar if not k.atlandi]
        if not tum_isl:
            OzelMesajKutusu.uyari(self, "Tahsilat", "İşlenecek tahsilat kaydı yok.")
            return
        isl = self._uyusmazlik_sor_ve_filtrele(tum_isl, "Tahsilat")
        if not isl:
            return
        if not self._mukerrer_yazim_kontrol_et(isl):
            return
        tarihler = sorted({k.islem_tarihi for k in isl})
        if len(tarihler) != 1:
            if not getattr(self.ayar, "coklu_dekont_modu", False):
                OzelMesajKutusu.hata(self, "Tarih", f"Raporda birden fazla işlem tarihi var: {', '.join(tarihler)}")
                return
            secilen_tarih = rapor.en_kucuk_tarih_sec(tarihler)
            self._log(f"Çoklu Dekont Modu: Farklı günler ({', '.join(tarihler)}) tespit edildi. "
                      f"Fiş tarihi olarak en küçük gün olan {secilen_tarih} seçildi.")
            tarihler = [secilen_tarih]
        tarih_guncelle = self._fis_tarihi_kontrol_et(tarihler[0])
        if tarih_guncelle is None:
            return
        toplam = sum((k.tutar for k in isl), Decimal("0.00"))
        if toplam != r.sube_toplami_tahsilat and not saglama_onaylandi:
            if not OzelMesajKutusu.soru(
                self,
                "Toplam Uyuşmazlığı",
                f"İşlenecek toplam ({tl(toplam)} TL) ile Şube Toplamı ({tl(r.sube_toplami_tahsilat)} TL) farklı.\n\n"
                "Yine de devam etmek istiyor musunuz?",
                vurgu="tehlike",
            ):
                return
        oto = self.oto_kaydet.get()
        oto_sablon = oto and bool(getattr(self.ayar, "oto_sablon_kaydet", False))
        oto_not = (
            "DİKKAT: Otomatik Kaydet AÇIK: fiş doldurulunca kaydedilecek"
            + (" ve örnek şablon kurulduktan sonra FİŞ SİLİNECEK.\n" if oto_sablon else ".\n")
            if oto
            else "Güvenli Test Modu: fiş doldurulacak, KAYDETMEYECEK.\n"
        )
        if not OzelMesajKutusu.soru(
                self,
                "Tahsilat Fişi",
                f"{len(isl)} kişi, {tl(toplam)} TL, tarih {tarihler[0]}\n\n"
                "Fiş İşlemleri penceresindeki YENİ BOŞ FİŞ şablonsuz doldurulacak.\n"
                + oto_not
                + "\nBaşlansın mı?"):
            return
        self.th_durum = {}
        for k in isl:
            self.th_durum[k.sira] = ("Sırada", "")
        for k in self.kayitlar:
            self._satiri_yenile(k)
        self._ilerleme_guncelle(0, len(isl))
        girdiler = [(k, self.ortaklar[k.sira].secilen) for k in isl]
        manuel_siralar = {k.sira for k in isl if self.ortaklar[k.sira].kilit == "manuel"}
        if getattr(self.ayar, "coklu_dekont_modu", False):
            self._log(f"Çoklu Dekont Modu: {len(isl)} dekont satırı sırayla işlenecek.")
        self._aktif_islem = ("TH", tarihler[0])
        self._log(f"Tahsilat (TH) başlatılıyor: {len(isl)} kişi, {tl(toplam)} TL, {tarihler[0]}")
        self._komut("th", girdiler, tarihler[0], toplam, oto, bool(tarih_guncelle), manuel_siralar)

    def _acil_durdur(self) -> None:
        self.isci.durdur.set()
        self._log("ACİL DURDUR istendi - mevcut sorgu bitince işlem kesilecek.")

    def _oto_kaydet_degisti(self) -> None:
        if self.oto_kaydet.get():
            if not OzelMesajKutusu.soru(
                    self,
                    "Otomatik Kaydet",
                    "Güvenli Test Modu kapatılacak: bot fişi doldurduktan sonra Kaydet() çağıracak.\n\nEmin misiniz?",
                    vurgu="tehlike"):
                self.oto_kaydet.set(False)
                return
            self._log("Otomatik Kaydet AÇIK (Güvenli Test Modu kapalı).")
        else:
            self._log("Güvenli Test Modu: fişler doldurulacak, kaydetme kullanıcıda.")

    # ----------------------------------------------------- aday seçici
    def _satir_cift_tik(self, _evt=None) -> None:
        sec = (
            (_evt and self.tablo.identify_row(_evt.y))
            or self.tablo.focus()
            or (self.tablo.selection()[0] if self.tablo.selection() else "")
        )
        if not sec:
            return
        k = self._kayit(int(sec))
        if not k or k.atlandi:
            return
        s = self.ortaklar.get(k.sira) or OrtakSonucu(DURUM_BULUNAMADI, "", None, [], "Canlı arama yapabilirsiniz")
        self._aday_secici(k, s)

    def _aday_secici(self, k: Kayit, s: OrtakSonucu) -> None:
        pen = ctk.CTkToplevel(self, fg_color=RENK["zemin"])
        pen.title(f"Ortak Seç - {k.ad_soyad} ({k.uye_must_no or k.ortak_kodu})")
        pen.geometry("840x510")
        pen.minsize(720, 440)
        pen.transient(self)
        pen_timers: list[str] = []
        aktif_adaylar: list[DetayHesap] = list(s.adaylar)

        def kapat() -> None:
            if hasattr(self, "_aday_ara_cb"):
                self._aday_ara_cb = None
            for tid in pen_timers:
                try:
                    pen.after_cancel(tid)
                except Exception:
                    pass
            pen_timers.clear()
            try:
                pen.grab_release()
            except Exception:
                pass
            if pen.winfo_exists():
                pen.destroy()
            OzelMesajKutusu._odak_geri_ver(self)

        alt_bar = ctk.CTkFrame(pen, fg_color="transparent")
        alt_bar.pack(side="bottom", fill="x", padx=18, pady=(4, 16))

        ctk.CTkLabel(
            pen,
            text=f"Rapor: {k.ad_soyad} | Müşteri No {k.uye_must_no or k.ortak_kodu} | {tl(k.tutar)} TL\n"
                 f"Durum: {s.durum} - {s.mesaj}",
            font=_f(12),
            text_color=RENK["yazi"],
            justify="left",
            anchor="w",
        ).pack(fill="x", padx=18, pady=(14, 6))

        # Canlı TOKBYS arama çubuğu (BULUNAMADI olan ortakları elle arayıp bağlamak için)
        ara_var = tk.StringVar(value=k.ad_soyad or k.uye_must_no or k.ortak_kodu)
        ara_durum_var = tk.StringVar(value="")
        isci_var = getattr(self, "isci", None)
        if isci_var is not None:
            ara_cer = ctk.CTkFrame(pen, fg_color="transparent")
            ara_cer.pack(fill="x", padx=18, pady=(0, 6))
            ent_ara = _girdi_kutusu(
                ara_cer, textvariable=ara_var, width=320, height=32, font=_f(12),
                placeholder_text="TOKBYS'de ad soyad, ortak kodu veya 8 haneli no ara",
            )
            ent_ara.pack(side="left", padx=(0, 8))

            def _canli_ara(_evt=None) -> None:
                sorgu = ara_var.get().strip()
                if not sorgu:
                    return
                ara_durum_var.set("Aranıyor...")
                isci_var.gonder("aday_ara", sorgu)

            _dugme(ara_cer, "TOKBYS'de Ara", _canli_ara, "ikincil", width=136, height=32, font_size=11).pack(side="left")
            ctk.CTkLabel(ara_cer, textvariable=ara_durum_var, font=_f(11), text_color=RENK["soluk"]).pack(
                side="left", padx=(10, 0)
            )
            ent_ara.bind("<Return>", _canli_ara)
            ent_ara.bind("<KP_Enter>", _canli_ara)

        kart = self._kart(pen)
        kart.pack(fill="both", expand=True, padx=18, pady=(0, 8))

        t = ttk.Treeview(kart, columns=("kod", "aciklama", "hucre"), show="headings", selectmode="browse")
        kaydirma = ttk.Scrollbar(kart, orient="vertical", command=t.yview)
        t.configure(yscrollcommand=kaydirma.set)
        for c, b, g in (("kod", "KOD", 90), ("aciklama", "Açıklama", 260), ("hucre", "Satır bilgisi", 380)):
            t.heading(c, text=b)
            t.column(c, width=g, anchor="w")

        def _adaylari_yukle(liste: list[DetayHesap]) -> None:
            aktif_adaylar[:] = liste
            t.delete(*t.get_children())
            for i, a in enumerate(aktif_adaylar):
                t.insert("", "end", iid=str(i), values=(a.KOD, a.ACIKLAMA, " | ".join(a.hucreler)))
            if aktif_adaylar:
                t.selection_set("0")
                t.focus("0")
                t.see("0")

        _adaylari_yukle(aktif_adaylar)

        if isci_var is not None:
            def _arama_sonucu(_sorgu: str, liste: list[DetayHesap]) -> None:
                if not pen.winfo_exists():
                    return
                _adaylari_yukle(liste)
                ara_durum_var.set(f"{len(liste)} sonuç bulundu" if liste else "Sonuç bulunamadı")

            self._aday_ara_cb = _arama_sonucu

        kaydirma.pack(side="right", fill="y", padx=(0, 6), pady=10)
        t.pack(side="left", fill="both", expand=True, padx=(10, 0), pady=10)

        def sec(evt=None) -> None:
            if evt is not None:
                satir_id = t.identify_row(evt.y)
                if not satir_id:
                    return
                t.selection_set(satir_id)
                t.focus(satir_id)
            secili = t.focus() or (t.selection()[0] if t.selection() else "")
            if not secili:
                return
            dh = aktif_adaylar[int(secili)]
            yeni = OrtakSonucu(DURUM_BULUNDU, "manuel", dh, list(aktif_adaylar), "Kullanıcı seçti")
            for diger in self.kayitlar:
                ayni = (
                    (diger.sira == k.sira)
                    or (k.uye_must_no and diger.uye_must_no == k.uye_must_no)
                    or (k.ortak_kodu and diger.ortak_kodu == k.ortak_kodu)
                )
                if ayni and not diger.atlandi:
                    self.ortaklar[diger.sira] = yeni
                    if not diger.ad_soyad:
                        diger.ad_soyad = dh.ACIKLAMA
                    if diger.ortak_kodu:
                        diger.ortak_kodu = dh.KOD
                    self._satiri_yenile(diger)
            try:
                self.eslesme_kaydi.onbellek_kaydet(
                    self.baglam.get("FirmaId"), dh, firma_yil_id=self.baglam.get("FirmaYilId")
                )
            except TypeError:
                self.eslesme_kaydi.onbellek_kaydet(self.baglam.get("FirmaId"), dh)
            self._log(f"Elle seçildi: {k.ad_soyad} -> {dh.KOD} {dh.ACIKLAMA}")
            self._ozeti_guncelle()
            self._butonlari_guncelle()
            self._oturumu_kaydet()
            kapat()

        t.bind("<Double-1>", sec)
        t.bind("<Return>", lambda _e: sec())
        t.bind("<KP_Enter>", lambda _e: sec())
        pen.protocol("WM_DELETE_WINDOW", kapat)
        pen.bind("<Escape>", lambda _e: kapat())
        _dugme(alt_bar, "Seçili Ortağı Onayla", sec, "ana", width=240, height=38).pack()

        def _odakla() -> None:
            if not pen.winfo_exists():
                return
            _merkez_konumla(pen, self, 840, 510)
            pen.lift()
            try:
                pen.grab_set()
            except Exception:
                pass
            pen.focus_force()
            t.focus_set()
            pen_timers.append(pen.after(260, lambda: pen.lift() if pen.winfo_exists() else None))

        pen_timers.append(pen.after(80, _odakla))

    # ------------------------------------------------------- Maaş Bordrosu (PDF)
    def _maas_bordrosu_penceresi(self) -> None:
        if self._maas_pen is not None:
            try:
                if self._maas_pen.winfo_exists():
                    self._maas_pen.deiconify()
                    self._maas_pen.lift()
                    self._maas_pen.focus_force()
                    return
            except Exception:
                self._maas_pen = None

        pen = ctk.CTkToplevel(self, fg_color=RENK["zemin"])
        self._maas_pen = pen
        pen.title("Maaş Bordrosu (PDF) — TOKBYS Mahsup Fişi")
        ekran_yuk = pen.winfo_screenheight() or 768
        hedef_yuk = min(700, max(600, ekran_yuk - 70))
        pen.geometry(f"1140x{hedef_yuk}")
        pen.minsize(980, 560)
        pen.transient(self)

        durum_veri: dict[str, maas_parser.MaasBordroSonucu | None] = {"bordro": None}
        fis_aciklama_var = tk.StringVar(value="")
        fis_tarihi_var = tk.StringVar(value="")
        dosya_lbl_var = tk.StringVar(value="Henüz PDF seçilmedi")
        kpi_kisi_var = tk.StringVar(value="—")
        kpi_satir_var = tk.StringVar(value="—")
        kpi_borc_var = tk.StringVar(value="—")
        kpi_alacak_var = tk.StringVar(value="—")
        kpi_hazine_var = tk.StringVar(value="—")
        denge_var = tk.StringVar(value="PDF seçilmedi")
        kilit_var = tk.StringVar(value="Önce bir Maaş Bordrosu PDF dosyası seçin.")
        uyari_var = tk.StringVar(value="")

        # 1) Üst kontrol çubuğu
        f_ust = self._kart(pen)
        f_ust.pack(fill="x", padx=16, pady=(14, 8))
        ust_ic = ctk.CTkFrame(f_ust, fg_color="transparent")
        ust_ic.pack(fill="x", padx=14, pady=10)

        def _pdf_sec() -> None:
            baslangic_dizin = getattr(self.ayar, "son_rapor_klasoru", "") or str(_uygulama_dizini())
            if not Path(baslangic_dizin).is_dir():
                baslangic_dizin = str(_uygulama_dizini())
            yol = filedialog.askopenfilename(
                parent=pen,
                title="Maaş Bordrosu PDF Dosyasını Seç",
                initialdir=baslangic_dizin,
                filetypes=[("PDF dosyaları", "*.pdf"), ("Tüm dosyalar", "*.*")],
            )
            if not yol:
                return
            try:
                sonuc = maas_parser.maas_pdf_oku(yol)
            except Exception as e:  # noqa: BLE001
                self._hata_bildir("PDF Okunamadı", e, parent=pen)
                return
            self._maas_yukle_uygula(sonuc)
            self._log(
                f"Maaş bordrosu yüklendi: {Path(yol).name} — "
                f"{len(sonuc.kisiler)} kişi, {len(sonuc.satirlar)} satır, "
                f"Borç {tl(sonuc.toplam_borc)} / Alacak {tl(sonuc.toplam_alacak)} TL"
            )

        def _personel_duzenle() -> None:
            self._maas_personel_penceresi(pen, on_save=lambda: (
                self._maas_yukle_uygula(maas_parser.bordro_yeniden_eslestir(durum_veri["bordro"]))
                if durum_veri["bordro"] is not None else None
            ))

        btn_pdf = _dugme(ust_ic, "📄 PDF Seç", _pdf_sec, "ana", width=128, height=34)
        btn_pdf.pack(side="left", padx=(0, 8))
        btn_pers = _dugme(ust_ic, "👥 Personel Listesi", _personel_duzenle, "ikincil", width=155, height=34)
        btn_pers.pack(side="left", padx=(0, 14))

        ctk.CTkLabel(ust_ic, text="Fiş Açıklaması:", font=_f(11, "bold"),
                     text_color=RENK["soluk"]).pack(side="left", padx=(0, 4))
        ent_acik = _girdi_kutusu(ust_ic, textvariable=fis_aciklama_var, width=165, height=34, font=_f(12, "bold"))
        ent_acik.pack(side="left", padx=(0, 12))

        ctk.CTkLabel(ust_ic, text="Fiş Tarihi (ops.):", font=_f(11, "bold"),
                     text_color=RENK["soluk"]).pack(side="left", padx=(0, 4))
        ent_tar = _girdi_kutusu(ust_ic, textvariable=fis_tarihi_var, width=115, height=34, font=_f(12))
        ent_tar.pack(side="left", padx=(0, 12))

        ctk.CTkLabel(ust_ic, textvariable=dosya_lbl_var, font=_f(11),
                     text_color=RENK["soluk"], anchor="e").pack(side="right", fill="x", expand=True)

        # 2) KPI & Denge Kilidi şeridi
        f_kpi = self._kart(pen)
        f_kpi.pack(fill="x", padx=16, pady=(0, 8))
        kpi_ic = ctk.CTkFrame(f_kpi, fg_color="transparent")
        kpi_ic.pack(fill="x", padx=16, pady=6)

        def _mk_kpi(baslik: str, var: tk.StringVar) -> None:
            c = ctk.CTkFrame(kpi_ic, fg_color="transparent")
            c.pack(side="left", padx=(0, 20), pady=2)
            ctk.CTkLabel(c, text=baslik, font=_f(10), text_color=RENK["soluk"]).pack(anchor="w")
            ctk.CTkLabel(c, textvariable=var, font=_f(14, "bold"), text_color=RENK["yazi"]).pack(anchor="w")

        _mk_kpi("Kişi", kpi_kisi_var)
        _mk_kpi("Fiş Satırı", kpi_satir_var)
        _mk_kpi("Toplam Borç", kpi_borc_var)
        _mk_kpi("Toplam Alacak", kpi_alacak_var)
        _mk_kpi("Hazine İnd.", kpi_hazine_var)

        rozet_denge = ctk.CTkFrame(kpi_ic, fg_color=RENK["rozet_bg"], corner_radius=12)
        rozet_denge.pack(side="right", pady=4)
        lbl_denge = ctk.CTkLabel(
            rozet_denge, textvariable=denge_var, font=_f(12, "bold"),
            text_color=RENK["soluk"], padx=14, pady=6,
        )
        lbl_denge.pack()

        # 3) Uyarı şeridi (gerekirse görünür)
        f_uyari = ctk.CTkFrame(pen, fg_color=RENK["uyari_rozet"], corner_radius=6,
                               border_width=1, border_color=RENK["uyari"])
        lbl_uyari = ctk.CTkLabel(
            f_uyari, textvariable=uyari_var, font=_f(11, "bold"),
            text_color=RENK["uyari_yazi"], anchor="w", justify="left", wraplength=1060,
        )
        lbl_uyari.pack(fill="x", padx=12, pady=8)

        # 4) Alt çubuk (tablodan önce pack et ki her yükseklikte görünsün)
        f_alt = self._kart(pen)
        f_alt.pack(side="bottom", fill="x", padx=16, pady=(6, 14))
        alt_ic = ctk.CTkFrame(f_alt, fg_color="transparent")
        alt_ic.pack(fill="x", padx=16, pady=10)

        ctk.CTkSwitch(
            alt_ic,
            text="Sonunda Otomatik Kaydet",
            variable=self.oto_kaydet,
            command=self._oto_kaydet_degisti,
            font=_f(11),
            text_color=RENK["alt_yazi"],
            progress_color=RENK["baslat"],
            fg_color=("#DCE2EC", "#323948"),
        ).pack(side="left", padx=(0, 12))

        _dugme(alt_ic, "Acil Durdur", self._acil_durdur, "tehlike", width=120, height=34, font_weight="bold").pack(
            side="left", padx=(0, 12)
        )

        lbl_kilit = ctk.CTkLabel(
            alt_ic, textvariable=kilit_var, font=_f(11), text_color=RENK["soluk"], anchor="w",
        )
        lbl_kilit.pack(side="left", fill="x", expand=True, padx=(0, 10))

        def _baslat() -> None:
            bordro = durum_veri["bordro"]
            if bordro is None:
                return
            if not bordro.dengeli:
                OzelMesajKutusu.hata(
                    pen,
                    "Denge Kilidi",
                    f"Toplam Borç ({tl(bordro.toplam_borc)} TL) ≠ Toplam Alacak ({tl(bordro.toplam_alacak)} TL).\n"
                    f"Fark: {tl(bordro.fark)} TL. Denge sağlanmadan TOKBYS'e basılamaz.",
                )
                return
            if bordro.eslesmeyenler:
                isimler = "\n".join(f"• {e.ad_soyad} (TC: {e.tc_no or '-'})" for e in bordro.eslesmeyenler)
                OzelMesajKutusu.hata(
                    pen,
                    "Eşleşmeyen Kişi",
                    f"Personel listesinde bulunmayan {len(bordro.eslesmeyenler)} kişi var:\n\n{isimler}\n\n"
                    "Önce 'Personel Listesi' butonundan ekleyin.",
                )
                return
            if self.mesgul:
                OzelMesajKutusu.uyari(pen, "İşlem Devam Ediyor", "Önce çalışan işlemi durdurun.")
                return
            t_str = fis_tarihi_var.get().strip()
            tarih_guncelle = False
            if t_str:
                if not re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", t_str):
                    OzelMesajKutusu.hata(pen, "Hatalı Tarih", f"Fiş tarihi GG.AA.YYYY biçiminde olmalı: {t_str!r}")
                    return
                res_t = self._fis_tarihi_kontrol_et(t_str)
                if res_t is None:
                    return
                tarih_guncelle = res_t
            acik = fis_aciklama_var.get().strip() or bordro.fis_aciklama or "MAAŞ"
            oto = self.oto_kaydet.get()
            oto_sablon = oto and bool(getattr(self.ayar, "oto_sablon_kaydet", False))
            oto_not = (
                "DİKKAT: Otomatik Kaydet AÇIK: fiş doldurulunca kaydedilecek"
                + (" ve örnek şablon kurulduktan sonra FİŞ SİLİNECEK.\n" if oto_sablon else ".\n")
                if oto
                else "Güvenli Test Modu: fiş doldurulacak, KAYDETMEYECEK.\n"
            )
            sag_uyari = (
                "\n\nUYARI: PDF genel toplamlarıyla çapraz doğrulama farkı tespit edildi:\n"
                + "\n".join(f"• {h}" for h in bordro.saglama_hatalari[:4])
                if bordro.saglama_hatalari
                else ""
            )
            if not OzelMesajKutusu.soru(
                pen,
                "Maaş Bordrosu Fişi",
                f"{len(bordro.kisiler)} kişi, {len(bordro.satirlar)} satır\n"
                f"Fiş Açıklaması: {acik}\n"
                f"Toplam Borç = Alacak: {tl(bordro.toplam_borc)} TL\n"
                f"(Hazine hariç: {tl(bordro.hazine_haric_toplam)} TL | Hazine: {tl(bordro.hazine_toplam)} TL)\n\n"
                f"{oto_not}{sag_uyari}\n\n"
                "Fiş İşlemleri ekranındaki YENİ BOŞ Mahsup Fişine yazılsın mı?",
                vurgu="tehlike" if (oto or bordro.saglama_hatalari) else "normal",
            ):
                return
            for s in bordro.satirlar:
                if tree.exists(str(s.sira)):
                    vals = list(tree.item(str(s.sira), "values"))
                    vals[6] = "Sırada"
                    tree.item(str(s.sira), values=vals, tags=())
            self._komut("maas", list(bordro.satirlar), acik, oto, t_str, tarih_guncelle)
            self._maas_buton_guncelle()

        btn_bas = _dugme(alt_ic, "TOKBYS'e Bas", _baslat, "baslat", width=165, height=36)
        btn_bas.pack(side="right")

        # 5) Önizleme Tablosu
        f_tablo = self._kart(pen)
        f_tablo.pack(fill="both", expand=True, padx=16, pady=(0, 4))
        tablo_ic = ctk.CTkFrame(f_tablo, fg_color="transparent")
        tablo_ic.pack(fill="both", expand=True, padx=10, pady=10)
        kols = (
            ("sira", "Sıra", 46, "center"),
            ("hesap", "Hesap No", 125, "center"),
            ("detay", "Detay Kod", 95, "center"),
            ("aciklama", "Açıklama", 320, "w"),
            ("borc", "Borç (TL)", 130, "e"),
            ("alacak", "Alacak (TL)", 130, "e"),
            ("durum", "Durum", 145, "center"),
        )
        tree = ttk.Treeview(tablo_ic, columns=[c[0] for c in kols], show="headings", selectmode="browse")
        for a, b, g, h in kols:
            tree.heading(a, text=b)
            tree.column(a, width=g, anchor=h, stretch=(a == "aciklama"))
        sb = ctk.CTkScrollbar(
            tablo_ic, orientation="vertical", command=tree.yview,
            fg_color=RENK["giris"], button_color=RENK["ikincil"], button_hover_color=RENK["ikincil_koyu"],
            corner_radius=4,
        )
        tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y", padx=(6, 0))
        tree.pack(side="left", fill="both", expand=True)
        for etiket in ("ok", "uyari", "hata", "zebra"):
            renk_cift = RENK.get(etiket)
            if renk_cift:
                tree.tag_configure(etiket, background=_renk_sec(renk_cift))

        def _buton_durumu_yenile() -> None:
            if not pen.winfo_exists():
                return
            bordro = durum_veri["bordro"]
            if bordro is None:
                self._maas_hazir_mi = False
                btn_bas.configure(state="disabled")
                kilit_var.set("Önce bir Maaş Bordrosu PDF dosyası seçin.")
                lbl_kilit.configure(text_color=RENK["soluk"])
                self._butonlari_guncelle()
                return
            if self.mesgul:
                btn_bas.configure(state="disabled")
                kilit_var.set("İşlem devam ediyor...")
                lbl_kilit.configure(text_color=RENK["vurgu_yazi"])
                return
            if not bordro.dengeli:
                self._maas_hazir_mi = False
                btn_bas.configure(state="disabled")
                kilit_var.set(f"KİLİTLİ: Borç ≠ Alacak (Fark: {tl(bordro.fark)} TL)")
                lbl_kilit.configure(text_color=RENK["hata_yazi"])
                self._butonlari_guncelle()
                return
            if bordro.eslesmeyenler:
                self._maas_hazir_mi = False
                btn_bas.configure(state="disabled")
                kilit_var.set(f"KİLİTLİ: {len(bordro.eslesmeyenler)} eşleşmeyen kişi var (Personel Listesi'nden ekleyin).")
                lbl_kilit.configure(text_color=RENK["uyari_yazi"])
                self._butonlari_guncelle()
                return
            self._maas_hazir_mi = True
            btn_bas.configure(state="normal")
            kilit_var.set(f"Hazır: {len(bordro.satirlar)} satır • Hazine hariç {tl(bordro.hazine_haric_toplam)} TL")
            lbl_kilit.configure(text_color=RENK["ok_yazi"])
            self._butonlari_guncelle()

        def _bordro_goster(sonuc: maas_parser.MaasBordroSonucu) -> None:
            if not pen.winfo_exists():
                return
            durum_veri["bordro"] = sonuc
            fis_aciklama_var.set(sonuc.fis_aciklama)
            dosya_lbl_var.set(f"{sonuc.dosya_adi}  •  {sonuc.yil} {sonuc.ay}".strip(" •"))
            kpi_kisi_var.set(str(len(sonuc.kisiler)))
            kpi_satir_var.set(str(len(sonuc.satirlar)))
            kpi_borc_var.set(f"{tl(sonuc.toplam_borc)} TL")
            kpi_alacak_var.set(f"{tl(sonuc.toplam_alacak)} TL")
            kpi_hazine_var.set(f"{tl(sonuc.hazine_toplam)} TL")

            if sonuc.dengeli and not sonuc.eslesmeyenler:
                denge_var.set(f"DENGELİ (Fark: 0,00 TL)")
                rozet_denge.configure(fg_color=RENK["ok_rozet"])
                lbl_denge.configure(text_color=RENK["ok_yazi"])
            elif not sonuc.dengeli:
                denge_var.set(f"DENGESİZ — Fark: {tl(sonuc.fark)} TL")
                rozet_denge.configure(fg_color=RENK["hata"])
                lbl_denge.configure(text_color=RENK["hata_yazi"])
            else:
                denge_var.set(f"{len(sonuc.eslesmeyenler)} Eşleşmeyen Kişi")
                rozet_denge.configure(fg_color=RENK["uyari_rozet"])
                lbl_denge.configure(text_color=RENK["uyari_yazi"])

            if sonuc.uyarilar:
                uyari_var.set("  |  ".join(sonuc.uyarilar[:4]) + (
                    f"  (+{len(sonuc.uyarilar) - 4} uyarı daha)" if len(sonuc.uyarilar) > 4 else ""
                ))
                f_uyari.pack(fill="x", padx=16, pady=(0, 8), before=f_tablo)
            else:
                f_uyari.pack_forget()

            tree.delete(*tree.get_children())
            for i, s in enumerate(sonuc.satirlar):
                dur = "EŞLEŞMEDİ" if s.eslesmedi else ("Hazine İnd." if s.bolum == "C-HAZINE" else "Hazır")
                tag = ("uyari",) if s.eslesmedi else (("zebra",) if i % 2 else ())
                tree.insert(
                    "", "end", iid=str(s.sira),
                    values=(
                        s.sira,
                        s.hesap_no,
                        s.detay_kod or "—",
                        s.aciklama,
                        tl(s.borc) if s.borc > Decimal("0.00") else "",
                        tl(s.alacak) if s.alacak > Decimal("0.00") else "",
                        dur,
                    ),
                    tags=tag,
                )
            _buton_durumu_yenile()

        def _satir_durum_cb(sira: int, metin: str, etiket: str) -> None:
            if not pen.winfo_exists() or not tree.exists(str(sira)):
                return
            vals = list(tree.item(str(sira), "values"))
            vals[6] = metin
            tree.item(str(sira), values=vals, tags=(etiket,) if etiket else ())
            tree.see(str(sira))

        def _sonuc_cb(s) -> None:
            if not pen.winfo_exists():
                return
            if s is not None:
                for iid in tree.get_children():
                    vals = list(tree.item(iid, "values"))
                    if vals[6] == "Sırada":
                        vals[6] = "Yazılmadı"
                        tree.item(iid, values=vals, tags=("uyari" if s.durduruldu else "hata",))
            _buton_durumu_yenile()

        self._maas_yukle_uygula = _bordro_goster
        self._maas_buton_guncelle = _buton_durumu_yenile
        self._maas_durum_cb = _satir_durum_cb
        self._maas_sonuc_cb = _sonuc_cb

        def _kapat_maas() -> None:
            self._maas_durum_cb = None
            self._maas_sonuc_cb = None
            self._maas_hazir_mi = False
            self._maas_pen = None
            self._butonlari_guncelle()
            pen.destroy()

        pen.protocol("WM_DELETE_WINDOW", _kapat_maas)
        _buton_durumu_yenile()

    def _maas_personel_penceresi(self, parent, on_save=None) -> None:
        """maas_personel.json kişi ve grup eşleştirme tablosu düzenleyicisi."""
        pen = ctk.CTkToplevel(parent, fg_color=RENK["zemin"])
        pen.title("Maaş Personel Listesi (maas_personel.json)")
        pen.geometry("760x500")
        pen.minsize(640, 420)
        pen.transient(parent)
        liste = maas_parser.personel_listesi_yukle()

        f_ust = self._kart(pen)
        f_ust.pack(fill="x", padx=14, pady=(12, 6))
        kod_v = tk.StringVar()
        ad_v = tk.StringVar()
        kis_v = tk.StringVar()
        tc_v = tk.StringVar()
        grup_v = tk.StringVar(value="personel")

        g_ic = ctk.CTkFrame(f_ust, fg_color="transparent")
        g_ic.pack(fill="x", padx=10, pady=8)
        for lbl, var, w in (
            ("Kod", kod_v, 72), ("Ad Soyad", ad_v, 180), ("Kısaltma", kis_v, 120), ("TC No", tc_v, 118),
        ):
            c = ctk.CTkFrame(g_ic, fg_color="transparent")
            c.pack(side="left", padx=(0, 8))
            ctk.CTkLabel(c, text=lbl, font=_f(10), text_color=RENK["soluk"]).pack(anchor="w")
            _girdi_kutusu(c, textvariable=var, width=w, height=30, font=_f(11)).pack()
        cg = ctk.CTkFrame(g_ic, fg_color="transparent")
        cg.pack(side="left", padx=(0, 8))
        ctk.CTkLabel(cg, text="Grup", font=_f(10), text_color=RENK["soluk"]).pack(anchor="w")
        ctk.CTkOptionMenu(
            cg, variable=grup_v, values=["baskan", "yonetim", "denetim", "personel"], width=105, height=30,
        ).pack()

        f_tab = self._kart(pen)
        f_tab.pack(fill="both", expand=True, padx=14, pady=4)
        kols = (("kod", "Kod", 80, "center"), ("ad", "Ad Soyad", 220, "w"),
                ("kis", "Kısaltma", 130, "w"), ("tc", "TC Kimlik No", 130, "center"),
                ("grup", "Grup", 95, "center"))
        tree = ttk.Treeview(f_tab, columns=[c[0] for c in kols], show="headings", selectmode="browse")
        for a, b, g, h in kols:
            tree.heading(a, text=b)
            tree.column(a, width=g, anchor=h, stretch=(a == "ad"))
        tree.pack(fill="both", expand=True, padx=8, pady=8)

        def _yenile() -> None:
            tree.delete(*tree.get_children())
            for i, p in enumerate(liste):
                tree.insert("", "end", iid=str(i), values=(p.kod, p.ad_soyad, p.kisaltma, p.tc_no, p.grup))

        def _secildi(_e=None) -> None:
            sel = tree.selection()
            if not sel:
                return
            p = liste[int(sel[0])]
            kod_v.set(p.kod)
            ad_v.set(p.ad_soyad)
            kis_v.set(p.kisaltma)
            tc_v.set(p.tc_no)
            grup_v.set(p.grup)

        def _ekle_guncelle() -> None:
            kod = re.sub(r"\D", "", kod_v.get()).zfill(6) if kod_v.get().strip() else ""
            ad = ad_v.get().strip()
            kis = kis_v.get().strip() or ad
            tc = re.sub(r"\D", "", tc_v.get())
            if not kod or not ad:
                OzelMesajKutusu.uyari(pen, "Eksik Bilgi", "Kod ve Ad Soyad zorunludur.")
                return
            kayit = maas_parser.PersonelKaydi(kod=kod, ad_soyad=ad, kisaltma=kis, tc_no=tc, grup=grup_v.get())
            idx = next((i for i, p in enumerate(liste) if p.kod == kayit.kod or (tc and p.tc_no == tc)), None)
            if idx is not None:
                liste[idx] = kayit
            else:
                liste.append(kayit)
            liste.sort(key=lambda p: p.kod)
            _yenile()

        def _sil() -> None:
            sel = tree.selection()
            if not sel:
                return
            liste.pop(int(sel[0]))
            _yenile()

        def _kaydet() -> None:
            maas_parser.personel_listesi_kaydet(liste)
            if on_save is not None:
                on_save()
            pen.destroy()

        tree.bind("<<TreeviewSelect>>", _secildi)
        f_alt = ctk.CTkFrame(pen, fg_color="transparent")
        f_alt.pack(fill="x", padx=14, pady=(6, 12))
        _dugme(f_alt, "Ekle / Güncelle", _ekle_guncelle, "ikincil", width=130, height=32).pack(side="left", padx=(0, 6))
        _dugme(f_alt, "Seçiliyi Sil", _sil, "uyari_koyu", width=110, height=32).pack(side="left")
        _dugme(f_alt, "Kaydet ve Kapat", _kaydet, "baslat", width=150, height=32).pack(side="right")
        _yenile()

    # ------------------------------------------------------- olay döngüsü
    def _olaylari_isle(self) -> None:
        try:
            while True:
                olay = self.olaylar.get_nowait()
                tur = olay[0]
                if tur == "log":
                    self._log(olay[1])
                elif tur == "baglanti":
                    self.baglanti_yazi.set(str(olay[1]).strip())
                elif tur == "baglam":
                    self.baglam = olay[1]
                elif tur == "isleniyor":
                    k = self._kayit(olay[1])
                    if k:
                        self.ortaklar[k.sira] = OrtakSonucu("ARANIYOR")
                        self._satiri_yenile(k)
                        self.tablo.see(str(k.sira))
                elif tur == "ortak":
                    k = self._kayit(olay[1])
                    if k:
                        sonuc = olay[2]
                        self.ortaklar[k.sira] = sonuc
                        if sonuc.secilen:
                            if not k.ad_soyad:
                                k.ad_soyad = sonuc.secilen.ACIKLAMA
                            if k.ortak_kodu:
                                k.ortak_kodu = sonuc.secilen.KOD
                        self._satiri_yenile(k)
                        self._ozeti_guncelle()
                        self._oturumu_kaydet()
                elif tur == "kod_onizle":
                    if self._kod_onizle_cb is not None:
                        self._kod_onizle_cb(olay[1], olay[2])
                elif tur == "aday_ara_sonuc":
                    if self._aday_ara_cb is not None:
                        self._aday_ara_cb(olay[1], olay[2])
                elif tur == "th_durum":
                    k = self._kayit(olay[1])
                    if k:
                        self.th_durum[k.sira] = (olay[2], olay[3])
                        self._satiri_yenile(k)
                        self.tablo.see(str(k.sira))
                        self._ilerleme_guncelle()
                        self._oturumu_kaydet()
                elif tur == "th_sonuc":
                    self.mesgul = False
                    self._butonlari_guncelle()
                    self.after(20, lambda s=olay[1]: self._th_sonucu_goster(s))
                elif tur == "maas_durum":
                    if self._maas_durum_cb is not None:
                        self._maas_durum_cb(olay[1], olay[2], olay[3])
                elif tur == "maas_sonuc":
                    self.mesgul = False
                    self._butonlari_guncelle()
                    if self._maas_sonuc_cb is not None:
                        self._maas_sonuc_cb(olay[1])
                    self.after(20, lambda s=olay[1]: self._maas_sonucu_goster(s))
                elif tur == "bitti":
                    if olay[1] in ("kod_onizle", "aday_ara"):
                        continue
                    self.mesgul = False
                    self._butonlari_guncelle()
                    if olay[1] == "eslestir":
                        self._eslestirme_ozeti()
                    elif olay[1] == "tarayici_ac":
                        if self.baglam and self.baglanti_yazi.get() == "Fiş ekranı hazır":
                            self._log("Tarayıcı açıldı. Fiş İşlemleri penceresi hazır.")
                        else:
                            self._log("Tarayıcı açıldı. Fiş İşlemleri ekranını açtıktan sonra 'Tarayıcıya Bağlan' veya 'Ortakları Eşleştir' butonuna basın.")
                    elif olay[1] == "baglan":
                        if self.baglam and self.baglanti_yazi.get() == "Fiş ekranı hazır":
                            self._log("Bağlantı tamam. Fiş İşlemleri penceresi hazır.")
                            self._bildirim_goster("Fiş İşlemleri ekranına bağlandı", "basari")
                        else:
                            self._log("Tarayıcıya bağlanıldı. Fiş İşlemleri ekranını açıp tekrar deneyin.")
                            self.after(20, lambda: OzelMesajKutusu.uyari(
                                self,
                                "Fiş İşlemleri Bekleniyor",
                                "Tarayıcıya bağlanıldı ancak açık bir 'Fiş İşlemleri' penceresi bulunamadı.\n\n"
                                "Lütfen tarayıcıda 'Fiş İşlemleri' ekranını açtıktan sonra "
                                "'Tarayıcıya Bağlan' butonuna tekrar basın.",
                            ))
                elif tur == "hata":
                    self.mesgul = False
                    self._butonlari_guncelle()
                    if olay[1] in ("th", "kom", "takip"):
                        self._th_kalanlari_isaretle("hata")
                    elif olay[1] == "maas" and self._maas_sonuc_cb is not None:
                        self._maas_sonuc_cb(None)
                    parent_hata = (
                        self._maas_pen
                        if (olay[1] == "maas" and self._maas_pen is not None and self._maas_pen.winfo_exists())
                        else self
                    )
                    self.after(
                        20,
                        lambda o=olay, ph=parent_hata: self._hata_bildir(
                            "İşlem Başarısız", o[2], baglam=str(o[1]), parent=ph
                        ),
                    )
                elif tur == "guncelleme_mevcut":
                    self.after(20, lambda b=olay[1]: self._guncelleme_sor_ve_baslat(b))
                elif tur == "guncelleme_ilerleme":
                    self._guncelleme_ilerleme_guncelle(olay[1], olay[2])
                elif tur == "guncelleme_bitti":
                    self.after(20, lambda y=olay[1]: self._guncelleme_tamamlandi(y))
                elif tur == "guncelleme_hata":
                    self._guncelleme_indiriliyor = False
                    self._butonlari_guncelle()
                    self._guncelleme_bildirimi_guncelle()
                    self.after(20, lambda m=olay[1]: self._hata_bildir("Güncelleme Başarısız", m, baglam="guncelleme"))
        except queue.Empty:
            pass
        except Exception as e:  # noqa: BLE001
            self.mesgul = False
            self._butonlari_guncelle()
            self._log(f"Olay döngüsü hatası: {e}")
        finally:
            if not self._kapaniyor and self.winfo_exists():
                self._anim_ids["olay"] = self.after(100, self._olaylari_isle)

    def _th_kalanlari_isaretle(self, etiket: str) -> None:
        """Yazılmamış kalanlar 'Sırada' görünmesin."""
        for k in self.kayitlar:
            if self.th_durum.get(k.sira, ("", ""))[0] == "Sırada":
                self.th_durum[k.sira] = ("Yazılmadı", etiket)
                self._satiri_yenile(k)
        self._oturumu_kaydet()

    def _th_sonucu_goster(self, s) -> None:
        self._th_kalanlari_isaretle("uyari" if s.durduruldu else "hata")
        self._ilerleme_guncelle()
        ek = ("\n\nUYARILAR:\n" + "\n".join(f"- {u}" for u in s.uyarilar)) if s.uyarilar else ""
        tum_atlanan = list(self._son_atlanan_kayitlar) + list(getattr(s, "atlananlar", []) or [])
        self._son_atlanan_kayitlar = []
        if tum_atlanan:
            ek += "\n\nHATALI / ATLANAN KAYITLAR:\n" + "\n".join(f"- {a}" for a in tum_atlanan)
        self._log(s.mesaj)
        for u in s.uyarilar:
            self._log(f"UYARI: {u}")
        for a in tum_atlanan:
            self._log(f"ATLANAN: {a}")
        aktif_tip = (self._aktif_islem[0] if self._aktif_islem else (self.mod or "TH")).upper()
        ad = "Takip" if "TAK" in aktif_tip else ("Komisyon" if aktif_tip == "KOM" else "Tahsilat")
        if s.durduruldu:
            OzelMesajKutusu.uyari(self, f"{ad} Durduruldu", s.mesaj + ek)
            return

        if s.yazilan > 0:
            tip, tarih = self._aktif_islem or (self.mod or "TH", "")
            baslik_kod = fis_aciklama_metni(tarih, tip) if tarih else f"{tip}."
            zaman_str = datetime.now().strftime("%d.%m.%Y %H:%M")
            fis_durum = " (Şablon + Fiş Silindi)" if getattr(s, "fis_silindi", False) else ""
            son_bilgi = f"{baslik_kod} ({s.yazilan} Kişi{fis_durum} - {zaman_str})"
            try:
                son_islem_kaydet(son_bilgi)
            except Exception as e:  # noqa: BLE001
                self._log(f"UYARI: Son işlem kaydı yazılamadı: {e}")
            self.son_islem_yazi.set(f"Son İşlem: {son_bilgi}")
            if self.mod == "TH" and tarih and tarih in getattr(self, "gun_havuzu", {}):
                self.gun_havuzu[tarih]["islendi"] = True
                havuz_kaydet(self.gun_havuzu)
                self._havuz_butonu_guncelle()

        if s.uyarilar or tum_atlanan:
            OzelMesajKutusu.uyari(self, f"{ad} Fişi Tamam (Uyarılı)", s.mesaj + ek)
        else:
            self._bildirim_goster(f"{ad} Fişi Tamamlandı ({s.yazilan} kişi)", "ok", sure_ms=4500)

    def _maas_sonucu_goster(self, s) -> None:
        ek = ("\n\nUYARILAR:\n" + "\n".join(f"- {u}" for u in s.uyarilar)) if s.uyarilar else ""
        self._log(s.mesaj)
        for u in s.uyarilar:
            self._log(f"UYARI: {u}")
        parent = self._maas_pen if (self._maas_pen is not None and self._maas_pen.winfo_exists()) else self
        if s.durduruldu:
            OzelMesajKutusu.uyari(parent, "Maaş Bordrosu Durduruldu", s.mesaj + ek)
            return
        if s.yazilan > 0:
            zaman_str = datetime.now().strftime("%d.%m.%Y %H:%M")
            fis_durum = " (Şablon + Fiş Silindi)" if getattr(s, "fis_silindi", False) else ""
            son_bilgi = f"MAAŞ ({s.yazilan} Satır{fis_durum} - {zaman_str})"
            try:
                son_islem_kaydet(son_bilgi)
            except Exception as e:  # noqa: BLE001
                self._log(f"UYARI: Son işlem kaydı yazılamadı: {e}")
            self.son_islem_yazi.set(f"Son İşlem: {son_bilgi}")
        if s.uyarilar:
            OzelMesajKutusu.uyari(parent, "Maaş Bordrosu Tamam (Uyarılı)", s.mesaj + ek)
        else:
            self._bildirim_goster(f"Maaş Bordrosu Tamamlandı ({s.yazilan} satır)", "ok", sure_ms=4500)

    def _eslestirme_ozeti(self) -> None:
        sayac: dict[str, int] = {}
        for k in self.kayitlar:
            if k.atlandi:
                continue
            s = self.ortaklar.get(k.sira)
            d = s.durum if s else "İŞLENMEDİ"
            if d == "ARANIYOR":
                d = "İŞLENMEDİ"
                self.ortaklar.pop(k.sira, None)
                self._satiri_yenile(k)
            sayac[d] = sayac.get(d, 0) + 1
        self._log("Eşleştirme bitti: " + ", ".join(f"{d}: {n}" for d, n in sayac.items()))
        sorunlular = eslesmeyen_kayitlar(self.kayitlar, self.ortaklar)
        if sorunlular:
            self._sorunlular_ustte = True
            self._tablo_sirala_uygula(basa_kaydir=True)
            self._sorunlu_serit_guncelle()
            self._log(f"{len(sorunlular)} eşleşmeyen kayıt tablonun en üstüne alındı.")
            self._bildirim_goster(f"{len(sorunlular)} eşleşmeyen kayıt en üste alındı", "uyari", sure_ms=4200)
        else:
            self._sorunlular_ustte = False
            self._tablo_sirala_uygula(basa_kaydir=True)
            self._sorunlu_serit_guncelle()
            if sayac.get(DURUM_BULUNDU, 0) > 0:
                self._bildirim_goster(f"Tüm ortaklar eşleşti ({sayac[DURUM_BULUNDU]})", "ok", sure_ms=3000)
        self._ozeti_guncelle()
        self._oturumu_kaydet()

    # ----------------------------------------------------- oto-güncelleme
    def _guncelleme_kontrol_baslat(self, manuel: bool = False) -> None:
        self._anim_ids["guncelleme"] = None
        if self._kapaniyor or not self.winfo_exists():
            return

        if manuel:
            self._log(f"Güncellemeler denetleniyor... (Mevcut Sürüm: v{MEVCUT_SURUM})")

        def _kontrol() -> None:
            bilgi, durum = guncelleme_kontrol_detayli(mevcut_surum=MEVCUT_SURUM, api_tercih=manuel)
            if self._kapaniyor:
                return
            if bilgi is not None:
                self.olaylar.put(("guncelleme_mevcut", bilgi))
                self.olaylar.put(("log", f"Yeni sürüm tespit edildi: v{bilgi.surum} (Mevcut: v{MEVCUT_SURUM})"))
            elif durum:
                self.olaylar.put(("log", durum))

        threading.Thread(target=_kontrol, daemon=True).start()

    def _guncelleme_penceresi_ac(self, surum: str) -> None:
        self._guncelleme_penceresi_kapat()
        pen = ctk.CTkToplevel(self, fg_color=RENK["zemin"])
        pen.title("Güncelleme İndiriliyor")
        pen.resizable(False, False)
        pen.transient(self)
        pen.protocol("WM_DELETE_WINDOW", lambda: None)

        kutu = self._kart(pen)
        kutu.pack(fill="both", expand=True, padx=16, pady=16)
        ctk.CTkLabel(kutu, text=f"Yeni Sürüm İndiriliyor (v{surum})", font=_f(15, "bold"),
                     text_color=RENK["yazi"]).pack(anchor="w", padx=18, pady=(14, 4))
        self._guncelleme_yazi_var.set("Bağlanılıyor...")
        ctk.CTkLabel(kutu, textvariable=self._guncelleme_yazi_var, font=_f(12),
                     text_color=RENK["alt_yazi"]).pack(anchor="w", padx=18, pady=(0, 10))
        prog = ctk.CTkProgressBar(
            kutu, width=380, height=10, corner_radius=2,
            progress_color=RENK["vurgu"], fg_color=RENK["giris"],
        )
        prog.set(0)
        prog.pack(fill="x", padx=18, pady=(0, 16))
        self._guncelleme_pen = pen
        self._guncelleme_prog = prog
        pen.after(40, lambda: (_merkez_konumla(pen, self, 440, 155), pen.grab_set()) if pen.winfo_exists() else None)

    def _guncelleme_penceresi_kapat(self) -> None:
        pen = self._guncelleme_pen
        self._guncelleme_pen = None
        self._guncelleme_prog = None
        if pen is not None:
            try:
                if pen.winfo_exists():
                    pen.grab_release()
                    pen.destroy()
            except Exception:
                pass

    def _guncelleme_bildirimi_guncelle(self) -> None:
        if self.hazir_guncelleme_yolu is not None:
            self.btn_guncelle.configure(
                text="🔄 Güncelleme Hazır — Yeniden Başlat",
                fg_color=RENK["baslat"],
                hover_color=RENK["baslat_koyu"],
                border_color=("#16A34A", "#3A8261"),
                text_color=RENK["buton_yazi"],
                state="normal" if not self.mesgul else "disabled",
            )
            if not self.btn_guncelle.winfo_manager():
                self.btn_guncelle.pack(side="right", padx=(0, 8))
        elif self._guncelleme_indiriliyor:
            self.btn_guncelle.configure(
                text="⏳ Güncelleme İndiriliyor...",
                fg_color=RENK["vurgu"],
                hover_color=RENK["vurgu_koyu"],
                border_color=RENK["vurgu_koyu"],
                text_color=RENK["buton_yazi"],
                state="disabled",
            )
            if not self.btn_guncelle.winfo_manager():
                self.btn_guncelle.pack(side="right", padx=(0, 8))
        elif self.bekleyen_guncelleme is not None:
            self.btn_guncelle.configure(
                text=f"⬆ Yeni Sürüm (v{self.bekleyen_guncelleme.surum}) Mevcut",
                fg_color=("#1D4ED8", "#2D5A3E"),
                hover_color=("#1E40AF", "#234831"),
                border_color=("#1E40AF", "#3A8261"),
                text_color=RENK["buton_yazi"],
                state="normal" if not self.mesgul else "disabled",
            )
            if not self.btn_guncelle.winfo_manager():
                self.btn_guncelle.pack(side="right", padx=(0, 8))
        else:
            if self.btn_guncelle.winfo_manager():
                self.btn_guncelle.pack_forget()

    def _bekleyen_guncelleme_ac(self) -> None:
        if self._guncelleme_indiriliyor:
            return
        if self.hazir_guncelleme_yolu is not None:
            if self.mesgul:
                OzelMesajKutusu.uyari(self, "İşlem Devam Ediyor", "Önce çalışan işlemi durdurun.")
                return
            self._guncellemeyi_kur_ve_cik(yeniden_baslat=True)
            return
        if self.bekleyen_guncelleme is not None:
            self._guncelleme_sor_ve_baslat(self.bekleyen_guncelleme)

    def _guncelleme_sor_ve_baslat(self, bilgi: GuncellemeBilgisi) -> None:
        if self._kapaniyor or self._guncelleme_indiriliyor or not self.winfo_exists():
            return
        self.bekleyen_guncelleme = bilgi
        ek = f"\n\nYenilikler:\n{bilgi.notlar}" if bilgi.notlar else ""
        onay = OzelMesajKutusu.soru(
            self,
            "Güncelleme Mevcut",
            f"Yeni sürüm (v{bilgi.surum}) mevcut. Güncelleme arka planda indirilsin mi?\n\n"
            f"Mevcut Sürüm: v{MEVCUT_SURUM}{ek}",
            vurgu="ana",
        )
        if not onay:
            self._guncelleme_bildirimi_guncelle()
            return

        self._guncelleme_indiriliyor = True
        self._butonlari_guncelle()
        self._guncelleme_bildirimi_guncelle()
        self._log(f"Yeni sürüm (v{bilgi.surum}) arka planda indiriliyor...")

        def _indir_isi() -> None:
            son_yuzde = [-1]

            def _ilerle(indirilen: int, toplam: int) -> None:
                if self._kapaniyor:
                    return
                yuzde = int((indirilen * 100) / toplam) if toplam > 0 else -1
                if yuzde != son_yuzde[0] or indirilen == toplam:
                    son_yuzde[0] = yuzde
                    self.olaylar.put(("guncelleme_ilerleme", indirilen, toplam))

            try:
                yeni_yol = guncelleme_indir(bilgi, ilerleme_cb=_ilerle)
                if not self._kapaniyor:
                    self.olaylar.put(("guncelleme_bitti", yeni_yol))
            except Exception as e:  # noqa: BLE001
                if not self._kapaniyor:
                    self.olaylar.put(("guncelleme_hata", str(e)))

        threading.Thread(target=_indir_isi, daemon=True).start()

    def _guncelleme_ilerleme_guncelle(self, indirilen: int, toplam: int) -> None:
        if not self._guncelleme_indiriliyor:
            return
        if toplam > 0:
            yuzde = int(max(0.0, min(1.0, indirilen / toplam)) * 100)
            self.btn_guncelle.configure(text=f"⏳ Güncelleme İndiriliyor... %{yuzde}")
        else:
            kb = indirilen / 1024
            self.btn_guncelle.configure(text=f"⏳ İndiriliyor... {kb:.0f} KB")

    def _guncellemeyi_tetikle(self, yeni_yol: Path, yeniden_baslat: bool) -> None:
        if getattr(sys, "frozen", False):
            hedef_exe = Path(sys.executable).resolve()
            zip_sil = (yeni_yol.parent / "guncelleme_paketi.zip") if yeni_yol.is_dir() else None
            bat = guncelleme_bat_olustur(hedef_exe, yeni_yol, zip_yolu=zip_sil, yeniden_baslat=yeniden_baslat)
            bat_calistir(bat)

    def _guncellemeyi_kur_ve_cik(self, yeniden_baslat: bool = True) -> None:
        yeni_yol = self.hazir_guncelleme_yolu
        if yeni_yol is None:
            return
        if getattr(sys, "frozen", False):
            self._guncellemeyi_tetikle(yeni_yol, yeniden_baslat=yeniden_baslat)
            self._kapaniyor = True
            self._anim_iptal()
            self._oturumu_kaydet()
            self.isci.durdur.set()
            self.isci.gonder("cikis")
            self.isci.join(timeout=2)
            try:
                self.quit()
            except Exception:
                pass
            try:
                self.destroy()
            except Exception:
                pass
            sys.exit(0)
        else:
            OzelMesajKutusu.bilgi(
                self,
                "Güncelleme Hazır",
                "Güncelleme indirildi ve geçici klasöre açıldı.\n"
                "Otomatik kurulum ve yeniden başlatma yalnızca paketlenmiş (.exe) sürümde çalışır.",
            )

    def _guncelleme_tamamlandi(self, yeni_yol: Path) -> None:
        self._guncelleme_indiriliyor = False
        self.hazir_guncelleme_yolu = yeni_yol
        self._butonlari_guncelle()
        self._guncelleme_bildirimi_guncelle()
        self._log("Güncelleme indirildi ve kurulum için hazırlandı.")
        if OzelMesajKutusu.soru(
            self,
            "Güncelleme Hazır",
            "Güncelleme indirildi ve hazırlandı. Uygulamayı şimdi yeniden başlatmak ister misiniz?\n\n"
            "(Hayır derseniz siz kapatıp açtığınızda otomatik kurulacaktır.)",
            vurgu="baslat",
        ):
            self._guncellemeyi_kur_ve_cik(yeniden_baslat=True)

    def _kapat(self) -> None:
        if self.mesgul and not OzelMesajKutusu.soru(
            self, "Çıkış", "Devam eden işlem var. Yine de çıkılsın mı?", vurgu="tehlike"
        ):
            return
        self._kapaniyor = True
        try:
            self.grab_release()
        except Exception:
            pass
        self._anim_iptal()
        self._oturumu_kaydet()
        if self.hazir_guncelleme_yolu is not None and getattr(sys, "frozen", False):
            self._guncellemeyi_tetikle(self.hazir_guncelleme_yolu, yeniden_baslat=False)
        self.isci.durdur.set()
        self.isci.gonder("cikis")
        self.after(300, self.destroy)


if __name__ == "__main__":
    Uygulama().mainloop()

"""
Halkbank PKOPI021 (Kooperatif Üyeleri Anapara Hareketleri Listesi) rapor okuyucu.

Ayrıca Komisyon (KOM) girişleri için Excel / CSV / manuel liste okuyucuları içerir.

Kullanım (terminal testi):
    py parser.py "<rapor>.txt"

Tüm para hesapları Decimal ile yapılır; float kullanılmaz.
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

# ---------------------------------------------------------------------------
# Veri yapıları
# ---------------------------------------------------------------------------

@dataclass
class Kayit:
    sira: int
    islem_tarihi: str            # "05.10.2026" (fiş açıklaması)
    uye_must_no: str             # "05061606" (orijinal, sıfırlı) - komisyon/kod girişinde boş olabilir
    ad_soyad: str                # ekstreden alınan, sonek temizlenmiş tam ad
    kp_no: str                   # "0181-KP011785" (bilgi amaçlı, Ortak No DEĞİL)
    tutar: Decimal               # TAHSİLAT TUTARI (komisyonda komisyon tutarı)
    txn: str = ""                # KPGK / KPKO / KPAK / KOM
    kisa_ad: str = ""            # rapordaki 3. sütun (kesik ad) - çapraz kontrol için
    kullandirim: Decimal = Decimal("0.00")
    ortak_kodu: str = ""         # komisyonda kağıttan girilen ortak kodu (ör. "000031")
    atlandi: bool = False        # tahsilat 0.00 ise True -> fişe girmez
    atlama_nedeni: str = ""
    uyari: str = ""
    kaynak_satir: int = 0        # dosyadaki satır numarası (hata ayıklama)
    anapara: Decimal = Decimal("0.00")
    faiz: Decimal = Decimal("0.00")
    guclendirme: Decimal = Decimal("0.00")
    guclendirme_kalemleri: list[Decimal] = field(default_factory=list)


@dataclass
class RaporSonucu:
    kayitlar: list[Kayit]
    sube_toplami_tahsilat: Decimal | None = None
    sube_toplami_kullandirim: Decimal | None = None
    hesaplanan_tahsilat: Decimal = Decimal("0.00")
    hesaplanan_kullandirim: Decimal = Decimal("0.00")
    sagl_tamam: bool = False
    uyarilar: list[str] = field(default_factory=list)
    kodlama: str = ""
    gun_toplamlari: dict[str, Decimal] = field(default_factory=dict)

    @property
    def islenecekler(self) -> list[Kayit]:
        return [k for k in self.kayitlar if not k.atlandi]

    @property
    def atlananlar(self) -> list[Kayit]:
        return [k for k in self.kayitlar if k.atlandi]


# ---------------------------------------------------------------------------
# Yardımcılar
# ---------------------------------------------------------------------------

SIFIR = Decimal("0.00")
KURUS = Decimal("0.01")

SATIR_RE = re.compile(
    r"^(?P<tarih>\d{4}-\d{2}-\d{2})\s+"
    r"(?P<must>\d{5,10})\s+"
    r"(?P<kisa>.*?)\s*"
    r"(?P<kp>\d{3,5}-KP\d+)\s+"
    r"(?P<kul>[\d,]+\.\d{2})\s+"
    r"(?P<tah>[\d,]+\.\d{2})\s+"
    r"(?P<txn>[A-Z]{3,5})\b\s*"
    r"(?P<ekstre>.*?)\s*$"
)
TARIH_BASI_RE = re.compile(r"^\s*\d{4}-\d{2}-\d{2}\s")
TARIHLI_TOPLAM_RE = re.compile(
    r"^\s*\d{4}-\d{2}-\d{2}\s+(?:TAR[İI]HL[İI]|GENEL|G[ÜU]NL[ÜU]K)\s+TOPLAM\b",
    re.IGNORECASE,
)
EKSTRE_RE = re.compile(r"^(?P<sube>\d{2,5})\s+(?P<kp>KP\d+)\s+(?P<must>\d+)\s*(?P<ad>.*)$")
SUBE_TOPLAMI_RE = re.compile(
    r"[ŞS]UBE\s+TOPLAMI\s*:\s*(?P<kul>[\d,]+\.\d{2})\s+(?P<tah>[\d,]+\.\d{2})"
    r"(?:\s+(?P<net>[\d,]+\.\d{2}))?(?:\s+(?P<yon>\S+))?",
    re.IGNORECASE,
)

EKSTRE_GENISLIK = 40           # Halkbank ekstre açıklaması alan genişliği
KOOP = "KOOPERATIF"

_TR_ASCII = str.maketrans({"İ": "I", "Ş": "S", "Ğ": "G", "Ü": "U", "Ö": "O", "Ç": "C",
                           "Â": "A", "Î": "I", "Û": "U"})


def tr_upper(metin: str) -> str:
    """Türkçe kurallarına uygun büyük harf (i->İ, ı->I)."""
    return metin.replace("i", "İ").replace("ı", "I").upper()


def normalize_ad(metin: str) -> str:
    """Karşılaştırma için isim normalizasyonu: büyük harf, Türkçe->ASCII, harf/rakam dışı temizlik."""
    s = tr_upper(metin or "").translate(_TR_ASCII)
    s = re.sub(r"[^A-Z0-9 ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def isim_uyumlu(rapor_adi: str, sistem_adi: str) -> bool:
    """
    Rapordaki ad ile TOKBYS açıklamasının aynı kişiyi gösterip göstermediği.
    Kesik isimler için 'biri diğerinin başlangıcı' kabul edilir.
    """
    a, b = normalize_ad(rapor_adi), normalize_ad(sistem_adi)
    if not a or not b:
        return False
    if a == b or b.startswith(a) or a.startswith(b):
        return True
    if f" {a} " in f" {b} ":
        return True
    ta, tb = a.split(), b.split()
    if len(ta) >= 2:
        if all(t in tb for t in ta[:-1]) and any(x.startswith(ta[-1]) for x in tb):
            return True
    return False


def rapor_tutar(metin: str) -> Decimal:
    """Halkbank biçimi '1,060,000.00' -> Decimal('1060000.00')."""
    return Decimal(metin.replace(",", "")).quantize(KURUS)


def tutar_coz(metin) -> Decimal:
    """
    Serbest tutar biçimini çözer: '1.234,56' / '1,234.56' / '1234,5' / '1234' / Excel sayısı.
    """
    if metin is None:
        raise ValueError("Tutar boş")
    if isinstance(metin, Decimal):
        return metin.quantize(KURUS)
    if isinstance(metin, (int, float)):
        return Decimal(str(metin)).quantize(KURUS)
    s = str(metin).strip().replace("TL", "").replace("₺", "").replace(" ", "")
    if not s:
        raise ValueError("Tutar boş")
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):          # 1.234,56
            s = s.replace(".", "").replace(",", ".")
        else:                                     # 1,234.56
            s = s.replace(",", "")
    elif "," in s:
        tam, _, ond = s.rpartition(",")
        s = f"{tam.replace(',', '')}.{ond}" if len(ond) <= 2 else s.replace(",", "")
    elif "." in s:
        tam, _, ond = s.rpartition(".")
        s = f"{tam.replace('.', '')}.{ond}" if len(ond) <= 2 else s.replace(".", "")
    try:
        return Decimal(s).quantize(KURUS)
    except InvalidOperation as e:
        raise ValueError(f"Tutar çözülemedi: {metin!r}") from e


def tl(tutar: Decimal | None) -> str:
    """Türkçe para biçimi: 1.089.644,63"""
    if tutar is None:
        return "-"
    return f"{tutar:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def tarih_cevir(iso: str) -> str:
    """'2026-09-07' -> '07.09.2026'"""
    y, a, g = iso.split("-")
    return f"{g}.{a}.{y}"


def ortak_kodu_normalize(kod) -> str:
    """'31' / '0031' / '000031' -> '000031' (TOKBYS ortak KOD biçimi, 6 hane)."""
    if isinstance(kod, float):
        ham = str(kod).split(".")[0]
    else:
        metin = str(kod).strip()
        ham = metin.split(".")[0] if re.fullmatch(r"\d+\.0+", metin) else metin
    s = re.sub(r"\D", "", ham)
    if not s:
        raise ValueError(f"Ortak kodu geçersiz: {kod!r}")
    return s.zfill(6)


def sonek_temizle(ad: str, tam_genislik: bool, ek_formatli: bool) -> tuple[str, bool]:
    """
    Ekstre adının sonundaki kesik 'KOOPERATİF' ekini siler.
    - 2+ harfli ön ekler (KO, KOO, KOOP ... KOOPERATIF) daima silinir.
    - Tek harf 'K' yalnızca alan tam genişlikte kesilmişse ve ek eklenen formatta ('181 ...') ise silinir.
    Gerçek kesik soyadlar (ör. 'HÜSEYİN FERHAT KA') korunur.
    """
    parcalar = ad.split()
    if len(parcalar) < 2:
        return ad, False
    son = normalize_ad(parcalar[-1])
    if (len(son) >= 2 and KOOP.startswith(son)) or (son == "K" and tam_genislik and ek_formatli):
        return " ".join(parcalar[:-1]), True
    return ad, False


def dosya_oku(yol: str | Path) -> tuple[str, str]:
    ham = Path(yol).read_bytes()
    for kod in ("utf-8-sig", "cp1254"):
        try:
            return ham.decode(kod), kod
        except UnicodeDecodeError:
            continue
    return ham.decode("cp1254", errors="replace"), "cp1254(replace)"


# ---------------------------------------------------------------------------
# Halkbank PKOPI021 okuyucu
# ---------------------------------------------------------------------------

def oku_halkbank_txt(yol: str | Path) -> RaporSonucu:
    metin, kodlama = dosya_oku(yol)
    metin = metin.replace("\x0c", "\n")
    sonuc = RaporSonucu(kayitlar=[], kodlama=kodlama)
    sube_tah: list[Decimal] = []
    sube_kul: list[Decimal] = []
    bozuk_satir = False

    for no, satir in enumerate(metin.splitlines(), start=1):
        satir = satir.rstrip()
        if not satir.strip():
            continue

        m_top = SUBE_TOPLAMI_RE.search(satir)
        if m_top:
            sube_kul.append(rapor_tutar(m_top["kul"]))
            sube_tah.append(rapor_tutar(m_top["tah"]))
            continue

        if TARIHLI_TOPLAM_RE.match(satir):
            m_gt = re.match(r"^\s*(\d{4}-\d{2}-\d{2})\b.*?([\d,]+\.\d{2})\s*$", satir)
            if m_gt:
                try:
                    t_gt = tarih_cevir(m_gt.group(1))
                    sonuc.gun_toplamlari[t_gt] = rapor_tutar(m_gt.group(2))
                except Exception:
                    pass
            continue  # "2026-10-31 TARIHLI TOPLAM : 0.00" gibi gün sonu özet satırları

        if not TARIH_BASI_RE.match(satir):
            continue  # başlık, SAYFA, ayırıcı vb.

        m = SATIR_RE.match(satir.strip())
        if not m:
            bozuk_satir = True
            sonuc.uyarilar.append(f"Satır {no} ayrıştırılamadı: {satir.strip()[:90]}")
            continue

        kayit = _kayit_olustur(m, no, len(sonuc.kayitlar) + 1)
        sonuc.kayitlar.append(kayit)

    # --- Sağlama ---
    sonuc.hesaplanan_tahsilat = sum((k.tutar for k in sonuc.kayitlar), SIFIR)
    sonuc.hesaplanan_kullandirim = sum((k.kullandirim for k in sonuc.kayitlar), SIFIR)
    if sube_tah:
        sonuc.sube_toplami_tahsilat = sum(sube_tah, SIFIR)
        sonuc.sube_toplami_kullandirim = sum(sube_kul, SIFIR)
        if len(sube_tah) > 1:
            sonuc.uyarilar.append(f"{len(sube_tah)} adet ŞUBE TOPLAMI satırı bulundu; toplamları alındı.")
    else:
        sonuc.uyarilar.append("ŞUBE TOPLAMI satırı bulunamadı!")

    tah_ok = sonuc.sube_toplami_tahsilat == sonuc.hesaplanan_tahsilat
    kul_ok = sonuc.sube_toplami_kullandirim == sonuc.hesaplanan_kullandirim
    if sonuc.sube_toplami_tahsilat is not None and not tah_ok:
        sonuc.uyarilar.append(
            f"TAHSİLAT farkı: satırlar {tl(sonuc.hesaplanan_tahsilat)} ≠ şube toplamı "
            f"{tl(sonuc.sube_toplami_tahsilat)}")
    if sonuc.sube_toplami_kullandirim is not None and not kul_ok:
        sonuc.uyarilar.append(
            f"KULLANDIRIM farkı: satırlar {tl(sonuc.hesaplanan_kullandirim)} ≠ şube toplamı "
            f"{tl(sonuc.sube_toplami_kullandirim)}")
    if not sonuc.kayitlar:
        sonuc.uyarilar.append("Hiç veri satırı bulunamadı.")

    sonuc.sagl_tamam = bool(sonuc.kayitlar) and tah_ok and kul_ok and not bozuk_satir \
        and sonuc.sube_toplami_tahsilat is not None
    return sonuc


def rapor_birlestir(eski: RaporSonucu | None, yeni: RaporSonucu) -> RaporSonucu:
    """
    İki RaporSonucu nesnesini birleştirir:
    - Yeni rapordaki satırların sıra numaraları eski kayıtların devamı olarak ayarlanır.
    - Şube toplamları ve hesaplanan toplamlar toplanır.
    - Sağlama durumu (sagl_tamam) her iki rapor da tutarlıysa True olur.
    - Uyarılar ve kodlama birleştirilir.
    """
    if eski is None or not eski.kayitlar:
        return yeni

    baslangic_sira = max((k.sira for k in eski.kayitlar), default=0)
    yeni_kayitlar: list[Kayit] = []
    for i, k in enumerate(yeni.kayitlar, start=baslangic_sira + 1):
        yk = Kayit(
            sira=i,
            islem_tarihi=k.islem_tarihi,
            uye_must_no=k.uye_must_no,
            ad_soyad=k.ad_soyad,
            kp_no=k.kp_no,
            tutar=k.tutar,
            txn=k.txn,
            kisa_ad=getattr(k, "kisa_ad", ""),
            kullandirim=k.kullandirim,
            ortak_kodu=k.ortak_kodu,
            atlandi=k.atlandi,
            atlama_nedeni=k.atlama_nedeni,
            uyari=k.uyari,
            kaynak_satir=k.kaynak_satir,
        )
        yeni_kayitlar.append(yk)

    birlesik_kayitlar = list(eski.kayitlar) + yeni_kayitlar

    sube_tah = (eski.sube_toplami_tahsilat or SIFIR) + (yeni.sube_toplami_tahsilat or SIFIR)
    sube_kul = (eski.sube_toplami_kullandirim or SIFIR) + (yeni.sube_toplami_kullandirim or SIFIR)
    hesap_tah = sum((k.tutar for k in birlesik_kayitlar), SIFIR)
    hesap_kul = sum((k.kullandirim for k in birlesik_kayitlar), SIFIR)
    sagl_tamam = bool(eski.sagl_tamam and yeni.sagl_tamam and sube_tah == hesap_tah and sube_kul == hesap_kul)
    uyarilar = list(eski.uyarilar) + list(yeni.uyarilar)
    kodlama = f"{eski.kodlama}, {yeni.kodlama}" if eski.kodlama != yeni.kodlama else eski.kodlama

    return RaporSonucu(
        kayitlar=birlesik_kayitlar,
        sube_toplami_tahsilat=sube_tah,
        sube_toplami_kullandirim=sube_kul,
        hesaplanan_tahsilat=hesap_tah,
        hesaplanan_kullandirim=hesap_kul,
        sagl_tamam=sagl_tamam,
        uyarilar=uyarilar,
        kodlama=kodlama,
    )


def rapor_gun_filtrele(sonuc: RaporSonucu, secili_tarihler: set[str] | list[str] | tuple[str, ...]) -> RaporSonucu:
    """
    Çok günlü bir Halkbank RaporSonucu nesnesinden yalnızca seçilen günlere ait satırları süzer,
    sıra numaralarını 1..N yeniler ve toplamları seçili günlere göre yeniden hesaplar.
    """
    secili = {t.strip() for t in secili_tarihler if t and t.strip()}
    mevcut_gunler = {k.islem_tarihi for k in sonuc.kayitlar if k.islem_tarihi}
    if not secili or secili == mevcut_gunler:
        return sonuc

    suzulmus: list[Kayit] = []
    for i, k in enumerate(sonuc.kayitlar):
        if k.islem_tarihi not in secili:
            continue
        suzulmus.append(
            Kayit(
                sira=len(suzulmus) + 1,
                islem_tarihi=k.islem_tarihi,
                uye_must_no=k.uye_must_no,
                ad_soyad=k.ad_soyad,
                kp_no=k.kp_no,
                tutar=k.tutar,
                txn=k.txn,
                kisa_ad=getattr(k, "kisa_ad", ""),
                kullandirim=k.kullandirim,
                ortak_kodu=k.ortak_kodu,
                atlandi=k.atlandi,
                atlama_nedeni=k.atlama_nedeni,
                uyari=k.uyari,
                kaynak_satir=k.kaynak_satir,
            )
        )

    hesap_tah = sum((k.tutar for k in suzulmus), SIFIR)
    hesap_kul = sum((k.kullandirim for k in suzulmus), SIFIR)
    gun_top = {t: v for t, v in (sonuc.gun_toplamlari or {}).items() if t in secili and v > SIFIR}
    if gun_top and set(gun_top.keys()) == secili:
        sube_tah = sum(gun_top.values(), SIFIR)
        sube_kul = hesap_kul
        sagl_tamam = bool(suzulmus) and (sube_tah == hesap_tah)
    else:
        sube_tah = hesap_tah
        sube_kul = hesap_kul
        sagl_tamam = bool(suzulmus)

    uyarilar = []
    if not suzulmus:
        uyarilar.append("Seçilen günlerde işlenecek kayıt bulunamadı.")
    elif gun_top and set(gun_top.keys()) == secili and sube_tah != hesap_tah:
        uyarilar.append(f"TAHSİLAT farkı: satırlar {tl(hesap_tah)} ≠ gün toplamı {tl(sube_tah)}")

    return RaporSonucu(
        kayitlar=suzulmus,
        sube_toplami_tahsilat=sube_tah,
        sube_toplami_kullandirim=sube_kul,
        hesaplanan_tahsilat=hesap_tah,
        hesaplanan_kullandirim=hesap_kul,
        sagl_tamam=sagl_tamam,
        uyarilar=uyarilar,
        kodlama=sonuc.kodlama,
        gun_toplamlari=gun_top,
    )


def _kayit_olustur(m: re.Match, satir_no: int, sira: int) -> Kayit:
    must = m["must"]
    kp_no = m["kp"]
    kisa = m["kisa"].strip()
    tahsilat = rapor_tutar(m["tah"])
    kullandirim = rapor_tutar(m["kul"])
    ekstre = m["ekstre"]
    uyarilar: list[str] = []

    ad = ""
    me = EKSTRE_RE.match(ekstre)
    if me:
        if me["kp"] != kp_no.split("-", 1)[1]:
            uyarilar.append(f"Ekstre KP no ({me['kp']}) farklı")
        if int(me["must"]) != int(must):
            uyarilar.append(f"Ekstre müşteri no ({me['must']}) farklı")
        ad = re.sub(r"\s+", " ", me["ad"]).strip()
        ad, _ = sonek_temizle(ad,
                              tam_genislik=len(ekstre) >= EKSTRE_GENISLIK,
                              ek_formatli=not me["sube"].startswith("0"))
    else:
        uyarilar.append("Ekstre açıklaması çözülemedi")

    atlandi = tahsilat == SIFIR
    if not ad or not normalize_ad(ad).startswith(normalize_ad(kisa)):
        if atlandi or not ad:
            ad = kisa            # KPAK gibi satırlarda ekstrede isim yoktur
        else:
            uyarilar.append(f"Ad, rapordaki kısa adla ({kisa}) başlamıyor")

    return Kayit(
        sira=sira,
        islem_tarihi=tarih_cevir(m["tarih"]),
        uye_must_no=must,
        ad_soyad=ad,
        kp_no=kp_no,
        tutar=tahsilat,
        txn=m["txn"],
        kisa_ad=kisa,
        kullandirim=kullandirim,
        atlandi=atlandi,
        atlama_nedeni="Atlandı (0.00 TL)" if atlandi else "",
        uyari="; ".join(uyarilar),
        kaynak_satir=satir_no,
    )


# ---------------------------------------------------------------------------
# Komisyon (KOM) okuyucuları
#   Format A: Ortak Kodu + Tutar          (kağıttan hızlı giriş)
#   Format B: Müşteri No + Ad Soyad + Tutar
# ---------------------------------------------------------------------------

def _komisyon_kaydi(sira: int, *, tutar, ortak_kodu: str = "", must: str = "", ad: str = "",
                    tarih: str = "", satir_no: int = 0) -> Kayit:
    t = tutar_coz(tutar)
    if ortak_kodu and not must:
        rakam = re.sub(r"\D", "", str(ortak_kodu).split(".")[0] if isinstance(ortak_kodu, float) else str(ortak_kodu))
        if len(rakam) >= 7:
            must, ortak_kodu = rakam, ""
    return Kayit(
        sira=sira,
        islem_tarihi=tarih,
        uye_must_no=must,
        ad_soyad=tr_upper(ad.strip()) if ad else "",
        kp_no="",
        tutar=t,
        txn="KOM",
        ortak_kodu=ortak_kodu_normalize(ortak_kodu) if ortak_kodu else "",
        atlandi=t == SIFIR,
        atlama_nedeni="Atlandı (0.00 TL)" if t == SIFIR else "",
        kaynak_satir=satir_no,
    )


_BIRLESIK_ONEKLER = {
    "TARIH",
    "KOM",
    "TAKIP_AP", "TAKIP_GUC", "TAKIP_FAIZ",
    "TKTH_AP", "TKTH_GUC", "TKTH_FAIZ",
}


def _tarih_komut_normalize(ham: str) -> str:
    """'26.11.2026' / '26/11/2026' / '2026-11-26' -> doğrulanmış 'GG.AA.YYYY'."""
    s = (ham or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        s = tarih_cevir(s)
    else:
        s = s.replace("/", "-") if False else s.replace("/", ".")
    if not re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", s):
        raise ValueError(f"Tarih GG.AA.YYYY biçiminde olmalı: {ham!r}")
    datetime.strptime(s, "%d.%m.%Y")
    return s


def tarih_komutlarini_coz(metin: str) -> tuple[str | None, list[str]]:
    """
    Toplu yapıştır metnindeki TARIH;GG.AA.YYYY (veya TARİH;GG.AA.YYYY) satırlarını bulur.
    Dönüş: (en_kucuk_tarih | None, bulunan_tum_tarihler).
    """
    bulunan: list[str] = []
    for no, satir in enumerate((metin or "").splitlines(), start=1):
        s = satir.strip()
        if not s or s.startswith("#"):
            continue
        parcalar = [a.strip() for a in re.split(r"[;\t|]", s)]
        if not parcalar or _onek_normalize(parcalar[0]) != "TARIH":
            continue
        if len(parcalar) != 2:
            raise ValueError(f"Satır {no}: TARIH komutu 'TARIH;GG.AA.YYYY' biçiminde olmalı -> {s!r}")
        try:
            t_norm = _tarih_komut_normalize(parcalar[1])
        except ValueError as e:
            raise ValueError(f"Satır {no}: Geçersiz TARIH komutu ({e}) -> {s!r}") from e
        bulunan.append(t_norm)
    if not bulunan:
        return None, []
    return en_kucuk_tarih_sec(bulunan), bulunan


def _onek_normalize(onek: str) -> str:
    """Satır önekini Türkçe harf duyarsız standart biçime çevirir ('TAKİP_FAİZ' -> 'TAKIP_FAIZ')."""
    s = tr_upper((onek or "").strip()).translate(_TR_ASCII)
    return re.sub(r"\s+", "_", s)


def birlesik_format_var_mi(metin: str) -> bool:
    """Metinde KOM / TAKIP_AP / TAKIP_GUC / TAKIP_FAIZ / TKTH_AP / TKTH_GUC / TKTH_FAIZ önekli satır var mı kontrol eder."""
    for satir in (metin or "").splitlines():
        s = satir.strip()
        if not s or s.startswith("#"):
            continue
        ilk = re.split(r"[;\t|]", s, maxsplit=1)[0].strip()
        if _onek_normalize(ilk) in _BIRLESIK_ONEKLER:
            return True
    return False


def oku_birlesik_liste(metin: str, tarih: str = "") -> list[Kayit]:
    """
    Birleşik toplu yapıştır okuyucusu (strict Decimal, float kullanılmaz).
    Desteklenen satır formatları:
      - KOM;8HaneliKod;AD SOYAD;Tutar   (veya 3 alan: KOM;Kod;Tutar)
      - TAKIP_AP;8HaneliKod;AD SOYAD;KP_Kodu;Tutar
      - TAKIP_GUC;8HaneliKod;AD SOYAD;KP_Kodu;Tutar
      - TAKIP_FAIZ;8HaneliKod;AD SOYAD;KP_Kodu;Tutar
      - TKTH_AP;8HaneliKod;AD SOYAD;Tutar
      - TKTH_GUC;8HaneliKod;AD SOYAD;Tutar
      - TKTH_FAIZ;8HaneliKod;AD SOYAD;Tutar
      - Geriye dönük eski KOM satırları (Kod;Ad;Tutar | Kod:Tutar | Kod Tutar)
    Gruplama:
      - TAKIP satırları (8HaneliKod, KP_Kodu) anahtarıyla gruplanır; birden fazla TAKIP_FAIZ toplanır.
      - TKTH satırları 8HaneliKod anahtarıyla gruplanır; AP, GUC ve FAIZ eşleştirilir.
      - Birden fazla TAKIP_GUC / TKTH_GUC satırı tek tek guclendirme_kalemleri listesinde korunur.
    """
    ogeler: list[tuple[str, object]] = []   # ("kayit", Kayit) | ("grup", anahtar)
    gruplar: dict[tuple, dict] = {}
    komut_tarihleri: list[str] = []

    for no, satir in enumerate((metin or "").splitlines(), start=1):
        s = satir.strip()
        if not s or s.startswith("#"):
            continue
        parcalar = [a.strip() for a in re.split(r"[;\t|]", s)]
        onek = _onek_normalize(parcalar[0]) if parcalar else ""

        try:
            if onek == "TARIH":
                if len(parcalar) != 2:
                    raise ValueError("TARIH komutu 'TARIH;GG.AA.YYYY' biçiminde olmalı")
                komut_tarihleri.append(_tarih_komut_normalize(parcalar[1]))
                continue

            if onek == "KOM":
                if len(parcalar) == 4:
                    ham_kod, ad, ham_tutar = parcalar[1], parcalar[2], parcalar[3]
                elif len(parcalar) == 3:
                    ham_kod, ad, ham_tutar = parcalar[1], "", parcalar[2]
                else:
                    raise ValueError("KOM satırı 4 alan (KOM;Kod;Ad Soyad;Tutar) olmalı")
                rakam = re.sub(r"\D", "", ham_kod)
                if not rakam:
                    raise ValueError(f"Kod geçersiz: {ham_kod!r}")
                t = tutar_coz(ham_tutar)
                if t < SIFIR:
                    raise ValueError(f"Tutar negatif olamaz: {ham_tutar!r}")
                if len(rakam) >= 7:
                    k = _komisyon_kaydi(0, must=rakam, ad=ad, tutar=t, tarih=tarih, satir_no=no)
                else:
                    k = _komisyon_kaydi(0, ortak_kodu=rakam, ad=ad, tutar=t, tarih=tarih, satir_no=no)
                ogeler.append(("kayit", k))

            elif onek in ("TAKIP_AP", "TAKIP_GUC", "TAKIP_FAIZ"):
                if len(parcalar) != 5:
                    raise ValueError(f"{onek} satırı 5 alan ({onek};8HaneliKod;AD SOYAD;KP_Kodu;Tutar) olmalı")
                must = re.sub(r"\D", "", parcalar[1])
                if not must:
                    raise ValueError(f"Müşteri/grup kodu geçersiz: {parcalar[1]!r}")
                ad = tr_upper(parcalar[2].strip())
                kp = tr_upper(parcalar[3].strip())
                if not kp:
                    raise ValueError("KP_Kodu boş olamaz")
                t = tutar_coz(parcalar[4])
                if t < SIFIR:
                    raise ValueError(f"Tutar negatif olamaz: {parcalar[4]!r}")
                anahtar = ("TAKIP", must.lstrip("0") or "0", kp)
                g = gruplar.get(anahtar)
                if g is None:
                    g = {
                        "txn": "TAKIP",
                        "must": must,
                        "ad": ad,
                        "kp": kp,
                        "anapara": SIFIR,
                        "guclendirme": SIFIR,
                        "guclendirme_kalemleri": [],
                        "faiz": SIFIR,
                        "satir_no": no,
                    }
                    gruplar[anahtar] = g
                    ogeler.append(("grup", anahtar))
                else:
                    if not g["ad"] and ad:
                        g["ad"] = ad
                if onek == "TAKIP_AP":
                    g["anapara"] = (g["anapara"] + t).quantize(KURUS)
                elif onek == "TAKIP_GUC":
                    if t > SIFIR:
                        g["guclendirme_kalemleri"].append(t.quantize(KURUS))
                        g["guclendirme"] = (g["guclendirme"] + t).quantize(KURUS)
                else:
                    g["faiz"] = (g["faiz"] + t).quantize(KURUS)

            elif onek in ("TKTH_AP", "TKTH_GUC", "TKTH_FAIZ"):
                if len(parcalar) != 4:
                    raise ValueError(f"{onek} satırı 4 alan ({onek};8HaneliKod;AD SOYAD;Tutar) olmalı")
                must = re.sub(r"\D", "", parcalar[1])
                if not must:
                    raise ValueError(f"Müşteri/grup kodu geçersiz: {parcalar[1]!r}")
                ad = tr_upper(parcalar[2].strip())
                t = tutar_coz(parcalar[3])
                if t < SIFIR:
                    raise ValueError(f"Tutar negatif olamaz: {parcalar[3]!r}")
                anahtar = ("TKTH", must.lstrip("0") or "0")
                g = gruplar.get(anahtar)
                if g is None:
                    g = {
                        "txn": "TKTH",
                        "must": must,
                        "ad": ad,
                        "kp": "",
                        "anapara": SIFIR,
                        "guclendirme": SIFIR,
                        "guclendirme_kalemleri": [],
                        "faiz": SIFIR,
                        "satir_no": no,
                    }
                    gruplar[anahtar] = g
                    ogeler.append(("grup", anahtar))
                else:
                    if not g["ad"] and ad:
                        g["ad"] = ad
                if onek == "TKTH_AP":
                    g["anapara"] = (g["anapara"] + t).quantize(KURUS)
                elif onek == "TKTH_GUC":
                    if t > SIFIR:
                        g["guclendirme_kalemleri"].append(t.quantize(KURUS))
                        g["guclendirme"] = (g["guclendirme"] + t).quantize(KURUS)
                else:
                    g["faiz"] = (g["faiz"] + t).quantize(KURUS)

            else:
                # Geriye dönük eski KOM satırı (Kod;Ad;Tutar | Kod:Tutar | Kod Tutar)
                if any(sep in s for sep in (";", ":", "\t", "|", "=")):
                    alanlar = [a.strip() for a in re.split(r"[;:\t|=]", s) if a.strip() != ""]
                else:
                    p_bos = s.split()
                    if len(p_bos) == 2:
                        alanlar = p_bos
                    elif len(p_bos) >= 3:
                        alanlar = [p_bos[0], " ".join(p_bos[1:-1]), p_bos[-1]]
                    else:
                        alanlar = p_bos
                if len(alanlar) == 2:
                    k = _komisyon_kaydi(0, ortak_kodu=alanlar[0], tutar=alanlar[1], tarih=tarih, satir_no=no)
                elif len(alanlar) == 3:
                    k = _komisyon_kaydi(
                        0, must=re.sub(r"\D", "", alanlar[0]), ad=alanlar[1],
                        tutar=alanlar[2], tarih=tarih, satir_no=no,
                    )
                else:
                    raise ValueError(
                        "2/3 alan (eski KOM) veya KOM;/TAKIP_AP;/TAKIP_GUC;/TAKIP_FAIZ;/TKTH_AP;/TKTH_GUC;/TKTH_FAIZ; formatı olmalı"
                    )
                if k.tutar < SIFIR:
                    raise ValueError(f"Tutar negatif olamaz: {k.tutar}")
                ogeler.append(("kayit", k))
        except ValueError as e:
            raise ValueError(f"Satır {no}: {e} -> {s!r}") from e

    etkin_tarih = en_kucuk_tarih_sec(komut_tarihleri) if komut_tarihleri else tarih
    sonuc: list[Kayit] = []
    for tur, veri in ogeler:
        if tur == "kayit":
            k = veri  # type: ignore[assignment]
            k.sira = len(sonuc) + 1
            if komut_tarihleri:
                k.islem_tarihi = etkin_tarih
            sonuc.append(k)
        else:
            g = gruplar[veri]  # type: ignore[index]
            ap = g["anapara"].quantize(KURUS)
            guc = g["guclendirme"].quantize(KURUS)
            fz = g["faiz"].quantize(KURUS)
            toplam = (ap + guc + fz).quantize(KURUS)
            atlandi = toplam == SIFIR
            sonuc.append(Kayit(
                sira=len(sonuc) + 1,
                islem_tarihi=etkin_tarih,
                uye_must_no=g["must"],
                ad_soyad=g["ad"],
                kp_no=g["kp"],
                tutar=toplam,
                txn=g["txn"],
                atlandi=atlandi,
                atlama_nedeni="Atlandı (0.00 TL)" if atlandi else "",
                kaynak_satir=g["satir_no"],
                anapara=ap,
                faiz=fz,
                guclendirme=guc,
                guclendirme_kalemleri=list(g["guclendirme_kalemleri"]),
            ))
    return sonuc


def oku_manuel_liste(metin: str, tarih: str = "") -> list[Kayit]:
    """
    Her satır bir kayıt. Ayırıcı: ':', ';', TAB, '|', '=' veya boşluk.
      2 alan  -> Ortak Kodu (veya Müşteri No) : Tutar    (ör. "007133:96,87", "31;1.250,00" veya "31 1250")
      3 alan  -> Müşteri No ; Ad Soyad ; Tutar           (ör. "05061606;ERDAL ALP;500")
    Birleşik format önekleri (KOM;, TAKIP_AP;, TAKIP_GUC;, TAKIP_FAIZ;, TKTH_AP;, TKTH_GUC;, TKTH_FAIZ;) algılanırsa
    oku_birlesik_liste() çağrılır.
    Boş satırlar ve '#' ile başlayan satırlar yok sayılır.
    """
    if birlesik_format_var_mi(metin):
        return oku_birlesik_liste(metin, tarih)
    kayitlar: list[Kayit] = []
    for no, satir in enumerate(metin.splitlines(), start=1):
        s = satir.strip()
        if not s or s.startswith("#"):
            continue
        if any(sep in s for sep in (";", ":", "\t", "|", "=")):
            alanlar = [a.strip() for a in re.split(r"[;:\t|=]", s) if a.strip() != ""]
        else:
            parcalar = s.split()
            if len(parcalar) == 2:
                alanlar = parcalar
            elif len(parcalar) >= 3:
                alanlar = [parcalar[0], " ".join(parcalar[1:-1]), parcalar[-1]]
            else:
                alanlar = parcalar
        try:
            if len(alanlar) == 2:
                kayitlar.append(_komisyon_kaydi(len(kayitlar) + 1, ortak_kodu=alanlar[0],
                                                tutar=alanlar[1], tarih=tarih, satir_no=no))
            elif len(alanlar) == 3:
                kayitlar.append(_komisyon_kaydi(len(kayitlar) + 1, must=re.sub(r"\D", "", alanlar[0]),
                                                ad=alanlar[1], tutar=alanlar[2], tarih=tarih,
                                                satir_no=no))
            else:
                raise ValueError("2 alan (Ortak Kodu;Tutar) veya 3 alan (Müşteri No;Ad Soyad;Tutar) olmalı")
        except ValueError as e:
            raise ValueError(f"Satır {no}: {e} -> {s!r}") from e
    return kayitlar


_BASLIK_ESLEME = {
    "ortak": ("ORTAK KODU", "ORTAK KOD", "ORTAK NO", "ORTAK", "KOD"),
    "must": ("MUSTERI NO", "MUST NO", "UYE MUST", "UYE NO", "OZLUK", "GRUP", "MUSTERI"),
    "ad": ("AD SOYAD", "ADI SOYADI", "ADSOYAD", "ISIM", "UNVAN", "AD"),
    "tutar": ("TUTAR", "KOMISYON", "MIKTAR"),
    "tarih": ("TARIH",),
}


def _baslik_bul(satir) -> dict[str, int] | None:
    bulunan: dict[str, int] = {}
    for i, hucre in enumerate(satir):
        if hucre is None:
            continue
        h = normalize_ad(str(hucre))
        for alan, anahtarlar in _BASLIK_ESLEME.items():
            if alan in bulunan:
                continue
            if any(h == a or h.startswith(a + " ") or (len(a) > 3 and a in h) for a in anahtarlar):
                bulunan[alan] = i
                break
    if "tutar" in bulunan and ("ortak" in bulunan or "must" in bulunan):
        return bulunan
    return None


def oku_komisyon_excel(yol: str | Path, tarih: str = "") -> list[Kayit]:
    """
    Excel (.xlsx/.xlsm) veya CSV komisyon listesi.
    İlk 10 satırda başlık aranır (Ortak Kodu / Müşteri No / Ad Soyad / Tutar / Tarih).
    Başlık yoksa: 2 dolu sütun -> Ortak Kodu, Tutar ; 3 dolu sütun -> Müşteri No, Ad Soyad, Tutar.
    """
    yol = Path(yol)
    if yol.suffix.lower() in (".csv", ".txt"):
        metin, _ = dosya_oku(yol)
        satirlar = [re.split(r"[;\t|]", s) for s in metin.splitlines()]
    else:
        from openpyxl import load_workbook
        wb = load_workbook(yol, read_only=True, data_only=True)
        satirlar = [list(r) for r in wb.active.iter_rows(values_only=True)]
        wb.close()

    baslik, bas_idx = None, -1
    for i, s in enumerate(satirlar[:10]):
        baslik = _baslik_bul(s)
        if baslik:
            bas_idx = i
            break

    kayitlar: list[Kayit] = []
    for no, s in enumerate(satirlar[bas_idx + 1:], start=bas_idx + 2):
        dolu = [h for h in s if h is not None and str(h).strip() != ""]
        if not dolu:
            continue
        try:
            if baslik:
                al = lambda k: s[baslik[k]] if k in baslik and baslik[k] < len(s) else None  # noqa: E731
                tutar, ortak, must, ad = al("tutar"), al("ortak"), al("must"), al("ad")
                tr = al("tarih")
                tr_str = tr.strftime("%d.%m.%Y") if hasattr(tr, "strftime") else (str(tr).strip() if tr else tarih)
                if tutar is None or str(tutar).strip() == "":
                    continue
                if ortak not in (None, ""):
                    kayitlar.append(_komisyon_kaydi(len(kayitlar) + 1, ortak_kodu=str(ortak), tutar=tutar,
                                                    ad=str(ad or ""), tarih=tr_str, satir_no=no))
                else:
                    kayitlar.append(_komisyon_kaydi(len(kayitlar) + 1,
                                                    must=re.sub(r"\D", "", str(must).split(".")[0]),
                                                    ad=str(ad or ""), tutar=tutar, tarih=tr_str, satir_no=no))
            elif len(dolu) == 2:
                kayitlar.append(_komisyon_kaydi(len(kayitlar) + 1, ortak_kodu=str(dolu[0]), tutar=dolu[1],
                                                tarih=tarih, satir_no=no))
            elif len(dolu) == 3:
                kayitlar.append(_komisyon_kaydi(len(kayitlar) + 1,
                                                must=re.sub(r"\D", "", str(dolu[0]).split(".")[0]),
                                                ad=str(dolu[1]), tutar=dolu[2], tarih=tarih, satir_no=no))
            else:
                raise ValueError("Sütun düzeni tanınmadı")
        except ValueError as e:
            raise ValueError(f"Satır {no}: {e}") from e
    return kayitlar


def komisyon_yuksek_tutarli_kayitlar(kayitlar: list[Kayit], limit: float | Decimal | str = 1000.0) -> list[Kayit]:
    """
    Sadece Komisyon (KOM) kayıtları arasından belirlenen eşik değerin (varsayılan 1.000 TL)
    üzerindeki satırları döndürür. limit <= 0 ise kontrol devre dışıdır (boş liste döner).
    Tahsilat (TH) kayıtları veya atlanmış satırlar bu kontrole girmez.
    """
    try:
        esik = Decimal(str(limit).replace(",", "."))
    except (InvalidOperation, ValueError, TypeError):
        esik = Decimal("1000.00")
    if esik <= Decimal("0.00"):
        return []
    return [k for k in kayitlar if not k.atlandi and k.tutar > esik]


def _uye_anahtari(k: Kayit) -> str:
    """Ortak veya müşteri numarasını baştaki sıfırlardan arındırarak tekil anahtar üretir."""
    if k.ortak_kodu:
        rakam = re.sub(r"\D", "", k.ortak_kodu).lstrip("0") or "0"
        return f"KOD:{rakam}"
    if k.uye_must_no:
        rakam = re.sub(r"\D", "", k.uye_must_no).lstrip("0") or "0"
        return f"MUST:{rakam}"
    if k.ad_soyad:
        return f"AD:{normalize_ad(k.ad_soyad)}"
    return f"SIRA:{k.sira}"


def en_kucuk_tarih_sec(tarihler: list[str] | set[str] | tuple[str, ...]) -> str:
    """
    Tarih listesinden en küçük gün/tarih değerini kronolojik olarak seçer (GG.AA.YYYY formatında).
    Farklı günlerdeki (ör. 30.10, 31.10, 01.11 gibi) kayıtlar tek fişe girilirken
    kronolojik olarak en eski tarih (ör. 30.10.2026) seçilir.
    Tek gün varsa mevcut normal tarih davranışı korunur.
    """
    gecerli = [t.strip() for t in tarihler if t and re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", t.strip())]
    if not gecerli:
        return next((t.strip() for t in tarihler if t and t.strip()), "")
    if len(gecerli) == 1:
        return gecerli[0]
    return min(gecerli, key=lambda t: (int(t.split(".")[2]), int(t.split(".")[1]), int(t.split(".")[0])))


def coklu_dekont_grupla(kayitlar: list[Kayit]) -> dict[str, list[Kayit]]:
    """Kayıtları işlem tarihlerine göre gruplar."""
    gruplar: dict[str, list[Kayit]] = {}
    for k in kayitlar:
        tarih = k.islem_tarihi or ""
        gruplar.setdefault(tarih, []).append(k)
    return gruplar


def coklu_dekont_tespit_et(kayitlar: list[Kayit]) -> dict[str, list[Kayit]]:
    """
    Aynı işlem gününde aynı üyeye ait birden fazla dekont/satır içeren kayıtları gruplar.
    Sadece birden fazla kaydı olan üyelerin listesini döndürür.
    """
    uye_harita: dict[tuple[str, str], list[Kayit]] = {}
    for k in kayitlar:
        if k.atlandi:
            continue
        anahtar = (k.islem_tarihi or "", _uye_anahtari(k))
        uye_harita.setdefault(anahtar, []).append(k)
    return {f"{t}:{u}": liste for (t, u), liste in uye_harita.items() if len(liste) > 1}


def ayni_uye_coklu_dekont_sayisi(kayitlar: list[Kayit]) -> int:
    """Aynı günde birden fazla dekontu olan toplam satır sayısını döndürür."""
    coklu = coklu_dekont_tespit_et(kayitlar)
    return sum(len(liste) for liste in coklu.values())


def coklu_dekont_birlestir(kayitlar: list[Kayit]) -> list[Kayit]:
    """
    Aynı işlem gününde aynı üyeye ait birden fazla dekont satırını tek satırda birleştirir:
    - Tutarlar ve kullandırım değerleri toplanır.
    - KP numaraları birleştirilir.
    - Sıra numaraları yeniden 1..N olarak düzenlenir.
    Tekil olan kayıtlar olduğu gibi korunur.
    """
    gruplar: dict[tuple[str, str], list[Kayit]] = {}
    sirali_anahtarlar: list[tuple[str, str]] = []

    for k in kayitlar:
        if k.atlandi:
            continue
        anahtar = (k.islem_tarihi or "", _uye_anahtari(k))
        if anahtar not in gruplar:
            gruplar[anahtar] = []
            sirali_anahtarlar.append(anahtar)
        gruplar[anahtar].append(k)

    birlestirilmis: list[Kayit] = []
    for sira_no, anahtar in enumerate(sirali_anahtarlar, start=1):
        liste = gruplar[anahtar]
        ilk = liste[0]
        if len(liste) == 1:
            yeni = Kayit(
                sira=sira_no,
                islem_tarihi=ilk.islem_tarihi,
                uye_must_no=ilk.uye_must_no,
                ad_soyad=ilk.ad_soyad,
                kp_no=ilk.kp_no,
                tutar=ilk.tutar,
                txn=ilk.txn,
                kisa_ad=ilk.kisa_ad,
                kullandirim=ilk.kullandirim,
                ortak_kodu=ilk.ortak_kodu,
                atlandi=ilk.atlandi,
                atlama_nedeni=ilk.atlama_nedeni,
                uyari=ilk.uyari,
                kaynak_satir=ilk.kaynak_satir,
            )
            birlestirilmis.append(yeni)
        else:
            toplam_tutar = sum((k.tutar for k in liste), SIFIR)
            toplam_kul = sum((k.kullandirim for k in liste), SIFIR)
            kp_ler = [k.kp_no for k in liste if k.kp_no]
            kp_birlesik = " + ".join(dict.fromkeys(kp_ler))
            ad = next((k.ad_soyad for k in liste if k.ad_soyad), ilk.ad_soyad)
            ortak_kod = next((k.ortak_kodu for k in liste if k.ortak_kodu), ilk.ortak_kodu)
            must_no = next((k.uye_must_no for k in liste if k.uye_must_no), ilk.uye_must_no)

            yeni = Kayit(
                sira=sira_no,
                islem_tarihi=ilk.islem_tarihi,
                uye_must_no=must_no,
                ad_soyad=ad,
                kp_no=kp_birlesik,
                tutar=toplam_tutar,
                txn=ilk.txn or "ÇOKLU",
                kisa_ad=ilk.kisa_ad,
                kullandirim=toplam_kul,
                ortak_kodu=ortak_kod,
                atlandi=False,
                atlama_nedeni="",
                uyari=f"Çoklu dekont birleştirildi ({len(liste)} adet)",
                kaynak_satir=ilk.kaynak_satir,
            )
            birlestirilmis.append(yeni)

    atlananlar = [k for k in kayitlar if k.atlandi]
    for k in atlananlar:
        birlestirilmis.append(k)

    return birlestirilmis


# ---------------------------------------------------------------------------
# Terminal testi
# ---------------------------------------------------------------------------

def _yazdir(sonuc: RaporSonucu, yol: str) -> None:
    print(f"Dosya     : {Path(yol).name}")
    print(f"Kodlama   : {sonuc.kodlama}")
    print("-" * 132)
    print(f"{'Sıra':>4}  {'Tarih':<10}  {'Müşteri No':<10}  {'Ad Soyad':<30}  {'KP No':<14}  "
          f"{'Tutar':>14}  {'TXN':<4}  Not")
    print("-" * 132)
    for k in sonuc.kayitlar:
        notlar = [n for n in (k.atlama_nedeni, k.uyari) if n]
        print(f"{k.sira:>4}  {k.islem_tarihi:<10}  {k.uye_must_no:<10}  {k.ad_soyad[:30]:<30}  "
              f"{k.kp_no:<14}  {tl(k.tutar):>14}  {k.txn:<4}  {' | '.join(notlar)}")
    print("-" * 132)

    dagilim: dict[str, int] = {}
    for k in sonuc.kayitlar:
        dagilim[k.txn] = dagilim.get(k.txn, 0) + 1
    tarihler = sorted({k.islem_tarihi for k in sonuc.kayitlar})
    isl = sonuc.islenecekler
    print(f"Toplam satır          : {len(sonuc.kayitlar)}  ({', '.join(f'{t}: {n}' for t, n in sorted(dagilim.items()))})")
    print(f"İşlenecek (TH)        : {len(isl)}   Atlanan (0.00 TL): {len(sonuc.atlananlar)}")
    print(f"İşlem tarih(ler)i     : {', '.join(tarihler)}")
    print(f"Satır tahsilat toplamı: {tl(sonuc.hesaplanan_tahsilat):>16}")
    print(f"ŞUBE TOPLAMI tahsilat : {tl(sonuc.sube_toplami_tahsilat):>16}")
    print(f"Satır kullandırım top.: {tl(sonuc.hesaplanan_kullandirim):>16}")
    print(f"ŞUBE TOPLAMI kullandır: {tl(sonuc.sube_toplami_kullandirim):>16}")
    print(f"İşlenecek TH toplamı  : {tl(sum((k.tutar for k in isl), SIFIR)):>16}")
    for u in sonuc.uyarilar:
        print(f"UYARI: {u}")
    uyarili = [k for k in sonuc.kayitlar if k.uyari]
    if uyarili:
        print(f"Satır uyarısı olan kayıt sayısı: {len(uyarili)}")
    print("=" * 132)
    print("SAĞLAMA: TAMAM ✔ (kuruşu kuruşuna)" if sonuc.sagl_tamam else "SAĞLAMA: HATA ✘")


def main(argv: list[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if len(argv) < 2:
        adaylar = sorted(Path(__file__).parent.glob("*.txt"))
        if not adaylar:
            print("Kullanım: py parser.py <PKOPI021 rapor.txt>")
            return 2
        argv = [argv[0], str(adaylar[0])]
    yol = argv[1]
    sonuc = oku_halkbank_txt(yol)
    _yazdir(sonuc, yol)
    return 0 if sonuc.sagl_tamam else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))


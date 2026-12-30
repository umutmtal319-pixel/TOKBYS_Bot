"""
Maaş Bordrosu (PDF) ayrıştırıcı, kişi eşleştirici ve TOKBYS Mahsup Fişi satır üreticisi.

- Tüm parasal hesaplamalar kesinlikle `decimal.Decimal` ile yapılır (`float` kullanılmaz).
- Dijital PDF dosyalarını öncelikle `pdfplumber` (koordinat bazlı + satıra bölünmüş sayı
  birleştirme), yedek olarak `pypdf` (`layout` / düz metin) ile okur.
- Kişi ve grup eşleştirme tablosu `maas_personel.json` dosyasında saklanır (düzenlenebilir).
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

from ayarlar import _uygulama_dizini
from parser import normalize_ad, tl, tr_upper

# ---------------------------------------------------------------------------
# Sabitler ve Varsayılan Kişi Tablosu
# ---------------------------------------------------------------------------

SIFIR = Decimal("0.00")
KURUS = Decimal("0.01")

GRUP_ETIKETLERI = {
    "baskan": "Başkan",
    "yonetim": "Yönetim Kurulu",
    "denetim": "Denetim Kurulu",
    "personel": "Personel",
}

GRUP_NET_HESAPLARI = {
    "baskan": "335.01.001.001",
    "yonetim": "335.01.001.004",
    "denetim": "335.01.002",
    "personel": "335.01.003",
}

AYLAR = (
    "OCAK",
    "ŞUBAT",
    "MART",
    "NİSAN",
    "MAYIS",
    "HAZİRAN",
    "TEMMUZ",
    "AĞUSTOS",
    "EYLÜL",
    "EKİM",
    "KASIM",
    "ARALIK",
)

_AY_NORM_MAP = {normalize_ad(a): a for a in AYLAR}

MAAS_PERSONEL_DOSYASI = _uygulama_dizini() / "maas_personel.json"


@dataclass
class PersonelKaydi:
    kod: str
    ad_soyad: str
    kisaltma: str
    tc_no: str
    grup: str  # "baskan" | "yonetim" | "denetim" | "personel"

    def __post_init__(self) -> None:
        self.kod = re.sub(r"\D", "", str(self.kod or "")).zfill(6) if str(self.kod or "").strip() else ""
        self.ad_soyad = re.sub(r"\s+", " ", str(self.ad_soyad or "")).strip()
        self.kisaltma = re.sub(r"\s+", " ", str(self.kisaltma or "")).strip()
        self.tc_no = re.sub(r"\D", "", str(self.tc_no or ""))
        g = normalize_ad(str(self.grup or "personel")).lower()
        self.grup = g if g in GRUP_ETIKETLERI else "personel"


VARSAYILAN_PERSONEL: list[PersonelKaydi] = [
    PersonelKaydi("000001", "ABUZER ASLANTÜRK", "A.ASLANTÜRK", "13858376630", "baskan"),
    PersonelKaydi("000002", "AHMET TAŞ", "A.TAŞ", "23212067272", "yonetim"),
    PersonelKaydi("000003", "ŞEVKET ÇALĞAN", "Ş.ÇALĞAN", "15052339480", "yonetim"),
    PersonelKaydi("000004", "MAHMUT YÜCEL", "M.YÜCEL", "19333199244", "yonetim"),
    PersonelKaydi("000005", "NEDİM BOYNUKARA", "N.BOYNUKARA", "39349812784", "yonetim"),
    PersonelKaydi("000006", "ZİYA DURANAY", "Z.DURANAY", "14383365014", "denetim"),
    PersonelKaydi("000007", "TURABİ BAYIR", "T. BAYIR", "12610421670", "denetim"),
    PersonelKaydi("000008", "VEDAT ÇALĞAN", "V.ÇALĞAN", "14935343316", "personel"),
    PersonelKaydi("000009", "ŞAHİN YETKİNER", "Ş.YETKİNER", "16198298914", "personel"),
    PersonelKaydi("000010", "MEDİHA SEVİNÇ DOĞAN", "M.S.DOĞAN", "24094038886", "personel"),
    PersonelKaydi("000011", "MEHMET KARBA", "M.KARBA", "15904308336", "personel"),
    PersonelKaydi("000012", "ABUZER GAZİ AĞDAĞ", "A.G.AĞDAĞ", "21826113408", "personel"),
    PersonelKaydi("000013", "AYSEL ELİTAŞ", "A.ELİTAŞ", "20878144194", "personel"),
]


def _varsayilan_kopya() -> list[PersonelKaydi]:
    return [PersonelKaydi(**asdict(p)) for p in VARSAYILAN_PERSONEL]


def personel_listesi_kaydet(liste: list[PersonelKaydi], yol: Path | None = None) -> None:
    hedef = MAAS_PERSONEL_DOSYASI if yol is None else Path(yol)
    hedef.parent.mkdir(parents=True, exist_ok=True)
    veri = [asdict(p) for p in liste]
    hedef.write_text(json.dumps(veri, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def personel_listesi_yukle(yol: Path | None = None) -> list[PersonelKaydi]:
    hedef = MAAS_PERSONEL_DOSYASI if yol is None else Path(yol)
    if not hedef.exists():
        varsayilan = _varsayilan_kopya()
        try:
            personel_listesi_kaydet(varsayilan, hedef)
        except OSError:
            pass
        return varsayilan
    try:
        ham = json.loads(hedef.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _varsayilan_kopya()
    if not isinstance(ham, list):
        return _varsayilan_kopya()
    sonuc: list[PersonelKaydi] = []
    for oge in ham:
        if not isinstance(oge, dict):
            continue
        kod = str(oge.get("kod") or "").strip()
        ad = str(oge.get("ad_soyad") or "").strip()
        kisaltma = str(oge.get("kisaltma") or ad).strip()
        tc = str(oge.get("tc_no") or "").strip()
        grup = str(oge.get("grup") or "personel").strip()
        if not (kod or ad or tc):
            continue
        sonuc.append(PersonelKaydi(kod=kod, ad_soyad=ad, kisaltma=kisaltma, tc_no=tc, grup=grup))
    return sonuc or _varsayilan_kopya()


def personel_eslestir(
    tc_no: str,
    ad_soyad: str,
    liste: list[PersonelKaydi],
) -> PersonelKaydi | None:
    """Önce TC Kimlik No ile, bulunamazsa normalize edilmiş Ad Soyad ile eşleştirir."""
    temiz_tc = re.sub(r"\D", "", tc_no or "")
    if temiz_tc:
        for p in liste:
            if p.tc_no and p.tc_no == temiz_tc:
                return p
    norm_ad = normalize_ad(ad_soyad or "")
    if norm_ad:
        for p in liste:
            if normalize_ad(p.ad_soyad) == norm_ad:
                return p
    return None


def _kisaltma_uret(ad_soyad: str) -> str:
    parcalar = [p for p in tr_upper(ad_soyad or "").split() if p]
    if len(parcalar) >= 2:
        return ".".join(p[0] for p in parcalar[:-1]) + "." + parcalar[-1]
    return parcalar[0] if parcalar else "-"


# ---------------------------------------------------------------------------
# Veri Yapıları
# ---------------------------------------------------------------------------

@dataclass
class BordroKisi:
    sira_no: int
    ad_soyad: str
    tc_no: str
    toplam_kazanc: Decimal
    net_odenen: Decimal
    gelir_v_ode: Decimal
    damga_v_ode: Decimal
    sgk_isv_kes: Decimal
    sgk_isci_kes: Decimal
    issiz_isv: Decimal
    issiz_isci: Decimal
    hazine_ind: Decimal
    ozel_kes: Decimal = SIFIR
    otm_bes: Decimal = SIFIR
    personel: PersonelKaydi | None = None

    @property
    def eslesti(self) -> bool:
        return self.personel is not None

    @property
    def kod(self) -> str:
        return self.personel.kod if self.personel else ""

    @property
    def kisaltma(self) -> str:
        return self.personel.kisaltma if self.personel else _kisaltma_uret(self.ad_soyad)

    @property
    def grup(self) -> str:
        return self.personel.grup if self.personel else ""


@dataclass
class BordroToplamlari:
    toplam_kazanc: Decimal | None = None
    net_odeme: Decimal | None = None
    odenecek_gelir_vergisi: Decimal | None = None
    odenecek_damga_vergisi: Decimal | None = None
    isci_sgk_prim: Decimal | None = None
    isveren_sgk_prim: Decimal | None = None
    isci_issizlik: Decimal | None = None
    isveren_issizlik: Decimal | None = None
    hazine_indirimi: Decimal | None = None
    toplam_listelenen: int | None = None


@dataclass
class MaasFisSatiri:
    sira: int
    hesap_no: str
    detay_kod: str
    aciklama: str
    borc: Decimal
    alacak: Decimal
    kisi_adi: str = ""
    grup: str = ""
    bolum: str = ""
    eslesmedi: bool = False


@dataclass
class MaasBordroSonucu:
    dosya_adi: str
    yil: str
    ay: str
    fis_aciklama: str
    kisiler: list[BordroKisi]
    pdf_toplamlari: BordroToplamlari
    satirlar: list[MaasFisSatiri]
    eslesmeyenler: list[BordroKisi] = field(default_factory=list)
    uyarilar: list[str] = field(default_factory=list)
    saglama_hatalari: list[str] = field(default_factory=list)
    toplam_borc: Decimal = SIFIR
    toplam_alacak: Decimal = SIFIR
    hazine_toplam: Decimal = SIFIR
    hazine_haric_toplam: Decimal = SIFIR

    @property
    def fark(self) -> Decimal:
        return (self.toplam_borc - self.toplam_alacak).quantize(KURUS)

    @property
    def dengeli(self) -> bool:
        return self.toplam_borc > SIFIR and self.fark == SIFIR

    @property
    def basima_hazir(self) -> bool:
        return self.dengeli and not self.eslesmeyenler and bool(self.satirlar)


# ---------------------------------------------------------------------------
# Yardımcı Çözümleyiciler
# ---------------------------------------------------------------------------

_PARA_RE = re.compile(r"^\d{1,3}(?:\.\d{3})*,\d{2}$|^\d+,\d{2}$")
_PARA_YARIM_RE = re.compile(r"^\d{1,3}(?:\.\d{3})*,\d?$|^\d+,\d?$")
_TC_RE = re.compile(r"(?<!\d)(\d{11})(?!\d)")
_TARIH_RE = re.compile(r"^\d{2}\.\d{2}\.\d{4}$")


def _dec(metin: str) -> Decimal:
    temiz = (metin or "").strip().replace(".", "").replace(",", ".")
    try:
        return Decimal(temiz).quantize(KURUS)
    except InvalidOperation as e:
        raise ValueError(f"Geçersiz parasal değer: {metin!r}") from e


def basliktan_donem_coz(metin: str) -> tuple[str, str]:
    """'2026 - Kasım Ayı Maaş Bordrosu' -> ('2026', 'KASIM')."""
    ay_isimleri_re = r"(?:Ocak|Şubat|Subat|Mart|Nisan|Mayıs|Mayis|Haziran|Temmuz|Ağustos|Agustos|Eylül|Eylul|Ekim|Kasım|Kasim|Aralık|Aralik)"
    m = re.search(rf"(\d{{4}})\s*[-–/]\s*({ay_isimleri_re})\b", metin, re.I)
    if m:
        yil = m.group(1)
        ay_norm = normalize_ad(m.group(2))
        return yil, _AY_NORM_MAP.get(ay_norm, tr_upper(m.group(2)))
    m2 = re.search(rf"\b({ay_isimleri_re})\s+Ay[ıi]\s+Maa[şs]", metin, re.I)
    if m2:
        ay_norm = normalize_ad(m2.group(1))
        m_yil = re.search(r"\b(20\d{2})\b", metin)
        return (m_yil.group(1) if m_yil else ""), _AY_NORM_MAP.get(ay_norm, tr_upper(m2.group(1)))
    m3 = re.search(rf"\b({ay_isimleri_re})\b", metin, re.I)
    if m3:
        ay_norm = normalize_ad(m3.group(1))
        m_yil = re.search(r"\b(20\d{2})\b", metin)
        return (m_yil.group(1) if m_yil else ""), _AY_NORM_MAP.get(ay_norm, tr_upper(m3.group(1)))
    return "", ""


def _alt_toplam_coz(metin: str) -> BordroToplamlari:
    """PDF sonundaki genel toplam etiketlerini sırasından bağımsız okur."""
    t = BordroToplamlari()

    def _bul_para(kalip: str) -> Decimal | None:
        m = re.search(kalip + r"\s*:?\s*(\d{1,3}(?:\.\d{3})*,\d{2}|\d+,\d{2})", metin, re.I)
        return _dec(m.group(1)) if m else None

    t.toplam_kazanc = _bul_para(r"Toplam\s+Kazan[çc]\s+Toplam[ıi]")
    t.net_odeme = _bul_para(r"Net\s+[ÖO]deme\s+Toplam[ıi]")
    t.odenecek_gelir_vergisi = _bul_para(r"[ÖO]denecek\s+Gelir\s+Vergisi\s+Toplam[ıi]")
    t.odenecek_damga_vergisi = _bul_para(r"[ÖO]denecek\s+Damga\s+Vergisi\s+Toplam[ıi]")
    t.isci_sgk_prim = _bul_para(r"[İI][şs][çc]i\s+SGK\s+Prim\s+Kesinti\s+Toplam[ıi]")
    t.isveren_sgk_prim = _bul_para(r"[İI][şs]veren\s+SGK\s+Prim\s+Kesinti\s+Toplam[ıi]")
    t.isci_issizlik = _bul_para(r"[İI][şs][çc]i\s+[İI][şs]sizlik\s+Kesinti\s+Toplam[ıi]")
    t.isveren_issizlik = _bul_para(r"[İI][şs]veren\s+[İI][şs]sizlik\s+Kesinti\s+Toplam[ıi]")
    t.hazine_indirimi = _bul_para(r"Hazine\s+[İI]ndirimi\s+Toplam[ıi]")

    m_adet = re.search(r"Toplam\s+Listelenen\s*:?\s*(\d+)", metin, re.I)
    if m_adet:
        t.toplam_listelenen = int(m_adet.group(1))
    return t


def _birlestir_dikey_kelimeler(kelimeler: list[dict]) -> list[dict]:
    """
    Dar sütunlarda alt satıra taşan para sayılarını (örn. '135.000,0' + '0' veya
    '135.000,' + '00') yatay çakışma ve dikey yakınlık kontrolüyle birleştirir.
    """
    if not kelimeler:
        return []
    sirali = sorted(kelimeler, key=lambda w: (round(float(w["top"]), 1), float(w["x0"])))
    sonuc: list[dict] = []
    kullanilan: set[int] = set()

    for i, w in enumerate(sirali):
        if i in kullanilan:
            continue
        txt = str(w["text"]).strip()
        if _PARA_YARIM_RE.match(txt):
            eksik = 2 - len(txt.split(",")[1])
            for j in range(i + 1, len(sirali)):
                if j in kullanilan:
                    continue
                w2 = sirali[j]
                dy = float(w2["top"]) - float(w["top"])
                if dy < 0.5:
                    continue
                if dy > 16.0:
                    break
                t2 = str(w2["text"]).strip()
                if not re.fullmatch(rf"\d{{1,{eksik}}}", t2):
                    continue
                # Yatay çakışma veya aynı sütun yakınlığı
                if float(w2["x0"]) <= float(w["x1"]) + 6.0 and float(w2["x1"]) >= float(w["x0"]) - 6.0:
                    birlesik = dict(w)
                    birlesik["text"] = txt + t2
                    birlesik["x1"] = max(float(w["x1"]), float(w2["x1"]))
                    kullanilan.add(j)
                    w = birlesik
                    break
        sonuc.append(w)
    return sonuc


def _pdfplumber_sayfa_coz(page) -> list[BordroKisi]:
    """pdfplumber koordinat tabanlı tek sayfa çalışan bloğu çözücü."""
    kelimeler = page.extract_words(keep_blank_chars=False, use_text_flow=False) or []
    if not kelimeler:
        return []

    # Satırlara grupla (y koordinatı toleransı 3.0pt)
    satirlar_y: list[tuple[float, list[dict]]] = []
    for w in sorted(kelimeler, key=lambda x: (float(x["top"]), float(x["x0"]))):
        wt = float(w["top"])
        if satirlar_y and abs(wt - satirlar_y[-1][0]) <= 3.0:
            satirlar_y[-1][1].append(w)
        else:
            satirlar_y.append((wt, [w]))

    def _satir_metni(ws: list[dict]) -> str:
        return " ".join(x["text"] for x in sorted(ws, key=lambda k: float(k["x0"])))

    # Her çalışanın alt başlık satırını bul: "SGK Sicil No ... TC Kimlik No ... Hazine İnd."
    alt_baslik_yleri: list[tuple[float, float]] = []
    ust_baslik_y = 0.0
    for y, ws in satirlar_y:
        sm = normalize_ad(_satir_metni(ws))
        if "ADI SOYADI" in sm and "NET" not in sm:
            ust_baslik_y = max(ust_baslik_y, y)
        elif "SGK SICIL NO" in sm and "TC KIMLIK NO" in sm:
            y_alt = max(float(x["bottom"]) for x in ws)
            alt_baslik_yleri.append((y, y_alt))

    if not alt_baslik_yleri:
        return []

    # Alt toplam başlangıcı (varsa)
    toplam_y = float("inf")
    for y, ws in satirlar_y:
        sm = normalize_ad(_satir_metni(ws))
        if sm.startswith("TOPLAM LISTELENEN") or "CALISMA GUN TOPLAMI" in sm:
            toplam_y = min(toplam_y, y)

    kisiler: list[BordroKisi] = []
    onceki_alt_y = ust_baslik_y + 4.0

    for idx_b, (b_top, b_bot) in enumerate(alt_baslik_yleri):
        # Band 1: çalışan satırı (önceki blok bitişi ile bu alt başlık arası)
        band1_ham = [w for w in kelimeler if onceki_alt_y < float(w["top"]) < b_top - 1.0]
        # Alt başlık sonrası alt sınır: sonraki alt başlığın yukarısında ama İMZA/çizgiye kadar
        if idx_b + 1 < len(alt_baslik_yleri):
            sonraki_b_top = alt_baslik_yleri[idx_b + 1][0]
            sinir_y = min(sonraki_b_top - 14.0, b_bot + 18.0, toplam_y - 1.0)
        else:
            sinir_y = min(b_bot + 18.0, toplam_y - 1.0)
        band2_ham = [w for w in kelimeler if b_bot - 1.0 <= float(w["top"]) < sinir_y]

        # Bir sonraki blok için başlangıç sınırını güncelle
        imza_kel = [w for w in kelimeler if b_bot <= float(w["top"]) < sinir_y + 8.0 and "İMZA" in tr_upper(w["text"])]
        if imza_kel:
            onceki_alt_y = max(float(w["bottom"]) for w in imza_kel) + 1.0
        else:
            onceki_alt_y = sinir_y

        b1 = sorted(_birlestir_dikey_kelimeler(band1_ham), key=lambda w: float(w["x0"]))
        b2 = sorted(_birlestir_dikey_kelimeler(band2_ham), key=lambda w: float(w["x0"]))

        if not b1 or not b2:
            continue

        # Band 1: Sıra No, Adı Soyadı, son 8 para sütunu
        sira_no = 0
        ad_parcalar: list[str] = []
        ad_bitti = False
        b1_paralar: list[Decimal] = []
        for w in b1:
            txt = str(w["text"]).strip()
            if sira_no == 0 and re.fullmatch(r"\d{1,3}", txt):
                sira_no = int(txt)
                continue
            if _PARA_RE.match(txt):
                ad_bitti = True
                b1_paralar.append(_dec(txt))
                continue
            if not ad_bitti:
                if re.fullmatch(r"\d{5}", txt) or txt.upper() in ("N.A", "N.A."):
                    ad_bitti = True
                    continue
                if re.fullmatch(r"\d+", txt):
                    continue
                ad_parcalar.append(txt)

        if sira_no == 0 or len(b1_paralar) < 8:
            continue

        toplam_kazanc = b1_paralar[-4]
        ozel_kes = b1_paralar[-2]
        net_odenen = b1_paralar[-1]

        # Band 2: TC Kimlik No ve 12 para sütunu
        tc_no = ""
        b2_paralar: list[Decimal] = []
        for w in b2:
            txt = str(w["text"]).strip()
            if _PARA_RE.match(txt):
                b2_paralar.append(_dec(txt))
                continue
            if not tc_no and re.fullmatch(r"\d{11}", txt):
                tc_no = txt
                continue

        if len(b2_paralar) < 12:
            continue

        # İndeksler: [0] Küm.GV, [1] GV Matrahı, [2] GV Top(ATLA), [3] DV T.(ATLA),
        # [4] Gelir V. Öde., [5] DamgaV.Öde, [6] SGK İşv., [7] SGK İşçi,
        # [8] İşsiz. İşv., [9] İşsiz. İşçi, [10] Hazine İnd., [11] Otm.Bes
        gelir_v_ode = b2_paralar[-8]
        damga_v_ode = b2_paralar[-7]
        sgk_isv_kes = b2_paralar[-6]
        sgk_isci_kes = b2_paralar[-5]
        issiz_isv = b2_paralar[-4]
        issiz_isci = b2_paralar[-3]
        hazine_ind = b2_paralar[-2]
        otm_bes = b2_paralar[-1]

        ad_soyad = re.sub(r"\s+", " ", " ".join(ad_parcalar)).strip()
        kisiler.append(
            BordroKisi(
                sira_no=sira_no,
                ad_soyad=ad_soyad,
                tc_no=tc_no,
                toplam_kazanc=toplam_kazanc,
                net_odenen=net_odenen,
                gelir_v_ode=gelir_v_ode,
                damga_v_ode=damga_v_ode,
                sgk_isv_kes=sgk_isv_kes,
                sgk_isci_kes=sgk_isci_kes,
                issiz_isv=issiz_isv,
                issiz_isci=issiz_isci,
                hazine_ind=hazine_ind,
                ozel_kes=ozel_kes,
                otm_bes=otm_bes,
            )
        )

    return kisiler


def _sarilmis_sayilari_birlestir(metin: str) -> str:
    """
    Dar sütun yüzünden alt satıra taşan sayıları tek satıra birleştirir.
    Örn:
      '135.000,0 N.A ... 135.000,0\\n0 0' -> '135.000,00 N.A ... 135.000,00'
      '135.000,0\\n0'                     -> '135.000,00'
    """
    satirlar = metin.splitlines()
    cikis: list[str] = []
    i = 0
    yarim_pat = re.compile(r"(?<!\d)(\d{1,3}(?:\.\d{3})*,\d|\d+,\d)(?!\d)")
    while i < len(satirlar):
        s = satirlar[i]
        # Satırda yarım sayı varsa ve hemen sonraki satırda sadece 1-2 rakam parçaları varsa birleştir
        yarimlar = list(yarim_pat.finditer(s))
        if yarimlar and i + 1 < len(satirlar):
            sonraki = satirlar[i + 1].strip()
            parcalar = sonraki.split()
            if parcalar and all(re.fullmatch(r"\d{1,2}", p) for p in parcalar) and len(parcalar) == len(yarimlar):
                yeni_s = s
                offset = 0
                for m, ek in zip(yarimlar, parcalar):
                    konum = m.end() + offset
                    yeni_s = yeni_s[:konum] + ek + yeni_s[konum:]
                    offset += len(ek)
                cikis.append(yeni_s)
                i += 2
                continue
        # Tek başına '135.000,0' ile biten satır + bir sonraki satırın başında '0'
        if i + 1 < len(satirlar) and re.search(r"(\d{1,3}(?:\.\d{3})*,\d?|\d+,\d?)\s*$", s):
            m_son = re.search(r"(\d{1,3}(?:\.\d{3})*,\d?|\d+,\d?)\s*$", s)
            eksik = 2 - len(m_son.group(1).split(",")[1])
            m_sonraki = re.match(rf"^\s*(\d{{{eksik}}})(?!\d)\s*(.*)$", satirlar[i + 1])
            if m_sonraki and eksik > 0:
                cikis.append(s.rstrip() + m_sonraki.group(1))
                kalan = m_sonraki.group(2).strip()
                if kalan:
                    satirlar[i + 1] = kalan
                    i += 1
                else:
                    i += 2
                continue
        cikis.append(s)
        i += 1
    return "\n".join(cikis)


def _bloklardan_kisi_coz(metin: str) -> list[BordroKisi]:
    """
    Layout / düz / OCR metin çıktısından çalışan bloklarını ayrıştırır.
    Hem '1 ABUZER ASLANTÜRK ...' üst satır + 'SGK Sicil No ...' + veri satırı düzenini
    hem de satıra bölünmüş sayıları ('135.000,0' + '0') destekler.
    """
    duz = _sarilmis_sayilari_birlestir(metin)
    satirlar = [s.strip() for s in duz.splitlines() if s.strip()]
    para_token_re = re.compile(r"\d{1,3}(?:\.\d{3})*,\d{2}|\d+,\d{2}")
    kisi_basi_re = re.compile(r"^(\d{1,3})\s+([A-ZÇĞİÖŞÜa-zçğıöşü][A-ZÇĞİÖŞÜa-zçğıöşü\s\.]+?)(?:\s+(\d{5}))?\s+(\d{1,3}(?:\.\d{3})*,\d{2}|\d+,\d{2})\b")

    kisiler: list[BordroKisi] = []
    i = 0
    while i < len(satirlar):
        s = satirlar[i]
        m = kisi_basi_re.match(s)
        if not m:
            i += 1
            continue
        sira_no = int(m.group(1))
        ad_soyad = re.sub(r"\s+", " ", m.group(2)).strip()
        b1_paralar = [_dec(x) for x in para_token_re.findall(s)]
        if len(b1_paralar) < 8:
            i += 1
            continue

        toplam_kazanc = b1_paralar[-4]
        ozel_kes = b1_paralar[-2]
        net_odenen = b1_paralar[-1]

        # Sonraki 4 satır içinde 'SGK Sicil No' alt başlığı ve 12 para değeri olan Band 2 satırını ara
        tc_no = ""
        b2_paralar: list[Decimal] = []
        j = i + 1
        while j < min(i + 5, len(satirlar)):
            sj = satirlar[j]
            sj_norm = normalize_ad(sj)
            if "SGK SICIL NO" in sj_norm and "TC KIMLIK NO" in sj_norm:
                j += 1
                continue
            bul_p = para_token_re.findall(sj)
            if len(bul_p) >= 12:
                b2_paralar = [_dec(x) for x in bul_p]
                tcler = _TC_RE.findall(sj)
                if tcler:
                    tc_no = tcler[0]
                break
            j += 1

        if len(b2_paralar) < 12:
            i += 1
            continue

        kisiler.append(
            BordroKisi(
                sira_no=sira_no,
                ad_soyad=ad_soyad,
                tc_no=tc_no,
                toplam_kazanc=toplam_kazanc,
                net_odenen=net_odenen,
                gelir_v_ode=b2_paralar[-8],
                damga_v_ode=b2_paralar[-7],
                sgk_isv_kes=b2_paralar[-6],
                sgk_isci_kes=b2_paralar[-5],
                issiz_isv=b2_paralar[-4],
                issiz_isci=b2_paralar[-3],
                hazine_ind=b2_paralar[-2],
                ozel_kes=ozel_kes,
                otm_bes=b2_paralar[-1],
            )
        )
        i = j + 1
    return kisiler


# ---------------------------------------------------------------------------
# Sağlama ve Fiş Satırı Üretimi
# ---------------------------------------------------------------------------

def _saglama_yap(
    kisiler: list[BordroKisi],
    pdf_toplam: BordroToplamlari,
) -> tuple[list[str], list[str]]:
    """Kişi bazlı ve PDF genel toplam bazlı çapraz doğrulama (0,01 TL hassasiyet)."""
    uyarilar: list[str] = []
    hatalar: list[str] = []

    # Kişi içi net maaş sağlaması
    for k in kisiler:
        hesap_net = (
            k.toplam_kazanc
            - k.gelir_v_ode
            - k.damga_v_ode
            - k.sgk_isci_kes
            - k.issiz_isci
            - k.ozel_kes
            - k.otm_bes
        ).quantize(KURUS)
        if hesap_net != k.net_odenen.quantize(KURUS):
            uyarilar.append(
                f"#{k.sira_no} {k.ad_soyad}: hesaplanan net ({tl(hesap_net)} TL) ≠ "
                f"bordro net ({tl(k.net_odenen)} TL)."
            )

    if pdf_toplam.toplam_listelenen is not None and len(kisiler) != pdf_toplam.toplam_listelenen:
        msg = f"Kişi sayısı uyuşmuyor: okunan {len(kisiler)} ≠ PDF Toplam Listelenen {pdf_toplam.toplam_listelenen}."
        hatalar.append(msg)
        uyarilar.append(msg)

    kontroller = [
        ("Toplam Kazanç", sum((k.toplam_kazanc for k in kisiler), SIFIR), pdf_toplam.toplam_kazanc),
        ("Net Ödeme", sum((k.net_odenen for k in kisiler), SIFIR), pdf_toplam.net_odeme),
        ("Ödenecek Gelir Vergisi", sum((k.gelir_v_ode for k in kisiler), SIFIR), pdf_toplam.odenecek_gelir_vergisi),
        ("Ödenecek Damga Vergisi", sum((k.damga_v_ode for k in kisiler), SIFIR), pdf_toplam.odenecek_damga_vergisi),
        ("İşçi SGK Prim Kesintisi", sum((k.sgk_isci_kes for k in kisiler), SIFIR), pdf_toplam.isci_sgk_prim),
        ("İşveren SGK Prim Kesintisi", sum((k.sgk_isv_kes for k in kisiler), SIFIR), pdf_toplam.isveren_sgk_prim),
        ("İşçi İşsizlik Kesintisi", sum((k.issiz_isci for k in kisiler), SIFIR), pdf_toplam.isci_issizlik),
        ("İşveren İşsizlik Kesintisi", sum((k.issiz_isv for k in kisiler), SIFIR), pdf_toplam.isveren_issizlik),
        ("Hazine İndirimi", sum((k.hazine_ind for k in kisiler), SIFIR), pdf_toplam.hazine_indirimi),
    ]
    for ad, hesaplanan, beklenen in kontroller:
        if beklenen is None:
            continue
        h = hesaplanan.quantize(KURUS)
        b = beklenen.quantize(KURUS)
        if h != b:
            fark = (h - b).quantize(KURUS)
            msg = f"PDF Toplam Farkı ({ad}): Okunan {tl(h)} TL ≠ PDF {tl(b)} TL (Fark: {tl(fark)} TL)."
            hatalar.append(msg)
            uyarilar.append(msg)

    return uyarilar, hatalar


def maas_fis_satirlari_uret(
    kisiler: list[BordroKisi],
    ay: str,
) -> tuple[list[MaasFisSatiri], Decimal, Decimal, Decimal, Decimal]:
    """
    TOKBYS Mahsup Fişi satırlarını kesin sırayla üretir (0,00 TL satırları atlanır).
    Dönüş: (satirlar, toplam_borc, toplam_alacak, hazine_toplam, hazine_haric_toplam)
    """
    ay_buyuk = tr_upper((ay or "").strip()) or "MAAŞ"
    satirlar: list[MaasFisSatiri] = []

    def _ekle(
        hesap_no: str,
        detay_kod: str,
        aciklama: str,
        borc: Decimal,
        alacak: Decimal,
        *,
        kisi_adi: str = "",
        grup: str = "",
        bolum: str = "",
        eslesmedi: bool = False,
    ) -> None:
        b = borc.quantize(KURUS)
        a = alacak.quantize(KURUS)
        if b == SIFIR and a == SIFIR:
            return
        satirlar.append(
            MaasFisSatiri(
                sira=len(satirlar) + 1,
                hesap_no=hesap_no,
                detay_kod=detay_kod,
                aciklama=aciklama,
                borc=b,
                alacak=a,
                kisi_adi=kisi_adi,
                grup=grup,
                bolum=bolum,
                eslesmedi=eslesmedi,
            )
        )

    # Kişileri personel koduna göre sırala (eşleşmeyenler sonda)
    sirali = sorted(kisiler, key=lambda k: (0 if k.eslesti else 1, k.kod or "999999", k.sira_no))

    # Grup toplamları (eşleşmeyen kişi varsa dahi borç-alacak tutarlılığı için hesaplanır)
    grup_toplam: dict[str, Decimal] = {g: SIFIR for g in ("baskan", "yonetim", "denetim", "personel")}
    toplam_sgk_isv = SIFIR
    toplam_issiz_isv = SIFIR
    for k in sirali:
        g = k.grup if k.grup in grup_toplam else "personel"
        grup_toplam[g] = (grup_toplam[g] + k.toplam_kazanc).quantize(KURUS)
        toplam_sgk_isv = (toplam_sgk_isv + k.sgk_isv_kes).quantize(KURUS)
        toplam_issiz_isv = (toplam_issiz_isv + k.issiz_isv).quantize(KURUS)

    # A) BORÇ SATIRLARI (Detay Hesap BOŞ)
    _ekle("770.01.001", "", "BAŞKAN MAAŞI", grup_toplam["baskan"], SIFIR, bolum="A")
    _ekle("770.01.004", "", "YÖNETİM KURULU ÜCRETLERİ", grup_toplam["yonetim"], SIFIR, bolum="A")
    _ekle("770.01.005", "", "DENETİM KURULU ÜCRETLERİ", grup_toplam["denetim"], SIFIR, bolum="A")
    _ekle("770.02.001", "", f"{ay_buyuk} AYI PERSONEL ÜCRETLERİ", grup_toplam["personel"], SIFIR, bolum="A")
    _ekle("770.02.002", "", "İŞVEREN SGK PİRM KESİNTİ TOPLAMI", toplam_sgk_isv, SIFIR, bolum="A")
    _ekle("770.02.003", "", "SGK İŞVEREN İŞSİZLİK KESİNTİ TOPLAMI", toplam_issiz_isv, SIFIR, bolum="A")

    # B) ALACAK SATIRLARI (Detay Hesap = Kişi Kodu)
    # 7. Net Maaşlar
    for k in sirali:
        if k.net_odenen > SIFIR:
            hesap = GRUP_NET_HESAPLARI.get(k.grup, "335.01.003")
            _ekle(
                hesap, k.kod, k.kisaltma, SIFIR, k.net_odenen,
                kisi_adi=k.ad_soyad, grup=k.grup, bolum="B-NET", eslesmedi=not k.eslesti,
            )

    # 8. Gelir Vergisi Ödenecek
    for k in sirali:
        if k.gelir_v_ode > SIFIR:
            _ekle(
                "360.01", k.kod, f"{k.kisaltma} G.VERGİSİ ÖDE.", SIFIR, k.gelir_v_ode,
                kisi_adi=k.ad_soyad, grup=k.grup, bolum="B-GV", eslesmedi=not k.eslesti,
            )

    # 9. Damga Vergisi Ödenecek
    for k in sirali:
        if k.damga_v_ode > SIFIR:
            _ekle(
                "360.02", k.kod, f"{k.kisaltma} DAMGA V. ÖDE", SIFIR, k.damga_v_ode,
                kisi_adi=k.ad_soyad, grup=k.grup, bolum="B-DV", eslesmedi=not k.eslesti,
            )

    # 10. SGK İşçi
    for k in sirali:
        if k.sgk_isci_kes > SIFIR:
            _ekle(
                "361.01.001", k.kod, f"{k.kisaltma} SGK İŞÇİ KES.", SIFIR, k.sgk_isci_kes,
                kisi_adi=k.ad_soyad, grup=k.grup, bolum="B-SGK-ISCI", eslesmedi=not k.eslesti,
            )

    # 11. SGK İşveren
    for k in sirali:
        if k.sgk_isv_kes > SIFIR:
            _ekle(
                "361.01.002", k.kod, f"{k.kisaltma} SGK İŞV.KES.", SIFIR, k.sgk_isv_kes,
                kisi_adi=k.ad_soyad, grup=k.grup, bolum="B-SGK-ISV", eslesmedi=not k.eslesti,
            )

    # 12. İşsizlik İşçi
    for k in sirali:
        if k.issiz_isci > SIFIR:
            _ekle(
                "361.02.001", k.kod, f"{k.kisaltma} İŞSİZ İŞÇİ", SIFIR, k.issiz_isci,
                kisi_adi=k.ad_soyad, grup=k.grup, bolum="B-ISSIZ-ISCI", eslesmedi=not k.eslesti,
            )

    # 13. İşsizlik İşveren
    for k in sirali:
        if k.issiz_isv > SIFIR:
            _ekle(
                "361.02.002", k.kod, f"{k.kisaltma} İŞSİZ İŞV.", SIFIR, k.issiz_isv,
                kisi_adi=k.ad_soyad, grup=k.grup, bolum="B-ISSIZ-ISV", eslesmedi=not k.eslesti,
            )

    hazine_haric_borc = sum((s.borc for s in satirlar), SIFIR).quantize(KURUS)

    # C) HAZİNE İNDİRİMİ (EN SONDA — kişi bazında)
    hazine_toplam = SIFIR
    for k in sirali:
        if k.hazine_ind > SIFIR:
            _ekle(
                "361.01.002", k.kod, f"{k.kisaltma} HAZİNE İND.", k.hazine_ind, SIFIR,
                kisi_adi=k.ad_soyad, grup=k.grup, bolum="C-HAZINE", eslesmedi=not k.eslesti,
            )
            _ekle(
                "602.01", k.kod, f"{k.kisaltma} HAZİNE İND.", SIFIR, k.hazine_ind,
                kisi_adi=k.ad_soyad, grup=k.grup, bolum="C-HAZINE", eslesmedi=not k.eslesti,
            )
            hazine_toplam = (hazine_toplam + k.hazine_ind).quantize(KURUS)

    toplam_borc = sum((s.borc for s in satirlar), SIFIR).quantize(KURUS)
    toplam_alacak = sum((s.alacak for s in satirlar), SIFIR).quantize(KURUS)
    return satirlar, toplam_borc, toplam_alacak, hazine_toplam, hazine_haric_borc


def bordro_sonucu_olustur(
    kisiler: list[BordroKisi],
    pdf_toplamlari: BordroToplamlari,
    *,
    dosya_adi: str = "",
    yil: str = "",
    ay: str = "",
    personel_listesi: list[PersonelKaydi] | None = None,
) -> MaasBordroSonucu:
    """Ham kişi listesini personel tablosuyla eşleştirir, doğrular ve fiş satırlarını üretir."""
    liste = personel_listesi_yukle() if personel_listesi is None else personel_listesi
    eslesmeyenler: list[BordroKisi] = []
    for k in kisiler:
        k.personel = personel_eslestir(k.tc_no, k.ad_soyad, liste)
        if k.personel is None:
            eslesmeyenler.append(k)

    uyarilar, saglama_hatalari = _saglama_yap(kisiler, pdf_toplamlari)
    for e in eslesmeyenler:
        uyarilar.append(
            f"Listede olmayan yeni kişi: #{e.sira_no} {e.ad_soyad} (TC: {e.tc_no or '-'}). "
            "Personel Listesi'nden eklemeden TOKBYS'e basılamaz."
        )

    ay_temiz = tr_upper((ay or "").strip())
    fis_aciklama = f"{ay_temiz} MAAŞ" if ay_temiz else "MAAŞ"
    satirlar, top_b, top_a, hazine_top, hazine_haric = maas_fis_satirlari_uret(kisiler, ay_temiz)
    if top_b != top_a:
        uyarilar.append(f"Borç/Alacak dengesiz: Borç {tl(top_b)} TL ≠ Alacak {tl(top_a)} TL.")

    return MaasBordroSonucu(
        dosya_adi=dosya_adi,
        yil=yil,
        ay=ay_temiz,
        fis_aciklama=fis_aciklama,
        kisiler=kisiler,
        pdf_toplamlari=pdf_toplamlari,
        satirlar=satirlar,
        eslesmeyenler=eslesmeyenler,
        uyarilar=uyarilar,
        saglama_hatalari=saglama_hatalari,
        toplam_borc=top_b,
        toplam_alacak=top_a,
        hazine_toplam=hazine_top,
        hazine_haric_toplam=hazine_haric,
    )


def bordro_yeniden_eslestir(
    sonuc: MaasBordroSonucu,
    personel_listesi: list[PersonelKaydi] | None = None,
) -> MaasBordroSonucu:
    """Personel JSON düzenlendikten sonra açık bordroyu yeniden eşleştirip satırları yeniler."""
    return bordro_sonucu_olustur(
        sonuc.kisiler,
        sonuc.pdf_toplamlari,
        dosya_adi=sonuc.dosya_adi,
        yil=sonuc.yil,
        ay=sonuc.ay,
        personel_listesi=personel_listesi,
    )


def bordro_metnini_coz(
    metin: str,
    *,
    dosya_adi: str = "",
    personel_listesi: list[PersonelKaydi] | None = None,
) -> MaasBordroSonucu:
    """Düz/layout/OCR metninden Maaş Bordrosu sonucunu oluşturur."""
    yil, ay = basliktan_donem_coz(metin)
    pdf_toplamlari = _alt_toplam_coz(metin)
    kisiler = _bloklardan_kisi_coz(metin)
    if not kisiler:
        raise ValueError("Bordro metninde hiçbir çalışan kaydı bulunamadı. Dijital bir Maaş Bordrosu PDF'i seçin.")
    return bordro_sonucu_olustur(
        kisiler,
        pdf_toplamlari,
        dosya_adi=dosya_adi,
        yil=yil,
        ay=ay,
        personel_listesi=personel_listesi,
    )


def maas_pdf_oku(
    pdf_yolu: str | Path,
    personel_listesi: list[PersonelKaydi] | None = None,
) -> MaasBordroSonucu:
    """
    Dijital Maaş Bordrosu PDF dosyasını okur.
    Öncelik: pdfplumber (koordinat bazlı + satıra bölünmüş sayı birleştirme),
    Yedek: pypdf (layout, ardından düz metin).
    """
    yol = Path(pdf_yolu)
    if not yol.exists():
        raise FileNotFoundError(f"PDF dosyası bulunamadı: {yol}")

    kisiler: list[BordroKisi] = []
    tam_metin_parcalari: list[str] = []
    hatalar: list[str] = []

    # 1) pdfplumber (birincil)
    try:
        import pdfplumber

        with pdfplumber.open(str(yol)) as pdf:
            for page in pdf.pages:
                tam_metin_parcalari.append(page.extract_text(layout=True) or page.extract_text() or "")
                kisiler.extend(_pdfplumber_sayfa_coz(page))
    except Exception as e:
        hatalar.append(f"pdfplumber: {e}")
        kisiler = []

    if kisiler:
        tam_metin = "\n".join(tam_metin_parcalari)
        yil, ay = basliktan_donem_coz(tam_metin)
        pdf_toplamlari = _alt_toplam_coz(tam_metin)
        return bordro_sonucu_olustur(
            kisiler,
            pdf_toplamlari,
            dosya_adi=yol.name,
            yil=yil,
            ay=ay,
            personel_listesi=personel_listesi,
        )

    # 2) pypdf (yedek)
    try:
        from pypdf import PdfReader

        okuyucu = PdfReader(str(yol))
        for mod in ("layout", "plain"):
            parcalar = []
            for sayfa in okuyucu.pages:
                if mod == "layout":
                    parcalar.append(sayfa.extract_text(extraction_mode="layout") or "")
                else:
                    parcalar.append(sayfa.extract_text() or "")
            birlesik = "\n".join(parcalar)
            if not birlesik.strip():
                continue
            try:
                return bordro_metnini_coz(
                    birlesik,
                    dosya_adi=yol.name,
                    personel_listesi=personel_listesi,
                )
            except ValueError as ve:
                hatalar.append(f"pypdf/{mod}: {ve}")
    except Exception as e:
        hatalar.append(f"pypdf: {e}")

    detay = "; ".join(hatalar) if hatalar else "desteklenen metin katmanı bulunamadı"
    raise ValueError(
        f"Maaş Bordrosu PDF dosyası okunamadı ({yol.name}). "
        f"Dosyanın taranmış görsel değil dijital PDF olduğundan emin olun.\nDetay: {detay}"
    )

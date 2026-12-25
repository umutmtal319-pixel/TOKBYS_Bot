"""Kooperatife özel hesap kodu ayarları (ayarlar.json) ve destek iletişim sabitleri."""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import asdict, dataclass, fields
from pathlib import Path


def _uygulama_dizini() -> Path:
    """Normal Python ve PyInstaller (.exe) çalışması için dinamik uygulama dizini."""
    if getattr(sys, "frozen", False):
        return Path(os.path.dirname(sys.executable))
    return Path(os.path.dirname(os.path.abspath(__file__)))


AYARLAR_DOSYASI = _uygulama_dizini() / "ayarlar.json"
DESTEK_EPOSTA = "umutmtal319@gmail.com"
TEMA_SECENEKLERI = ("acik", "koyu", "sistem")


def ctk_tema_modu(tema: str) -> str:
    """Ayarlardaki tema kodunu CustomTkinter görünüm moduna çevirir."""
    return {"acik": "Light", "koyu": "Dark", "sistem": "System"}.get((tema or "").strip().lower(), "Light")


def hesap_rakamlari(kod: str) -> str:
    """'911.01' -> '91101' (TOKBYS hesapno rakamları)."""
    return re.sub(r"\D", "", kod or "")


@dataclass
class Ayarlar:
    th_borc: str = "911.01"
    th_alacak: str = "910.01"
    th_aciklama: str = "TH."
    kom_banka: str = "102.01.002"
    kom_banka_detay: str = "4"
    kom_gelir: str = "600.01"
    kom_aciklama: str = "KOM."
    parca_kisi: int = 0          # 0 = tüm fiş tek seferde; >0 = her N kişide ara kayıt (parçalı fiş)
    son_islem_bilgisi: str = ""  # Örn: "16/10/2026 TH. (53 Kişi - 12.11.2026 14:30)"
    tema: str = "acik"           # "acik" (Light) | "koyu" (Dark) | "sistem" (System)
    komisyon_uyari_limiti: float = 1000.0  # 0 = uyarı kapalı; >0 = bu tutarın üzerindekiler için uyarı
    coklu_dekont_modu: bool = False        # Çoklu dekont ekleme modu
    son_rapor_klasoru: str = ""            # Son seçilen Halkbank .txt rapor klasörü
    rehber_gosterildi: bool = False        # İlk açılış kullanım rehberi gösterildi mi
    oto_sablon_kaydet: bool = False        # Otomatik kayıt sonrası TOKBYS'de örnek şablon olarak kaydet
    takip_bloke_sermaye: str = "102.01.001.001"
    takip_bloke_sermaye_detay: str = "001"
    takip_bloke_takip: str = "120.01.001"
    takip_vadesiz_mevduat: str = "102.01.002"
    takip_vadesiz_mevduat_detay: str = "004"
    takip_mevduat_alacagi: str = "120.02.001"
    takip_gecmis_faiz: str = "649.01"
    takip_guclendirme_fonu: str = "102.01.001.003"
    takip_guclendirme_fonu_detay: str = "003"
    takip_guclendirme_takip: str = "120.01.003"

    def dogrula(self) -> None:
        for ad in (
            "th_borc", "th_alacak", "kom_banka", "kom_gelir",
            "takip_bloke_sermaye", "takip_bloke_takip",
            "takip_vadesiz_mevduat", "takip_mevduat_alacagi", "takip_gecmis_faiz",
            "takip_guclendirme_fonu", "takip_guclendirme_takip",
        ):
            if not hesap_rakamlari(getattr(self, ad)):
                raise ValueError(f"Geçersiz hesap kodu ({ad}): {getattr(self, ad)!r}")
        for det_ad in (
            "kom_banka_detay",
            "takip_bloke_sermaye_detay",
            "takip_vadesiz_mevduat_detay",
            "takip_guclendirme_fonu_detay",
        ):
            if not re.fullmatch(r"\d+", (getattr(self, det_ad) or "").strip()):
                raise ValueError(f"Banka detay kodu rakam olmalı ({det_ad}): {getattr(self, det_ad)!r}")
        if int(self.parca_kisi) < 0:
            raise ValueError("Parça kişi sayısı negatif olamaz.")
        try:
            lim = float(str(self.komisyon_uyari_limiti).replace(",", "."))
            if lim < 0:
                raise ValueError
            self.komisyon_uyari_limiti = lim
        except (ValueError, TypeError):
            raise ValueError(f"Komisyon uyarı limiti geçerli bir pozitif sayı olmalı: {self.komisyon_uyari_limiti!r}")
        if (self.tema or "").strip().lower() not in TEMA_SECENEKLERI:
            raise ValueError(f"Geçersiz tema seçimi: {self.tema!r}")
        self.tema = self.tema.strip().lower()
        for bool_ad in ("coklu_dekont_modu", "rehber_gosterildi", "oto_sablon_kaydet"):
            val = getattr(self, bool_ad)
            if not isinstance(val, bool):
                setattr(self, bool_ad, str(val).strip().lower() in ("true", "1", "evet", "yes"))
        self.son_rapor_klasoru = str(self.son_rapor_klasoru or "").strip()

    @classmethod
    def yukle(cls, yol: Path | None = None) -> "Ayarlar":
        yol = AYARLAR_DOSYASI if yol is None else Path(yol)
        a = cls()
        try:
            veri = json.loads(Path(yol).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return a
        if isinstance(veri, dict):
            for f in fields(cls):
                if f.name in veri and veri[f.name] not in (None, ""):
                    try:
                        if f.name == "parca_kisi":
                            setattr(a, f.name, int(veri[f.name]))
                        elif f.name == "komisyon_uyari_limiti":
                            setattr(a, f.name, float(str(veri[f.name]).replace(",", ".")))
                        elif f.name in ("coklu_dekont_modu", "rehber_gosterildi", "oto_sablon_kaydet"):
                            val = veri[f.name]
                            if isinstance(val, bool):
                                setattr(a, f.name, val)
                            else:
                                setattr(a, f.name, str(val).strip().lower() in ("true", "1", "evet", "yes"))
                        else:
                            setattr(a, f.name, str(veri[f.name]).strip())
                    except (TypeError, ValueError):
                        pass
        return a

    def kaydet(self, yol: Path | None = None) -> None:
        yol = AYARLAR_DOSYASI if yol is None else Path(yol)
        self.dogrula()
        Path(yol).write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")


def son_islem_kaydet(bilgi: str, yol: Path | None = None) -> Ayarlar:
    """Son tamamlanan fiş bilgisini ayarlar.json içinde günceller."""
    a = Ayarlar.yukle(yol)
    a.son_islem_bilgisi = (bilgi or "").strip()
    a.kaydet(yol)
    return a


def son_rapor_klasoru_kaydet(klasor: str | Path, yol: Path | None = None) -> Ayarlar:
    """Son seçilen Halkbank rapor klasörünü ayarlar.json içinde günceller."""
    a = Ayarlar.yukle(yol)
    a.son_rapor_klasoru = str(klasor or "").strip()
    a.kaydet(yol)
    return a


def rehber_gosterildi_kaydet(deger: bool = True, yol: Path | None = None) -> Ayarlar:
    """İlk açılış rehberinin gösterilip gösterilmeyeceğini ayarlar.json içinde günceller."""
    a = Ayarlar.yukle(yol)
    a.rehber_gosterildi = bool(deger)
    a.kaydet(yol)
    return a

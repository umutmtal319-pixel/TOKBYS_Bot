"""TOKBYS Otomasyon — Arka Plan Oto-Güncelleme (Auto-Update) Modülü."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

try:
    import certifi
except ImportError:  # pragma: no cover
    certifi = None

from ayarlar import _uygulama_dizini

MEVCUT_SURUM = "1.4.0"
SURUM_URL = "https://raw.githubusercontent.com/umutmtal319-pixel/TOKBYS_Bot/refs/heads/main/version.json"
GITHUB_RELEASES_API = "https://api.github.com/repos/umutmtal319-pixel/TOKBYS_Bot/releases/latest"
KONTROL_ZAMAN_ASIMI = 5
INDIRME_ZAMAN_ASIMI = 60
GUNCELLEME_BAT_ADI = "guncelle.bat"
GUNCELLEME_TMP_ADI = "_guncelleme_tmp"
HATA_LOG_ADI = "guncelleme_hata.log"
KORUNAN_VERILER = (
    "ayarlar.json",
    "son_oturum.json",
    "son_komisyon_taslak.json",
    "ortak_eslesme.json",
    "gun_havuzu.json",
    "maas_personel.json",
    "tokbys_profil",
)


def _hata_log_yaz(mesaj: str, dizin: Path | None = None) -> None:
    """Sadece hata oluştuğunda uygulama dizinine kısa bir guncelleme_hata.log yazar."""
    try:
        hedef_dizin = Path(dizin) if dizin is not None else _uygulama_dizini()
        log_yol = hedef_dizin / HATA_LOG_ADI
        zaman = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        with log_yol.open("a", encoding="utf-8") as f:
            f.write(f"[{zaman}] {mesaj}\n")
    except OSError:
        pass


def _ssl_baglami() -> ssl.SSLContext:
    """Paketlenmiş (.exe) modda certifi sertifikalarını kullanarak SSL bağlamı döner."""
    if certifi is not None:
        try:
            ca_yol = certifi.where()
            if ca_yol and Path(ca_yol).exists():
                return ssl.create_default_context(cafile=ca_yol)
        except Exception:
            pass
    return ssl.create_default_context()


def _ssl_hatasi_mi(hata: BaseException) -> bool:
    neden = getattr(hata, "reason", None)
    if isinstance(hata, ssl.SSLError) or isinstance(neden, ssl.SSLError):
        return True
    metin = f"{hata} {neden or ''}".upper()
    return "CERTIFICATE_VERIFY_FAILED" in metin or "SSL:" in metin or "CERT" in metin


def _urlopen_guvenli(istek: urllib.request.Request, zaman_asimi: float):
    """Önce certifi/sistem SSL bağlamını dener; SSL hatasında doğrulanmamış bağlama düşer."""
    try:
        return urllib.request.urlopen(istek, timeout=zaman_asimi, context=_ssl_baglami())
    except (urllib.error.URLError, ssl.SSLError, OSError) as ilk_hata:
        if not _ssl_hatasi_mi(ilk_hata):
            raise
        return urllib.request.urlopen(
            istek, timeout=zaman_asimi, context=ssl._create_unverified_context()
        )


def dosya_sha256(yol: Path) -> str:
    """Dosyanın SHA-256 özetini küçük harf hex olarak döner."""
    h = hashlib.sha256()
    with Path(yol).open("rb") as f:
        for parca in iter(lambda: f.read(64 * 1024), b""):
            h.update(parca)
    return h.hexdigest().lower()


@dataclass(frozen=True)
class GuncellemeBilgisi:
    surum: str
    url: str
    notlar: str = ""
    sha256: str = ""


def _surum_parcala(surum: str) -> tuple[int, ...]:
    """'v1.2.3' veya '1.2' metnini karşılaştırılabilir tam sayı demetine çevirir."""
    temiz = (surum or "").strip().lstrip("vV")
    parcalar: list[int] = []
    for bolum in temiz.split("."):
        eslesme = re.match(r"(\d+)", bolum.strip())
        if not eslesme:
            break
        parcalar.append(int(eslesme.group(1)))
    return tuple(parcalar) if parcalar else (0,)


def surum_karsilastir(uzak: str, mevcut: str = MEVCUT_SURUM) -> int:
    """uzak > mevcut ise 1, eşitse 0, küçükse -1 döner."""
    u = list(_surum_parcala(uzak))
    m = list(_surum_parcala(mevcut))
    uzunluk = max(len(u), len(m))
    u.extend([0] * (uzunluk - len(u)))
    m.extend([0] * (uzunluk - len(m)))
    if u > m:
        return 1
    if u < m:
        return -1
    return 0


def yeni_surum_var_mi(uzak: str, mevcut: str = MEVCUT_SURUM) -> bool:
    return surum_karsilastir(uzak, mevcut) > 0


def _gecerli_http_url(url: str) -> bool:
    try:
        ayrisik = urlparse((url or "").strip())
        return ayrisik.scheme in ("http", "https") and bool(ayrisik.netloc)
    except Exception:
        return False


def _onbellegi_as_url(url: str) -> str:
    """GitHub raw CDN (Fastly 300s cache) ve yerel ara sunucu önbelleklerini aşmak için query param ekler."""
    if not _gecerli_http_url(url):
        return url
    zaman_damgasi = int(time.time() * 1000)
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}t={zaman_damgasi}"


def _hata_anlasilir_metin(hata: str | BaseException) -> str:
    k = str(hata).lower()
    if any(x in k for x in ("getaddrinfo", "nodename", "name or service not known", "11001")):
        return "İnternet bağlantısı kurulamadı veya güncelleme sunucusuna ulaşılamadı."
    if any(x in k for x in ("timed out", "timeout", "zaman aşımı", "10060")):
        return "Güncelleme sunucusu zamanında yanıt vermedi (zaman aşımı)."
    if any(x in k for x in ("connection refused", "bağlantı reddedildi", "10061")):
        return "Güncelleme sunucusuna bağlanılamadı (bağlantı reddedildi)."
    if any(x in k for x in ("ssl", "certificate", "cert")):
        return "Güvenli bağlantı (SSL sertifikası) doğrulanamadı."
    if any(x in k for x in ("json", "decode", "expecting value")):
        return "Güncelleme sunucusundan gelen veri bozuk veya eksik."
    return "Güncelleme sunucusuna erişilemedi."


def _github_api_release_oku(headers: dict[str, str], zaman_asimi: float) -> dict | None:
    """GitHub Releases API üzerinden en son yayın sürümünü ve indirme bağlantısını okur."""
    api_istek = urllib.request.Request(
        _onbellegi_as_url(GITHUB_RELEASES_API),
        headers=headers,
    )
    with _urlopen_guvenli(api_istek, zaman_asimi) as api_yanit:
        api_icerik = api_yanit.read(256 * 1024).decode("utf-8", errors="replace")
    api_veri = json.loads(api_icerik)
    if isinstance(api_veri, dict) and api_veri.get("tag_name"):
        tag = str(api_veri["tag_name"]).strip()
        notlar = str(api_veri.get("body") or "").strip()
        indirme_url = ""
        for asset in api_veri.get("assets", []):
            if isinstance(asset, dict) and asset.get("name", "").lower() == "tokbys_bot.zip":
                indirme_url = str(asset.get("browser_download_url") or "").strip()
                break
        if not indirme_url and api_veri.get("assets"):
            indirme_url = str(api_veri["assets"][0].get("browser_download_url") or "").strip()
        if indirme_url:
            return {"version": tag, "url": indirme_url, "notlar": notlar}
    return None


def guncelleme_kontrol_detayli(
    url: str = SURUM_URL,
    mevcut_surum: str = MEVCUT_SURUM,
    zaman_asimi: float = KONTROL_ZAMAN_ASIMI,
    api_tercih: bool = False,
) -> tuple[GuncellemeBilgisi | None, str]:
    """
    Uzak version.json dosyasını (ve gerektiğinde GitHub Releases API'yi) kontrol eder.
    api_tercih=True iken (ör. manuel kontrol) CDN önbelleğini beklemeden önce GitHub Releases API'yi dener.
    (GuncellemeBilgisi | None, anlasilir_durum_mesaji) döner.
    """
    if not _gecerli_http_url(url):
        return None, "Güncelleme URL adresi geçersiz formatta."

    istek_url = _onbellegi_as_url(url)
    headers = {
        "User-Agent": f"TOKBYS-Bot/{mevcut_surum}",
        "Cache-Control": "no-cache, no-store, must-revalidate",
        "Pragma": "no-cache",
        "Expires": "0",
    }
    istek = urllib.request.Request(istek_url, headers=headers)
    veri = None
    hata_metni = ""
    github_mu = "githubusercontent.com" in url or url == SURUM_URL

    if api_tercih and github_mu:
        try:
            veri = _github_api_release_oku(headers, zaman_asimi)
        except Exception as e_api:
            hata_metni = str(e_api)
            _hata_log_yaz(f"Öncelikli GitHub Releases API kontrolü başarısız: {e_api}")

    if veri is None:
        try:
            with _urlopen_guvenli(istek, zaman_asimi) as yanit:
                icerik = yanit.read(256 * 1024).decode("utf-8", errors="replace")
            veri = json.loads(icerik)
        except (urllib.error.URLError, ssl.SSLError, TimeoutError, OSError, ValueError) as e:
            hata_metni = str(e)
            _hata_log_yaz(f"Sürüm kontrolü başarısız ({url}): {e}")

    # Eğer varsayılan GitHub raw adresi başarısız olduysa ve GitHub reposu ise, Releases API'yi yedek olarak dene
    if veri is None and github_mu and not api_tercih:
        try:
            veri = _github_api_release_oku(headers, zaman_asimi)
        except Exception as e_api:
            _hata_log_yaz(f"Yedek GitHub Releases API kontrolü de başarısız: {e_api}")

    if veri is None:
        if hata_metni:
            k_mesaj = _hata_anlasilir_metin(hata_metni)
            return None, f"Güncelleme kontrolü yapılamadı: {k_mesaj} [Teknik Detay: {hata_metni}]"
        return None, "Güncelleme sunucusundan boş yanıt alındı."

    if not isinstance(veri, dict):
        return None, "Güncelleme dosyasının formatı tanınamadı (geçersiz JSON nesnesi)."

    uzak_surum = str(veri.get("version") or veri.get("surum") or veri.get("tag_name") or "").strip().lstrip("vV")
    indirme_url = str(veri.get("url") or veri.get("download_url") or "").strip()
    notlar = str(veri.get("notlar") or veri.get("notes") or veri.get("body") or "").strip()
    sha256 = str(veri.get("sha256") or "").strip().lower()

    if not uzak_surum or not _gecerli_http_url(indirme_url):
        return None, "Güncelleme dosyasında geçerli sürüm veya indirme adresi bulunamadı."

    mevcut_temiz = (mevcut_surum or "").strip().lstrip("vV")
    if not yeni_surum_var_mi(uzak_surum, mevcut_surum):
        return None, f"Sürüm kontrolü tamamlandı: En güncel sürümü (v{mevcut_temiz}) kullanıyorsunuz."

    bilgi = GuncellemeBilgisi(surum=uzak_surum, url=indirme_url, notlar=notlar, sha256=sha256)
    return bilgi, f"Yeni sürüm (v{uzak_surum}) bulundu. (Mevcut: v{mevcut_temiz})"


def guncelleme_kontrol(
    url: str = SURUM_URL,
    mevcut_surum: str = MEVCUT_SURUM,
    zaman_asimi: float = KONTROL_ZAMAN_ASIMI,
    durum_cb: Callable[[str], None] | None = None,
) -> GuncellemeBilgisi | None:
    """
    Uzak version.json dosyasını kontrol eder.
    Yeni sürüm varsa GuncellemeBilgisi, yoksa None döner.
    İsteğe bağlı durum_cb verilirse anlaşılır durumu bildirir.
    """
    bilgi, mesaj = guncelleme_kontrol_detayli(url, mevcut_surum, zaman_asimi)
    if durum_cb is not None and mesaj:
        try:
            durum_cb(mesaj)
        except Exception:
            pass
    return bilgi


def zip_paketi_cikar(zip_yolu: Path, hedef_dizin: Path | None = None) -> Path:
    """
    İndirilen .zip paketini _guncelleme_tmp klasörüne çıkartır.
    os.walk ile TOKBYS_Bot.exe dosyasının bulunduğu gerçek kök dizini tespit eder
    ve o dizinin tüm içeriğini doğrudan _guncelleme_tmp köküne taşır; kullanıcı verilerini korur.
    """
    zip_yolu = Path(zip_yolu).resolve()
    dizin = Path(hedef_dizin).resolve() if hedef_dizin is not None else zip_yolu.parent
    ham = dizin / f"{GUNCELLEME_TMP_ADI}_ham"
    tmp_dir = dizin / GUNCELLEME_TMP_ADI

    shutil.rmtree(ham, ignore_errors=True)
    shutil.rmtree(tmp_dir, ignore_errors=True)
    ham.mkdir(parents=True, exist_ok=True)
    ham_cozulmus = ham.resolve()

    try:
        with zipfile.ZipFile(zip_yolu, "r") as zf:
            for uye in zf.infolist():
                hedef_oge = (ham_cozulmus / uye.filename).resolve()
                if hedef_oge != ham_cozulmus and ham_cozulmus not in hedef_oge.parents:
                    raise RuntimeError(f"Güvensiz ZIP yolu: {uye.filename}")
            zf.extractall(ham_cozulmus)

        exe_kok: Path | None = None
        for kok, _dizinler, dosyalar in os.walk(ham_cozulmus):
            if any(d.lower() == "tokbys_bot.exe" for d in dosyalar):
                aday = Path(kok)
                if exe_kok is None or len(aday.parts) < len(exe_kok.parts):
                    exe_kok = aday

        if exe_kok is not None:
            kaynak = exe_kok
        else:
            ogeler = [p for p in ham_cozulmus.iterdir() if p.name != "__MACOSX"]
            kaynak = ogeler[0] if (len(ogeler) == 1 and ogeler[0].is_dir()) else ham_cozulmus

        if kaynak == ham_cozulmus:
            ham_cozulmus.rename(tmp_dir)
        else:
            kaynak.rename(tmp_dir)
            shutil.rmtree(ham_cozulmus, ignore_errors=True)

        for korunan in KORUNAN_VERILER:
            hedef_korunan = tmp_dir / korunan
            if hedef_korunan.is_dir():
                shutil.rmtree(hedef_korunan, ignore_errors=True)
            elif hedef_korunan.exists():
                hedef_korunan.unlink()

        if not any(tmp_dir.iterdir()):
            raise RuntimeError("Güncelleme ZIP paketi boş.")
        return tmp_dir
    except Exception:
        shutil.rmtree(ham_cozulmus, ignore_errors=True)
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise


def guncelleme_indir(
    bilgi: GuncellemeBilgisi,
    hedef_dizin: Path | None = None,
    ilerleme_cb: Callable[[int, int], None] | None = None,
    zaman_asimi: float = INDIRME_ZAMAN_ASIMI,
) -> Path:
    """
    Yeni sürüm dosyasını (.zip veya .exe) hedef dizine indirir.
    .zip paketi indirildiyse otomatik olarak _guncelleme_tmp klasörüne çıkartır ve yolunu döner.
    ilerleme_cb(indirilen_bayt, toplam_bayt) çağrılır; toplam bilinmiyorsa 0 gelir.
    """
    if not _gecerli_http_url(bilgi.url):
        raise ValueError("Geçersiz güncelleme indirme adresi.")

    dizin = Path(hedef_dizin) if hedef_dizin is not None else _uygulama_dizini()
    dizin.mkdir(parents=True, exist_ok=True)

    uzak_yol = urlparse(bilgi.url).path.lower()
    zip_mi = uzak_yol.endswith(".zip")
    dosya_adi = "guncelleme_paketi.zip" if zip_mi else "TOKBYS_Bot.exe.yeni"
    hedef = dizin / dosya_adi
    gecici = dizin / f"{dosya_adi}.part"

    istek = urllib.request.Request(
        bilgi.url,
        headers={"User-Agent": f"TOKBYS-Bot/{MEVCUT_SURUM}"},
    )
    try:
        with _urlopen_guvenli(istek, zaman_asimi) as yanit, gecici.open("wb") as cikti:
            toplam_baslik = yanit.headers.get("Content-Length")
            toplam = int(toplam_baslik) if (toplam_baslik and toplam_baslik.isdigit()) else 0
            indirilen = 0
            if ilerleme_cb is not None:
                ilerleme_cb(0, toplam)
            while True:
                parca = yanit.read(64 * 1024)
                if not parca:
                    break
                cikti.write(parca)
                indirilen += len(parca)
                if ilerleme_cb is not None:
                    ilerleme_cb(indirilen, toplam)
        if not gecici.exists() or gecici.stat().st_size == 0:
            raise RuntimeError("İndirilen güncelleme dosyası boş.")
        if bilgi.sha256:
            hesaplanan = dosya_sha256(gecici)
            if hesaplanan != bilgi.sha256.strip().lower():
                raise RuntimeError(
                    "İndirilen güncelleme paketinin SHA-256 doğrulaması başarısız! "
                    "Paket bozuk veya değiştirilmiş olabilir."
                )
        if not zip_mi and zipfile.is_zipfile(gecici):
            hedef = dizin / "guncelleme_paketi.zip"
            zip_mi = True
        os.replace(gecici, hedef)
        if zip_mi:
            return zip_paketi_cikar(hedef, dizin)
        return hedef
    except Exception as e:
        _hata_log_yaz(f"Güncelleme indirilemedi/açılamadı: {e}", dizin=dizin)
        try:
            if gecici.exists():
                gecici.unlink()
        except OSError:
            pass
        raise


def guncelleme_bat_olustur(
    hedef_exe: Path,
    yeni_kaynak: Path,
    bat_yolu: Path | None = None,
    zip_yolu: Path | None = None,
    yeniden_baslat: bool = True,
) -> Path:
    """
    Eski uygulamanın kapanmasını bekleyip (tasklist döngüsü + gerekirse taskkill)
    _guncelleme_tmp içeriğini (--onedir) veya tek .exe'yi yerine koyan,
    geçici dosyaları temizleyen, isteğe bağlı programı başlatan ve kendini imha eden guncelle.bat yazar.
    """
    hedef_exe = Path(hedef_exe).resolve()
    yeni_kaynak = Path(yeni_kaynak).resolve()
    klasor = hedef_exe.parent
    bat = Path(bat_yolu).resolve() if bat_yolu is not None else (klasor / GUNCELLEME_BAT_ADI)

    if yeni_kaynak.is_file() and yeni_kaynak.suffix.lower() == ".zip":
        zip_yolu = yeni_kaynak
        yeni_kaynak = zip_paketi_cikar(yeni_kaynak, klasor)

    bekle_blogu = [
        "set /a SAYAC=0",
        ":BEKLE",
        "timeout /t 1 /nobreak >nul",
        'tasklist /FI "IMAGENAME eq %EXE_ADI%" 2>nul | find /I "%EXE_ADI%" >nul',
        "if not errorlevel 1 (",
        "    set /a SAYAC+=1",
        "    if %SAYAC% LSS 4 goto BEKLE",
        '    taskkill /F /IM "%EXE_ADI%" >nul 2>&1',
        "    timeout /t 1 /nobreak >nul",
        ")",
    ]
    baslat_satiri = ['start "" /D "%HEDEF_DIR%" "%EXE_ADI%"'] if yeniden_baslat else []

    if yeni_kaynak.is_dir():
        sil_zip = Path(zip_yolu).resolve() if zip_yolu is not None else (klasor / "guncelleme_paketi.zip")
        satirlar = [
            "@echo off",
            "chcp 65001 >nul",
            f'set "HEDEF_EXE={hedef_exe}"',
            f'set "EXE_ADI={hedef_exe.name}"',
            f'set "KAYNAK_DIR={yeni_kaynak}"',
            f'set "HEDEF_DIR={klasor}"',
            f'set "YENI_ZIP={sil_zip}"',
            *bekle_blogu,
            "set /a KOPYA_DENEME=0",
            ":KOPYALA",
            'xcopy /E /Y /I /H /R "%KAYNAK_DIR%\\*" "%HEDEF_DIR%\\" >nul 2>&1',
            "if errorlevel 1 (",
            "    set /a KOPYA_DENEME+=1",
            "    if %KOPYA_DENEME% LSS 3 (",
            "        timeout /t 1 /nobreak >nul",
            "        goto KOPYALA",
            "    )",
            "    goto BITIR",
            ")",
            'if exist "%KAYNAK_DIR%" rmdir /s /q "%KAYNAK_DIR%" >nul 2>&1',
            'if exist "%YENI_ZIP%" del /f /q "%YENI_ZIP%" >nul 2>&1',
            ":BITIR",
            *baslat_satiri,
            'del /f /q "%~f0" >nul 2>&1',
            "",
        ]
    else:
        satirlar = [
            "@echo off",
            "chcp 65001 >nul",
            f'set "HEDEF_EXE={hedef_exe}"',
            f'set "EXE_ADI={hedef_exe.name}"',
            f'set "YENI_EXE={yeni_kaynak}"',
            f'set "HEDEF_DIR={klasor}"',
            *bekle_blogu,
            'del /f /q "%HEDEF_EXE%" >nul 2>&1',
            'move /y "%YENI_EXE%" "%HEDEF_EXE%" >nul 2>&1',
            *baslat_satiri,
            'del /f /q "%~f0" >nul 2>&1',
            "",
        ]

    bat.write_text("\r\n".join(satirlar), encoding="utf-8")
    return bat


def bat_calistir(bat_yolu: Path) -> subprocess.Popen:
    """guncelle.bat dosyasını konsol penceresi açmadan arka planda başlatır."""
    bayrak = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return subprocess.Popen(
        ["cmd.exe", "/c", str(Path(bat_yolu).resolve())],
        cwd=str(Path(bat_yolu).resolve().parent),
        creationflags=bayrak,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )

"""
TOKBYS Bot — Onaylı Otomatik GitHub Yayın / Release Yardımcısı.

Kullanım:
    py yayinla.py 1.0.4 --notlar "Akıllı sekme bağlantısı ve sade hata mesajları"

Kullanıcı açıkça onay vermeden GitHub API üzerinden hiçbir Release açmaz,
dosya yüklemez veya repodaki version.json dosyasını değiştirmez.
Sistemde 'git' veya 'gh' kurulu olmasa dahi doğrudan GitHub REST API ile çalışır.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from updater import KORUNAN_VERILER, MEVCUT_SURUM, dosya_sha256

KAYNAK_DOSYALAR = (
    "app.py",
    "browser.py",
    "parser.py",
    "maas_parser.py",
    "ayarlar.py",
    "updater.py",
    "yayinla.py",
    "sahte_fis.py",
    "derle.bat",
    "PROJE_HARITASI.md",
    "test_parser.py",
    "test_th.py",
    "test_kom.py",
    "test_takip.py",
    "test_maas.py",
    "test_updater.py",
)

GITHUB_REPO = "umutmtal319-pixel/TOKBYS_Bot"
HARIC_DOSYALAR = (
    set(KORUNAN_VERILER)
    | {
        "guncelleme_hata.log",
        "guncelle.bat",
        "guncelleme_paketi.zip",
        ".github_token",
        "github_token.txt",
        ".env",
    }
)


def sonraki_surum(mevcut: str = MEVCUT_SURUM) -> str:
    parcalar = [int(x) for x in re.findall(r"\d+", mevcut or "1.0.0")[:3]]
    while len(parcalar) < 3:
        parcalar.append(0)
    parcalar[2] += 1
    return f"{parcalar[0]}.{parcalar[1]}.{parcalar[2]}"


def version_json_icerigi(
    surum: str,
    notlar: str = "",
    repo: str = GITHUB_REPO,
    sha256: str = "",
) -> dict[str, str]:
    temiz = surum.strip().lstrip("vV")
    etiket = f"v{temiz}"
    veri = {
        "version": temiz,
        "url": f"https://github.com/{repo}/releases/download/{etiket}/TOKBYS_Bot.zip",
        "notlar": (notlar or "").strip(),
    }
    if sha256:
        veri["sha256"] = sha256.strip().lower()
    return veri


def degisen_dosyalari_al(kok: Path) -> list[str]:
    try:
        git_yol = shutil.which("git")
        if not git_yol:
            return []
        res = subprocess.run(
            [git_yol, "status", "--short"],
            cwd=str(kok),
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            return []
        return [s.rstrip() for s in res.stdout.splitlines() if s.strip()]
    except (FileNotFoundError, OSError):
        return []


def surum_guncelle(updater_yolu: Path, yeni_surum: str) -> None:
    temiz = yeni_surum.strip().lstrip("vV")
    if not re.fullmatch(r"\d+\.\d+\.\d+", temiz):
        raise ValueError(f"Geçersiz sürüm formatı (ör. 1.0.4): {yeni_surum!r}")
    metin = updater_yolu.read_text(encoding="utf-8")
    yeni_metin, sayi = re.subn(
        r'(?m)^MEVCUT_SURUM\s*=\s*"[^"]+"',
        f'MEVCUT_SURUM = "{temiz}"',
        metin,
        count=1,
    )
    if sayi != 1:
        raise RuntimeError("updater.py içinde MEVCUT_SURUM satırı bulunamadı.")
    updater_yolu.write_text(yeni_metin, encoding="utf-8")


def dagitim_zip_olustur(dist_klasor: Path, cikti_zip: Path) -> Path:
    """
    dist\\TOKBYS_Bot içindeki TOKBYS_Bot.exe ve _internal öğelerini doğrudan
    arşiv köküne sıkıştırır; kullanıcı ayar/profil dosyalarını kesinlikle hariç tutar.
    """
    dist_klasor = Path(dist_klasor).resolve()
    exe_yol = dist_klasor / "TOKBYS_Bot.exe"
    internal_yol = dist_klasor / "_internal"
    if not exe_yol.is_file():
        raise FileNotFoundError(f"Derlenen TOKBYS_Bot.exe bulunamadı: {exe_yol}")
    if not internal_yol.is_dir():
        raise FileNotFoundError(f"Derlenen _internal klasörü bulunamadı: {internal_yol}")

    cikti_zip = Path(cikti_zip).resolve()
    if cikti_zip.exists():
        cikti_zip.unlink()

    with zipfile.ZipFile(cikti_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.write(exe_yol, arcname="TOKBYS_Bot.exe")
        for dosya in sorted(internal_yol.rglob("*")):
            if not dosya.is_file():
                continue
            goreli = dosya.relative_to(dist_klasor)
            if goreli.parts and goreli.parts[0] in HARIC_DOSYALAR:
                continue
            zf.write(dosya, arcname=goreli.as_posix())

    return cikti_zip


def yayin_ozeti_olustur(kok: Path, surum: str, notlar: str = "") -> tuple[str, dict[str, str]]:
    veri = version_json_icerigi(surum, notlar)
    degisenler = degisen_dosyalari_al(kok)
    satirlar = [
        "=== YAYIN ÖNİZLEMESİ ===",
        f"Hedef Sürüm : v{veri['version']}",
        f"GitHub Repo : {GITHUB_REPO}",
        "",
        "Değişen Dosyalar:",
        *(f"  {d}" for d in (degisenler or ["(git değişikliği algılanmadı)"])),
        "",
        "Yeni version.json İçeriği:",
        json.dumps(veri, ensure_ascii=False, indent=2),
        "========================",
    ]
    return "\n".join(satirlar), veri


# ============================================================================
# GitHub REST API Entegrasyonu (git/gh gerektirmez)
# ============================================================================

def _ssl_baglami():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        pass
    try:
        return ssl.create_default_context()
    except Exception:
        return ssl._create_unverified_context()


def github_token_al(kok: Path, input_fonk=input) -> str:
    """
    Token'ı sırayla:
    1. GITHUB_TOKEN veya GH_TOKEN ortam değişkeninden
    2. .github_token veya github_token.txt dosyasından
    3. .env dosyasından okur.
    Bulunamazsa kullanıcıdan girmesini ister ve tercihine göre .github_token dosyasına kaydeder.
    """
    for env_ad in ("GITHUB_TOKEN", "GH_TOKEN"):
        val = os.environ.get(env_ad)
        if val and val.strip():
            return val.strip()

    for dosya_ad in (".github_token", "github_token.txt"):
        f = kok / dosya_ad
        if f.is_file():
            val = f.read_text(encoding="utf-8").strip()
            if val:
                return val

    env_f = kok / ".env"
    if env_f.is_file():
        for satir in env_f.read_text(encoding="utf-8").splitlines():
            s = satir.strip()
            if s.startswith("GITHUB_TOKEN=") or s.startswith("GH_TOKEN="):
                val = s.split("=", 1)[1].strip().strip('"\'')
                if val:
                    return val

    print("\nGitHub API ile doğrudan yayınlamak için bir Personal Access Token (PAT) gereklidir.")
    print("Token için gereken izinler: 'repo' (veya 'contents:write' + 'releases').")
    token = (input_fonk("GitHub Personal Access Token (PAT): ") or "").strip()
    if not token:
        raise ValueError("GitHub token girilmedi. Yayınlama iptal edildi.")

    kaydet = (
        input_fonk("Bu token sonraki kullanımlar için .github_token dosyasına kaydedilsin mi? (evet/hayır): ")
        or ""
    ).strip().lower()
    if kaydet in ("e", "evet"):
        (kok / ".github_token").write_text(token + "\n", encoding="utf-8")
        gi_f = kok / ".gitignore"
        gi_metin = gi_f.read_text(encoding="utf-8") if gi_f.is_file() else ""
        ekler = [ad for ad in (".github_token", "github_token.txt") if ad not in gi_metin]
        if ekler:
            yeni_gi = (gi_metin.rstrip() + "\n" + "\n".join(ekler) + "\n").lstrip()
            gi_f.write_text(yeni_gi, encoding="utf-8")
        print("Token .github_token dosyasına kaydedildi ve .gitignore dosyasına eklendi.")

    return token


def github_api_istek(
    url: str,
    token: str,
    method: str = "GET",
    veri: bytes | None = None,
    icerik_turu: str = "application/json",
) -> tuple[int, dict | list | bytes]:
    """GitHub REST API isteği yapar; status code ve JSON/bytes yanıt döner."""
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "TOKBYS-Bot-Publisher",
    }
    if veri is not None and icerik_turu:
        headers["Content-Type"] = icerik_turu

    req = urllib.request.Request(url, data=veri, headers=headers, method=method)
    ctx = _ssl_baglami()

    try:
        with urllib.request.urlopen(req, context=ctx, timeout=120) as resp:
            kod = getattr(resp, "status", getattr(resp, "code", 200))
            yanit_bayt = resp.read()
    except urllib.error.HTTPError as e:
        kod = e.code
        yanit_bayt = e.read()
    except urllib.error.URLError as e:
        if "CERTIFICATE_VERIFY_FAILED" in str(e):
            ctx_unverified = ssl._create_unverified_context()
            with urllib.request.urlopen(req, context=ctx_unverified, timeout=120) as resp:
                kod = getattr(resp, "status", getattr(resp, "code", 200))
                yanit_bayt = resp.read()
        else:
            raise

    try:
        return kod, json.loads(yanit_bayt.decode("utf-8"))
    except Exception:
        return kod, yanit_bayt


def github_release_olustur_veya_al(
    repo: str,
    token: str,
    etiket: str,
    surum_notlari: str = "",
) -> dict:
    """GitHub Release oluşturur; etiket zaten varsa mevcut Release nesnesini döner."""
    url = f"https://api.github.com/repos/{repo}/releases"
    govde = json.dumps({
        "tag_name": etiket,
        "name": f"TOKBYS Bot {etiket}",
        "body": surum_notlari or f"TOKBYS Bot {etiket} sürümü.",
        "draft": False,
        "prerelease": False,
    }).encode("utf-8")

    kod, yanit = github_api_istek(url, token, method="POST", veri=govde)
    if kod in (200, 201) and isinstance(yanit, dict):
        return yanit

    # Release veya etiket zaten varsa mevcut release'i çek
    tag_url = f"https://api.github.com/repos/{repo}/releases/tags/{etiket}"
    kod_tag, yanit_tag = github_api_istek(tag_url, token, method="GET")
    if kod_tag == 200 and isinstance(yanit_tag, dict):
        return yanit_tag

    mesaj = yanit.get("message", str(yanit)) if isinstance(yanit, dict) else str(yanit)
    raise RuntimeError(f"GitHub Release oluşturulamadı (HTTP {kod}): {mesaj}")


def github_asset_yukle(
    upload_url: str,
    token: str,
    zip_yolu: Path,
    repo: str = GITHUB_REPO,
    release_id: int | None = None,
) -> dict:
    """TOKBYS_Bot.zip dosyasını ilgili Release'in upload_url adresine yükler."""
    zip_yolu = Path(zip_yolu)
    dosya_adi = zip_yolu.name

    # Aynı isimde önceki bir asset varsa çakışmayı önlemek için sil
    if repo and release_id:
        assets_url = f"https://api.github.com/repos/{repo}/releases/{release_id}/assets"
        kod_a, yanit_a = github_api_istek(assets_url, token, method="GET")
        if kod_a == 200 and isinstance(yanit_a, list):
            for asset in yanit_a:
                if isinstance(asset, dict) and asset.get("name") == dosya_adi:
                    sil_url = asset.get("url")
                    if sil_url:
                        github_api_istek(sil_url, token, method="DELETE")

    temiz_upload = upload_url.split("{")[0]
    hedef_url = f"{temiz_upload}?name={dosya_adi}"
    baytlar = zip_yolu.read_bytes()

    kod, yanit = github_api_istek(
        hedef_url,
        token,
        method="POST",
        veri=baytlar,
        icerik_turu="application/zip",
    )
    if kod in (200, 201) and isinstance(yanit, dict):
        return yanit

    mesaj = yanit.get("message", str(yanit)) if isinstance(yanit, dict) else str(yanit)
    raise RuntimeError(f"ZIP dosyası GitHub Release'e yüklenemedi (HTTP {kod}): {mesaj}")


def github_version_json_guncelle(
    repo: str,
    token: str,
    version_veri: dict,
    etiket: str,
) -> dict:
    """GitHub reposundaki version.json dosyasını REST API ile günceller."""
    contents_url = f"https://api.github.com/repos/{repo}/contents/version.json"

    # 1. Mevcut dosyanın sha değerini al
    kod_get, yanit_get = github_api_istek(contents_url, token, method="GET")
    mevcut_sha = None
    if kod_get == 200 and isinstance(yanit_get, dict):
        mevcut_sha = yanit_get.get("sha")

    # 2. Yeni içeriği Base64 kodla
    json_metin = json.dumps(version_veri, ensure_ascii=False, indent=2) + "\n"
    icerik_b64 = base64.b64encode(json_metin.encode("utf-8")).decode("ascii")

    put_govde = {
        "message": f"Yayın {etiket}: version.json güncellemesi",
        "content": icerik_b64,
    }
    if mevcut_sha:
        put_govde["sha"] = mevcut_sha

    kod_put, yanit_put = github_api_istek(
        contents_url,
        token,
        method="PUT",
        veri=json.dumps(put_govde).encode("utf-8"),
        icerik_turu="application/json",
    )
    if kod_put in (200, 201) and isinstance(yanit_put, dict):
        return yanit_put

    mesaj = yanit_put.get("message", str(yanit_put)) if isinstance(yanit_put, dict) else str(yanit_put)
    raise RuntimeError(f"version.json repoda güncellenemedi (HTTP {kod_put}): {mesaj}")


def github_yayinla_api(
    kok: Path,
    zip_yolu: Path,
    veri: dict,
    token: str,
    repo: str = GITHUB_REPO,
) -> None:
    """Tüm GitHub API yayınlama adımlarını sırayla icra eder."""
    etiket = f"v{veri['version']}"

    print(f"[1/3] GitHub Release ({etiket}) oluşturuluyor...")
    release = github_release_olustur_veya_al(repo, token, etiket, veri.get("notlar", ""))

    print(f"[2/3] {zip_yolu.name} GitHub Release'e yükleniyor...")
    upload_url = release.get("upload_url", "")
    release_id = release.get("id")
    github_asset_yukle(upload_url, token, zip_yolu, repo=repo, release_id=release_id)

    print("[3/3] version.json GitHub reposunda güncelleniyor...")
    github_version_json_guncelle(repo, token, veri, etiket)

    print("GitHub yayını ve version.json güncellemesi tamamlandı.")


def github_kaynak_yedekle(
    kok: Path,
    repo: str,
    token: str,
    etiket: str,
    dosyalar: tuple[str, ...] = KAYNAK_DOSYALAR,
) -> int:
    """Kaynak .py/test/belge dosyalarını GitHub reposuna yedekler; değişmeyen dosyaları atlar."""
    guncellenen = 0
    for ad in dosyalar:
        yol = kok / ad
        if not yol.is_file():
            continue
        ham = yol.read_bytes()
        blob_sha = hashlib.sha1(f"blob {len(ham)}\0".encode("ascii") + ham).hexdigest()
        contents_url = f"https://api.github.com/repos/{repo}/contents/{ad}"
        kod_get, yanit_get = github_api_istek(contents_url, token, method="GET")
        mevcut_sha = yanit_get.get("sha") if (kod_get == 200 and isinstance(yanit_get, dict)) else None
        if mevcut_sha == blob_sha:
            continue
        govde = {
            "message": f"Kaynak yedek: {etiket} ({ad})",
            "content": base64.b64encode(ham).decode("ascii"),
            "branch": "main",
        }
        if mevcut_sha:
            govde["sha"] = mevcut_sha
        kod_put, yanit_put = github_api_istek(
            contents_url,
            token,
            method="PUT",
            veri=json.dumps(govde).encode("utf-8"),
            icerik_turu="application/json",
        )
        if kod_put not in (200, 201):
            mesaj = yanit_put.get("message", str(yanit_put)) if isinstance(yanit_put, dict) else str(yanit_put)
            raise RuntimeError(f"Kaynak dosya yedeklenemedi ({ad}, HTTP {kod_put}): {mesaj}")
        guncellenen += 1
    return guncellenen


def yayinla_calistir(
    kok: Path,
    surum: str,
    notlar: str = "",
    onay_fonk=input,
    token: str | None = None,
    kaynak_yedekle: bool = False,
) -> int:
    kok = Path(kok).resolve()
    ozet, veri = yayin_ozeti_olustur(kok, surum, notlar)
    print(ozet)

    etiket = f"v{veri['version']}"

    # 1) updater.py sürümünü güncelle ve derle.bat çalıştır
    surum_guncelle(kok / "updater.py", veri["version"])
    derle_bat = kok / "derle.bat"
    if not derle_bat.exists():
        raise FileNotFoundError(f"derle.bat bulunamadı: {derle_bat}")
    print("[1/3] derle.bat çalıştırılıyor...")
    env = dict(os.environ, NO_PAUSE="1", PYTHON=sys.executable)
    res = subprocess.run(["cmd.exe", "/c", str(derle_bat), "--nopause"], cwd=str(kok), env=env, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError("derle.bat derleme sırasında hata verdi.")

    # 2) TOKBYS_Bot.zip oluştur ve SHA-256 hesapla
    print("[2/3] TOKBYS_Bot.zip hazırlanıyor...")
    zip_yolu = dagitim_zip_olustur(kok / "dist" / "TOKBYS_Bot", kok / "TOKBYS_Bot.zip")
    veri["sha256"] = dosya_sha256(zip_yolu)

    # 3) Yerel version.json güncelle
    json_icerik = json.dumps(veri, ensure_ascii=False, indent=2) + "\n"
    (kok / "version.json").write_text(json_icerik, encoding="utf-8")

    # Tek Onay Sorusu
    soru = f"\nPaket hazır ({etiket}). GitHub Release ve version.json güncellemesini şimdi otomatik göndereyim mi? (evet/hayır): "
    cevap = (onay_fonk(soru) or "").strip().lower()
    if cevap not in ("e", "evet"):
        print(f"GitHub gönderimi yapılmadı. Yerel paket hazır: {zip_yolu}")
        return 1

    # Token al ve GitHub REST API ile doğrudan yayınla
    if not token:
        token = github_token_al(kok, input_fonk=onay_fonk)

    github_yayinla_api(kok, zip_yolu, veri, token, repo=GITHUB_REPO)
    if kaynak_yedekle:
        n_yedek = github_kaynak_yedekle(kok, GITHUB_REPO, token, etiket)
        print(f"Kaynak kod yedeği tamamlandı ({n_yedek} dosya güncellendi).")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TOKBYS Bot onaylı GitHub yayın aracı")
    parser.add_argument("surum", nargs="?", default=MEVCUT_SURUM, help=f"Hedef sürüm (varsayılan: {MEVCUT_SURUM})")
    parser.add_argument("--notlar", default="", help="Sürüm notları")
    parser.add_argument("--token", default=None, help="GitHub Personal Access Token (opsiyonel)")
    parser.add_argument("-y", "--evet", "--onayla", action="store_true", help="Onay sormadan doğrudan yayınla")
    parser.add_argument("--kaynak-yedekleme", action="store_true", help="Kaynak .py dosyalarını repoya yedekleme")
    args = parser.parse_args(argv)
    notlar = args.notlar or f"TOKBYS Bot v{args.surum} sürümü."
    onay_fonk = (lambda _s: "evet") if args.evet else input
    return yayinla_calistir(
        Path(__file__).resolve().parent,
        args.surum,
        notlar,
        onay_fonk=onay_fonk,
        token=args.token,
        kaynak_yedekle=not args.kaynak_yedekleme,
    )


if __name__ == "__main__":
    sys.exit(main())

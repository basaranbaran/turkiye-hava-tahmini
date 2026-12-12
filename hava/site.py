"""Web sayfası için canlı tahmin verisini üretir.

Sayfadaki istasyonların sıcaklık tahminini (TimesFM 3.0 + NWP) ve ham NWP hava durumu
alanlarını `web/data/tahmin.json` dosyasına yazar. Sayfa bu dosyayı okur.

Çalıştırma:
    uv run python -m hava.site          # yalnız veriyi üretir
    uv run python -m hava.site --sun    # veriyi üretir, sonra sayfayı yayınlar
"""

from __future__ import annotations

import argparse
import functools
import http.server
import json
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pandas as pd

from hava import haftalik, modeller, veri
from hava.istasyonlar import SITE_ISTASYONLARI
from hava.tahmin import BANT_NOTU, ILERI_GUN, CanliSonuc, canli_tahmin, istasyon_adi

KOK = Path(__file__).resolve().parent.parent
WEB = KOK / "web"
VERI_DOSYASI = WEB / "data" / "tahmin.json"
KARSILASTIRMA_ADI = "karsilastirma.json"  # tahmin dosyasıyla aynı klasörde
KARSILASTIRMA_GUN = 7
YONTEM = "TimesFM 3.0 + NWP"
GECMIS_SAAT = 24  # sayfada gösterilen geçmiş ölçüm, saat
IEM_BEKLEME = 6.0  # saniye; ölçüm arşivi art arda istekleri sınırlar
PORT = 5180


def _sayi(deger: object, basamak: int = 1) -> float | None:
    """Sayıyı yuvarlar. Eksik değeri JSON için None yapar."""
    return None if pd.isna(deger) else round(float(deger), basamak)  # type: ignore[arg-type]


def _tam(deger: object) -> int | None:
    """Tam sayıya çevirir. Eksik değeri JSON için None yapar."""
    return None if pd.isna(deger) else int(deger)  # type: ignore[arg-type]


def _zaman(damga: pd.Timestamp | datetime) -> str:
    """UTC zamanı ISO 8601 biçiminde yazar."""
    return damga.strftime("%Y-%m-%dT%H:%MZ")


def istasyon_kaydi(sonuc: CanliSonuc, ek: pd.DataFrame) -> dict[str, object]:
    """Bir istasyonun sayfa verisini kurar.

    `s`, `alt`, `ust` TimesFM 3.0 + NWP sıcaklık tahmini ve %10-%90 bandıdır.
    `nwp` ham NWP sıcaklığıdır. `kod`, `yo`, `y`, `r`, `gunduz` ham NWP alanlarıdır.
    """
    girdi = sonuc.girdi
    ek = ek.reindex(girdi.saatler)
    saatlik = [
        {
            "t": _zaman(zaman),
            "s": _sayi(satir.tahmin),
            "alt": _sayi(satir.alt_p10),
            "ust": _sayi(satir.ust_p90),
            "nwp": _sayi(satir.nwp_ham),
            "kod": _tam(hava.hava_kodu),
            "yo": _tam(hava.yagis_olasiligi),
            "y": _sayi(hava.yagis),
            "r": _sayi(hava.ruzgar),
            "gunduz": _tam(hava.gunduz),
        }
        for zaman, satir, hava in zip(
            girdi.saatler,
            sonuc.saatlik.itertuples(index=False),
            ek.itertuples(index=False),
            strict=True,
        )
    ]
    son = girdi.son_olcum
    gecmis_saatler = pd.date_range(end=son, periods=GECMIS_SAAT, freq="h")
    gecmis = [
        {"t": _zaman(zaman), "s": _sayi(deger)}
        for zaman, deger in sonuc.olcum.reindex(gecmis_saatler).items()
    ]
    ruzgar = sonuc.ruzgar.reindex(gecmis_saatler).dropna()
    ad = istasyon_adi(sonuc.kod)
    return {
        "kod": sonuc.kod,
        "ad": ad,
        "sehir": ad.split()[0],
        "enlem": sonuc.konum.enlem,
        "boylam": sonuc.konum.boylam,
        "son_olcum": {
            "t": _zaman(son),
            "s": _sayi(sonuc.olcum[son]),
            "r": _sayi(ruzgar.iloc[-1]) if len(ruzgar) else None,
        },
        "gecmis": gecmis,
        "saatlik": saatlik,
    }


def uret(cikti: Path, baglam: int = 2048, ufuk: int = 168) -> dict[str, object]:
    """Bütün istasyonların tahminini üretir ve JSON dosyasına yazar."""
    tahminci = modeller.TimesFMTahminci()
    kayitlar: list[dict[str, object]] = []
    for sira, istasyon in enumerate(SITE_ISTASYONLARI):
        if sira:
            time.sleep(IEM_BEKLEME)
        try:
            sonuc = canli_tahmin(istasyon.kod, baglam, ufuk, tahminci)
            ek = veri.nwp_ek_canli(sonuc.konum, ILERI_GUN)
        except (RuntimeError, ValueError) as hata:
            print(f"UYARI: {istasyon.kod} atlandı: {hata}")
            continue
        kayitlar.append(istasyon_kaydi(sonuc, ek))
        print(f"{istasyon.kod} {istasyon.ad}: tamam")
    if not kayitlar:
        raise SystemExit("Hata: hiçbir istasyon için tahmin üretilemedi.")
    belge: dict[str, object] = {
        "uretildi": _zaman(datetime.now(UTC)),
        "yontem": YONTEM,
        "bant_notu": BANT_NOTU,
        "istasyonlar": kayitlar,
    }
    cikti.parent.mkdir(parents=True, exist_ok=True)
    cikti.write_text(json.dumps(belge, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    print(f"Veri yazıldı: {cikti.relative_to(KOK)}")
    karsilastirma_guncelle(cikti.with_name(KARSILASTIRMA_ADI), tahminci, baglam)
    return belge


def karsilastirma_guncel_mi(yol: Path, son_gun: date) -> bool:
    """Karşılaştırma dosyası `son_gun` ile biten haftayı içeriyorsa doğru döner."""
    try:
        kayit = json.loads(yol.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    ilk_gun = son_gun - timedelta(days=KARSILASTIRMA_GUN - 1)
    return (
        isinstance(kayit, dict)
        and kayit.get("surum") == haftalik.WEB_KAYIT_SURUMU
        and kayit.get("son_gun") == son_gun.isoformat()
        and kayit.get("ilk_gun") == ilk_gun.isoformat()
    )


def karsilastirma_guncelle(
    cikti: Path, tahminci: modeller.TimesFMTahminci, baglam: int = 2048
) -> None:
    """Son 7 tam günün karşılaştırmasını üretir. Dosya güncelse yeniden üretmez.

    Karşılaştırma üretilemezse sayfa tahmini göstermeye devam eder; bölüm eski kalır.
    """
    simdi = datetime.now(UTC)
    dun = simdi.date() - timedelta(days=1)
    if karsilastirma_guncel_mi(cikti, dun):
        print(f"Karşılaştırma verisi güncel: {cikti.relative_to(KOK)}")
        return
    hedefler = haftalik.hedef_gunleri(dun, KARSILASTIRMA_GUN)
    print(f"Karşılaştırma üretiliyor: {hedefler[0]} .. {hedefler[-1]}")
    time.sleep(IEM_BEKLEME)
    try:
        haftalar = haftalik.hesapla(hedefler, baglam, tahminci)
    except (RuntimeError, ValueError, OSError) as hata:
        print(f"UYARI: karşılaştırma üretilemedi: {hata}")
        return
    kayit = haftalik.web_kaydi(haftalar, hedefler, simdi)
    cikti.write_text(json.dumps(kayit, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    print(f"Veri yazıldı: {cikti.relative_to(KOK)}")


def yayinla(klasor: Path, port: int) -> None:
    """Sayfayı yerel bir sunucuda yayınlar. Ctrl+C ile durur."""
    isleyici = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(klasor))
    try:
        sunucu = http.server.ThreadingHTTPServer(("127.0.0.1", port), isleyici)
    except OSError:
        raise SystemExit(
            f"Hata: {port} portu kullanımda. Sayfa zaten açık olabilir: http://localhost:{port}. "
            "Başka bir port için --port kullan."
        ) from None
    with sunucu:
        print(f"Sayfa: http://localhost:{port}  (durdurmak için Ctrl+C)")
        try:
            sunucu.serve_forever()
        except KeyboardInterrupt:
            print("\nSunucu durdu.")


if __name__ == "__main__":
    ayrici = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ayrici.add_argument("--sun", action="store_true", help="veriyi ürettikten sonra sayfayı yayınla")
    ayrici.add_argument("--port", type=int, default=PORT)
    secim = ayrici.parse_args()
    uret(VERI_DOSYASI)
    if secim.sun:
        yayinla(WEB, secim.port)

"""Canlı tahmin: bir istasyon için önümüzdeki 7 günün saatlik sıcaklık tahmini.

Yöntem: TimesFM 3.0 + NWP. Girdi, istasyonun son ölçümleri ve Open-Meteo tahminidir.

Çalıştırma:
    uv run python -m hava.tahmin --istasyon LTFM

Geçmiş bir gün için tahmin ve ölçümle karşılaştırma:
    uv run python -m hava.tahmin --istasyon LTFM --tarih 2026-11-10
"""

from __future__ import annotations

import argparse
import io
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from hava import modeller, veri
from hava.istasyonlar import SITE_ISTASYONLARI

KOK = Path(__file__).resolve().parent.parent
YEREL_DILIM = "Europe/Istanbul"
GECMIS_GUN = 92  # 2048 saatlik bağlam için yeterli
ILERI_GUN = 10
BAYAT_OLCUM_SAAT = 3
HIZALAMA_PENCERESI = 720  # saat; NWP öngörü günlerini hizalamak için gereken geçmiş
EN_UZUN_UFUK = 168  # saat; arşivde en çok 7 gün önce yayımlanmış tahmin var
GECMIS_NOTU = (
    "Not: tek bir günün sonucu genel doğruluğu göstermez. "
    "Genel sonuç için geriye dönük teste bak."
)
# Geriye dönük testte ölçülen kapsama (beklenen %80): 1-3. gün %76-81, 4. gün %71, 5-7. gün %59-63.
BANT_NOTU = "Not: bant ilk 3 gün güvenilirdir. 5. günden sonra dardır (testte ölçümün %59-63'ünü kapsadı)."


@dataclass(frozen=True)
class CanliGirdi:
    """Model girdisi. Bütün zamanlar UTC'dir."""

    saatler: pd.DatetimeIndex  # tahmin edilen saatler, uzunluk ufuk
    baglam: np.ndarray  # (baglam,), boşluklar doldurulmuş ölçüm
    ortak: np.ndarray  # (baglam + ufuk,), NWP ortak değişkeni
    nwp: np.ndarray  # (ufuk,), ham NWP tahmini
    son_olcum: pd.Timestamp
    olcum: np.ndarray | None = None  # (ufuk,), yalnız geçmiş gün tahmininde; eksik saat NaN


def girdi_hazirla(olcum: pd.Series, nwp: pd.DataFrame, baglam: int, ufuk: int) -> CanliGirdi:
    """Ölçüm serisinden ve NWP tablosundan model girdisini kurar.

    Tahmin, son ölçümden sonraki saatte başlar. Ortak değişkenin geçmiş kısmı
    1 gün önce yayımlanmış tahmindir (g1). Gelecek kısmı en güncel tahmindir (g0).
    """
    son_olcum = olcum.last_valid_index()
    if son_olcum is None:
        raise ValueError("Ölçüm serisi boş.")
    baslangic = son_olcum + pd.Timedelta(hours=1)
    gecmis = pd.date_range(end=son_olcum, periods=baglam, freq="h")
    gelecek = pd.date_range(start=baslangic, periods=ufuk, freq="h")

    olcumler = olcum.reindex(gecmis).to_numpy(dtype=np.float64)
    if np.isnan(olcumler).mean() > 0.10:
        raise ValueError("Son ölçümlerin %10'undan fazlası eksik. Tahmin üretilmedi.")
    nwp_gecmis = nwp["g1"].reindex(gecmis).to_numpy(dtype=np.float64)
    if np.isnan(nwp_gecmis).mean() > 0.02:
        raise ValueError("Geçmiş NWP verisi eksik. Tahmin üretilmedi.")
    nwp_gelecek = nwp["g0"].reindex(gelecek).to_numpy(dtype=np.float64)
    if np.isnan(nwp_gelecek).any():
        raise ValueError("NWP tahmini ufkun tamamını kapsamıyor. Tahmin üretilmedi.")

    return CanliGirdi(
        saatler=gelecek,
        baglam=veri.bosluk_doldur(olcumler),
        ortak=np.concatenate([veri.bosluk_doldur(nwp_gecmis), nwp_gelecek]),
        nwp=nwp_gelecek,
        son_olcum=son_olcum,
    )


def gecmis_girdi_hazirla(
    olcum: pd.Series, nwp: pd.DataFrame, tarih: date, baglam: int, ufuk: int
) -> CanliGirdi:
    """Geçmiş bir gün için model girdisini kurar. Tahmin `tarih` günü 00:00 UTC'de başlar.

    Yalnız o andan önceki ölçüm kullanılır. Ufkun k. günü için k gün önce yayımlanmış
    NWP tahmini kullanılır ve geçmiş kısmın (g1) düzeyine hizalanır. Kural, geriye
    dönük testteki kuralın aynısıdır. `olcum` alanı ufuktaki ölçümdür.
    """
    if not modeller.GUN_SAAT <= ufuk <= EN_UZUN_UFUK:
        raise ValueError(f"Geçmiş gün tahmininde ufuk 24 ile {EN_UZUN_UFUK} saat arasında olmalı.")
    geri = max(baglam, HIZALAMA_PENCERESI)
    baslangic = pd.Timestamp(tarih)
    eksen = pd.date_range(
        start=baslangic - pd.Timedelta(hours=geri), periods=geri + ufuk, freq="h"
    )
    olcumler = olcum.reindex(eksen).to_numpy(dtype=np.float64)
    gecmis_olcum = olcumler[geri - baglam : geri]
    if np.isnan(gecmis_olcum).mean() > 0.10:
        raise ValueError(
            "Seçilen günden önceki ölçümlerin %10'undan fazlası eksik. Tahmin üretilmedi."
        )
    sutunlar = [f"g{gun}" for gun in veri.ONGORU_GUNLERI]
    nwp_gunleri = nwp[sutunlar].reindex(eksen).to_numpy(dtype=np.float64).T
    if np.isnan(nwp_gunleri[0, geri - baglam : geri]).mean() > 0.02:
        raise ValueError("Geçmiş NWP verisi eksik. Tahmin üretilmedi.")
    ham = modeller.nwp_dik(nwp_gunleri, geri, ufuk)
    if np.isnan(ham).any():
        raise ValueError("NWP arşivi seçilen günün ufkunu kapsamıyor. Tahmin üretilmedi.")
    ortak = modeller.ortak_degisken_dizisi(nwp_gunleri, geri, baglam, ufuk, hizala=True)
    return CanliGirdi(
        saatler=eksen[geri:],
        baglam=veri.bosluk_doldur(gecmis_olcum),
        ortak=veri.bosluk_doldur(ortak),
        nwp=ham,
        son_olcum=eksen[geri - baglam : geri][~np.isnan(gecmis_olcum)][-1],
        olcum=olcumler[geri:],
    )


def saatlik_tablo(girdi: CanliGirdi, yuzdelik: np.ndarray) -> pd.DataFrame:
    """(ufuk, 9) yüzdelik çıktısını saatlik tahmin tablosuna çevirir.

    Girdide ölçüm varsa (geçmiş gün tahmini) `olcum` sütununu da ekler.
    """
    yerel = girdi.saatler.tz_localize("UTC").tz_convert(YEREL_DILIM).tz_localize(None)
    tablo = pd.DataFrame(
        {
            "zaman_utc": girdi.saatler,
            "zaman_tr": yerel,
            "tahmin": yuzdelik[:, modeller.MEDYAN],
            "alt_p10": yuzdelik[:, modeller.ALT],
            "ust_p90": yuzdelik[:, modeller.UST],
            "nwp_ham": girdi.nwp,
        }
    )
    if girdi.olcum is not None:
        tablo["olcum"] = girdi.olcum
    return tablo.round({"tahmin": 1, "alt_p10": 1, "ust_p90": 1, "nwp_ham": 1})


def karsilastirma_ozeti(saatlik: pd.DataFrame) -> pd.DataFrame:
    """Tahmini ölçümle yerel güne göre karşılaştırır. Yalnız ölçümü olan saatler sayılır.

    `hata` ve `nwp_hata` ortalama mutlak hatadır (°C). `bant_ici`, %10-%90 bandının
    içinde kalan ölçümün yüzdesidir.
    """
    olculen = saatlik.dropna(subset=["olcum"])
    olculen = olculen.assign(
        hata=(olculen["tahmin"] - olculen["olcum"]).abs(),
        nwp_hata=(olculen["nwp_ham"] - olculen["olcum"]).abs(),
        bant_ici=olculen["olcum"].between(olculen["alt_p10"], olculen["ust_p90"]) * 100.0,
    )
    gun = olculen["zaman_tr"].dt.date.rename("gün")
    return olculen.groupby(gun).agg(
        saat=("olcum", "size"),
        tahmin_en_dusuk=("tahmin", "min"),
        olcum_en_dusuk=("olcum", "min"),
        tahmin_en_yuksek=("tahmin", "max"),
        olcum_en_yuksek=("olcum", "max"),
        hata=("hata", "mean"),
        nwp_hata=("nwp_hata", "mean"),
        bant_ici=("bant_ici", "mean"),
    )


def genel_karsilastirma(saatlik: pd.DataFrame) -> str:
    """Bütün ufuk için tek satırlık karşılaştırma üretir."""
    olculen = saatlik.dropna(subset=["olcum"])
    if olculen.empty:
        return "Bu dönem için ölçüm yok."
    hata = (olculen["tahmin"] - olculen["olcum"]).abs().mean()
    nwp_hata = (olculen["nwp_ham"] - olculen["olcum"]).abs().mean()
    bant = olculen["olcum"].between(olculen["alt_p10"], olculen["ust_p90"]).mean() * 100
    return (
        f"Toplam: {len(olculen)} ölçümlü saat. Ortalama mutlak hata: "
        f"TimesFM 3.0 + NWP {hata:.2f} °C, ham NWP {nwp_hata:.2f} °C. "
        f"%10-%90 bandının içinde kalan ölçüm: %{bant:.0f}."
    )


def gunluk_ozet(saatlik: pd.DataFrame) -> pd.DataFrame:
    """Yerel güne göre en düşük ve en yüksek sıcaklığı verir. `saat` o günün kaç saatinin kapsandığıdır."""
    gun = saatlik["zaman_tr"].dt.date.rename("gün")
    ozet = saatlik.groupby(gun).agg(
        saat=("tahmin", "size"),
        en_dusuk=("tahmin", "min"),
        en_yuksek=("tahmin", "max"),
        nwp_en_dusuk=("nwp_ham", "min"),
        nwp_en_yuksek=("nwp_ham", "max"),
    )
    return ozet


def istasyon_adi(kod: str) -> str:
    """Bilinen istasyonun adını verir. Bilinmiyorsa kodu döndürür."""
    return next((i.ad for i in SITE_ISTASYONLARI if i.kod == kod), kod)


@dataclass(frozen=True)
class CanliSonuc:
    """Bir istasyonun canlı tahmini ve onu üreten veri. Bütün zamanlar UTC'dir."""

    kod: str
    konum: veri.Konum
    olcum: pd.Series  # saatlik sıcaklık ölçümü, °C
    ruzgar: pd.Series  # saatlik rüzgâr ölçümü, km/sa
    girdi: CanliGirdi
    saatlik: pd.DataFrame


def canli_tahmin(
    kod: str, baglam: int, ufuk: int, tahminci: modeller.TimesFMTahminci | None = None
) -> CanliSonuc:
    """Güncel veriyi indirir ve tahmini üretir. Yazdırmaz, dosya yazmaz."""
    bugun = datetime.now(UTC).date()
    metin = veri.metar_metni(kod, bugun - timedelta(days=GECMIS_GUN), bugun + timedelta(days=1))
    olcum, konum = veri.metar_saatlik(io.StringIO(metin))
    ruzgar, _ = veri.metar_saatlik(io.StringIO(metin), "sknt")
    nwp = veri.nwp_canli(konum, GECMIS_GUN, ILERI_GUN)
    girdi = girdi_hazirla(olcum, nwp, baglam, ufuk)
    tahminci = tahminci or modeller.TimesFMTahminci()
    yuzdelik = tahminci.ortak_degiskenli_yuzdelik(girdi.baglam, girdi.ortak, ufuk)
    return CanliSonuc(
        kod=kod,
        konum=konum,
        olcum=olcum,
        ruzgar=ruzgar,
        girdi=girdi,
        saatlik=saatlik_tablo(girdi, yuzdelik),
    )


def calistir(kod: str, baglam: int, ufuk: int, cikti: Path) -> pd.DataFrame:
    """Güncel veriyi indirir, tahmini üretir, yazdırır ve CSV olarak kaydeder."""
    sonuc = canli_tahmin(kod, baglam, ufuk)
    olcum, konum, girdi, saatlik = sonuc.olcum, sonuc.konum, sonuc.girdi, sonuc.saatlik
    simdi = pd.Timestamp(datetime.now(UTC).replace(tzinfo=None))
    gecikme = (simdi - girdi.son_olcum) / pd.Timedelta(hours=1)

    son_yerel = girdi.son_olcum.tz_localize("UTC").tz_convert(YEREL_DILIM)
    print(f"{istasyon_adi(kod)} ({kod}) | enlem {konum.enlem}, boylam {konum.boylam}")
    print(f"Son ölçüm: {son_yerel:%Y-%m-%d %H:%M} (TSİ), {olcum[girdi.son_olcum]:.0f} °C")
    if gecikme > BAYAT_OLCUM_SAAT:
        print(f"UYARI: son ölçüm {gecikme:.0f} saat eski. Tahminin ilk saatleri daha az güvenilir.")
    print("\nGünlük özet (°C, Türkiye saati)")
    print(gunluk_ozet(saatlik).round(1).to_string())

    cikti.mkdir(parents=True, exist_ok=True)
    yol = cikti / f"{kod}_{girdi.saatler[0]:%Y%m%dT%H}Z.csv"
    saatlik.to_csv(yol, index=False)
    print(f"\nSaatlik tahmin ve %10-%90 bandı: {yol.relative_to(KOK)}")
    print(BANT_NOTU)
    return saatlik


def gecmis_calistir(kod: str, tarih: date, baglam: int, ufuk: int, cikti: Path) -> pd.DataFrame:
    """Geçmiş bir gün için tahmin üretir, ölçümle karşılaştırır ve CSV olarak kaydeder."""
    bugun = datetime.now(UTC).date()
    if tarih >= bugun:
        raise ValueError("--tarih geçmiş bir gün olmalı. Bugünün tahmini için seçeneği kaldır.")
    gecmis_gun = max(GECMIS_GUN, max(baglam, HIZALAMA_PENCERESI) // modeller.GUN_SAAT + 2)
    ufuk_gun = -(-ufuk // modeller.GUN_SAAT)
    ilk_gun = tarih - timedelta(days=gecmis_gun)
    olcum_bitis = min(tarih + timedelta(days=ufuk_gun), bugun + timedelta(days=1))
    metin = veri.metar_metni(kod, ilk_gun, olcum_bitis)
    olcum, konum = veri.metar_saatlik(io.StringIO(metin))
    nwp = veri.nwp_donem(konum, ilk_gun, tarih + timedelta(days=ufuk_gun - 1))
    girdi = gecmis_girdi_hazirla(olcum, nwp, tarih, baglam, ufuk)

    yuzdelik = modeller.TimesFMTahminci().ortak_degiskenli_yuzdelik(
        girdi.baglam, girdi.ortak, ufuk
    )
    saatlik = saatlik_tablo(girdi, yuzdelik)

    yerel = girdi.saatler[0].tz_localize("UTC").tz_convert(YEREL_DILIM)
    gecikme = (girdi.saatler[0] - girdi.son_olcum) / pd.Timedelta(hours=1)
    print(f"{istasyon_adi(kod)} ({kod}) | enlem {konum.enlem}, boylam {konum.boylam}")
    print(f"Tahmin zamanı: {yerel:%Y-%m-%d %H:%M} (TSİ). Yalnız bu saatten önceki veri kullanıldı.")
    if gecikme > BAYAT_OLCUM_SAAT:
        print(f"UYARI: tahmin zamanından önceki son ölçüm {gecikme:.0f} saat eski.")
    ozet = karsilastirma_ozeti(saatlik)
    if not ozet.empty:
        print("\nTahmin ve ölçüm (°C, Türkiye saati). hata = ortalama mutlak hata, bant_ici = %")
        print(ozet.round(1).to_string())
    print("\n" + genel_karsilastirma(saatlik))
    olcumsuz = int(saatlik["olcum"].isna().sum())
    if olcumsuz:
        print(f"Ufkun {olcumsuz} saati için ölçüm yok. Bu saatler tabloda yok, CSV dosyasında var.")

    cikti.mkdir(parents=True, exist_ok=True)
    yol = cikti / f"{kod}_{girdi.saatler[0]:%Y%m%dT%H}Z_gecmis.csv"
    saatlik.to_csv(yol, index=False)
    print(f"\nSaatlik tahmin, bant ve ölçüm: {yol.relative_to(KOK)}")
    print(GECMIS_NOTU)
    return saatlik


if __name__ == "__main__":
    ayrici = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ayrici.add_argument("--istasyon", default="LTFM", help="ICAO kodu, örnek: LTFM, LTAC, LTBJ")
    ayrici.add_argument("--baglam", type=int, default=2048, help="geçmiş uzunluğu, saat")
    ayrici.add_argument("--ufuk", type=int, default=168, help="tahmin uzunluğu, saat")
    ayrici.add_argument(
        "--tarih",
        type=date.fromisoformat,
        help="geçmiş bir gün, YYYY-AA-GG; tahmin o gün 03:00'te (TSİ) yapılmış gibi üretilir",
    )
    secim = ayrici.parse_args()
    hedef = KOK / "sonuclar" / "tahminler"
    try:
        if secim.tarih is None:
            calistir(secim.istasyon.upper(), secim.baglam, secim.ufuk, hedef)
        else:
            gecmis_calistir(secim.istasyon.upper(), secim.tarih, secim.baglam, secim.ufuk, hedef)
    except (RuntimeError, ValueError) as hata:
        raise SystemExit(f"Hata: {hata}") from None

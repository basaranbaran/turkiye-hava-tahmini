"""Günlük yağış miktarı (mm) için geriye dönük test.

Ölçüm: NOAA GHCNh arşivi, 06:00 UTC raporundaki 24 saatlik toplam.
Gün, 06:00 UTC'de biten 24 saatlik penceredir. Tahmin 06:00 UTC'de yapılır.

Çalıştırma:
    uv run python -m hava.yagis_miktari
"""

from __future__ import annotations

import argparse
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from hava import modeller, veri
from hava.backtest import (
    VARSAYILAN_TEST_BASLANGIC,
    VARSAYILAN_TEST_BITIS,
    VARSAYILAN_VERI_BITIS,
    donem_eki,
    fark_guven_araligi,
)
from hava.istasyonlar import YAGIS_ISTASYONLARI, Istasyon

KOK = Path(__file__).resolve().parent.parent
KURU = "Hep kuru (0 mm)"
ORTALAMA = "Son 30 günün ortalaması"
NWP = "NWP ham (Open-Meteo)"
NWP_OLCEKLI = "NWP + 90 günlük ölçek düzeltme"
TFM = "TimesFM 3.0 (yalnız geçmiş ölçüm)"
TFM_NWP = "TimesFM 3.0 + NWP (medyan)"
TFM_NWP_ORT = "TimesFM 3.0 + NWP (yüzdelik ortalaması)"
ORTALAMA_PENCERESI = 30
OLCEK_PENCERESI = 90


@dataclass(frozen=True)
class Ayar:
    """Test ayarları. Bağlam ve ufuk gün cinsindendir.

    Test dönemi, tahmin başlangıç günlerinin aralığıdır (iki uç dahil).
    """

    veri_baslangic: date = date(2024, 3, 1)
    veri_bitis: date = VARSAYILAN_VERI_BITIS
    test_baslangic: date = VARSAYILAN_TEST_BASLANGIC
    test_bitis: date = VARSAYILAN_TEST_BITIS
    baglam: int = 512
    ufuk: int = 7
    timesfm: bool = True


@dataclass(frozen=True)
class GunlukVeri:
    """Bir istasyonun hizalanmış günlük verisi. Gün, 06:00 UTC'de biten penceredir."""

    istasyon: Istasyon
    gunler: pd.DatetimeIndex
    olcum: np.ndarray  # (T,), mm; rapor yoksa NaN
    nwp: np.ndarray  # (7, T), mm; satır k-1 = k gün önce yayımlanmış tahmin


def nwp_gunluk_dik(nwp: np.ndarray, baslangic: int, ufuk: int) -> np.ndarray:
    """Tahmin anında elde olan NWP günlük toplamlarını birleştirir.

    `baslangic` ilk tahmin gününün konumudur. Ufkun k. günü için satır k-1
    kullanılır; bu tahminin bütün saatleri tahmin anından önce yayımlanmıştır.
    """
    gun = np.arange(ufuk)
    return nwp[np.minimum(gun, nwp.shape[0] - 1), baslangic + gun].astype(np.float64)


def olcek_katsayisi(
    olcum: np.ndarray,
    tahmin: np.ndarray,
    baslangic: int,
    pencere: int = OLCEK_PENCERESI,
    alt: float = 0.25,
    ust: float = 4.0,
) -> float:
    """Son `pencere` günde ölçülen toplamın tahmin edilen toplama oranını verir.

    Yalnızca `baslangic` öncesini kullanır. Oran [alt, ust] aralığına çekilir.
    Tahmin toplamı sıfırsa 1 döner.
    """
    olcum_kesiti = olcum[baslangic - pencere : baslangic]
    tahmin_kesiti = tahmin[baslangic - pencere : baslangic]
    gecerli = ~np.isnan(olcum_kesiti) & ~np.isnan(tahmin_kesiti)
    tahmin_toplami = float(tahmin_kesiti[gecerli].sum())
    if tahmin_toplami <= 0.0:
        return 1.0
    return float(np.clip(olcum_kesiti[gecerli].sum() / tahmin_toplami, alt, ust))


def nwp_olcekli(olcum: np.ndarray, nwp: np.ndarray, baslangic: int, ufuk: int) -> np.ndarray:
    """NWP günlük toplamını, her öngörü günü için ayrı hesaplanan ölçek katsayısıyla çarpar."""
    katsayi = np.array(
        [olcek_katsayisi(olcum, nwp[min(g, nwp.shape[0] - 1)], baslangic) for g in range(ufuk)]
    )
    return nwp_gunluk_dik(nwp, baslangic, ufuk) * katsayi


def istasyon_yukle(istasyon: Istasyon, ayar: Ayar, klasor: Path) -> GunlukVeri:
    """İstasyonun günlük yağış ölçümünü ve NWP günlük toplamlarını ortak eksene hizalar."""
    ghcnh_yolu = veri.ghcnh_indir(
        istasyon.kod, ayar.veri_baslangic.year, ayar.veri_bitis.year, klasor
    )
    olcum, konum = veri.gunluk_yagis(ghcnh_yolu)
    nwp_yolu = veri.nwp_indir(
        istasyon.kod,
        konum,
        ayar.veri_baslangic,
        ayar.veri_bitis,
        klasor,
        alanlar=("precipitation",),
    )
    saatlik = veri.nwp_oku(nwp_yolu, "precipitation")
    gunluk = veri.gunluk_topla(saatlik[[f"g{gun}" for gun in veri.ONGORU_GUNLERI]])
    gunler = pd.date_range(
        pd.Timestamp(ayar.veri_baslangic) + pd.Timedelta(days=1),
        pd.Timestamp(ayar.veri_bitis),
        freq="D",
    )
    return GunlukVeri(
        istasyon=istasyon,
        gunler=gunler,
        olcum=olcum.reindex(gunler).to_numpy(dtype=np.float64),
        nwp=gunluk.reindex(gunler).to_numpy(dtype=np.float64).T,
    )


def baslangic_konumlari(v: GunlukVeri, ayar: Ayar) -> list[int]:
    """Test dönemindeki geçerli ilk tahmin günlerinin konumlarını verir."""
    ilk = int(v.gunler.searchsorted(pd.Timestamp(ayar.test_baslangic)))
    son = int(v.gunler.searchsorted(pd.Timestamp(ayar.test_bitis), side="right"))
    gecmis = max(ayar.baglam, OLCEK_PENCERESI)
    konumlar: list[int] = []
    for k in range(max(ilk, gecmis), min(son, len(v.gunler) - ayar.ufuk + 1)):
        baglam = v.olcum[k - ayar.baglam : k]
        gercek = v.olcum[k : k + ayar.ufuk]
        if np.isnan(baglam).mean() > 0.10 or np.isnan(baglam[-1]):
            continue
        if np.isnan(gercek).mean() > 0.50:
            continue
        if np.isnan(nwp_gunluk_dik(v.nwp, k, ayar.ufuk)).any():
            continue
        if np.isnan(v.nwp[0, k - ayar.baglam : k]).mean() > 0.02:
            continue
        konumlar.append(k)
    return konumlar


def veri_ozeti(v: GunlukVeri, ayar: Ayar) -> str:
    """Test dönemi için ölçüm ile NWP'yi karşılaştıran tek satırlık özet üretir."""
    test = (v.gunler >= pd.Timestamp(ayar.test_baslangic)) & (
        v.gunler <= pd.Timestamp(ayar.test_bitis)
    )
    olcum, nwp = v.olcum[test], v.nwp[0, test]
    gecerli = ~np.isnan(olcum) & ~np.isnan(nwp)
    if not gecerli.any():
        return f"veri: {v.istasyon.ad}: seçilen dönemde ölçüm yok"
    if gecerli.sum() < 2 or olcum[gecerli].std() == 0 or nwp[gecerli].std() == 0:
        iliski = "hesaplanamaz"
    else:
        iliski = f"{np.corrcoef(olcum[gecerli], nwp[gecerli])[0, 1]:.2f}"
    return (
        f"veri: {v.istasyon.ad}: rapor eksik %{np.isnan(olcum).mean() * 100:.1f}, "
        f"yağışlı gün %{(olcum[gecerli] >= 0.1).mean() * 100:.0f}, "
        f"ölçüm toplamı {olcum[gecerli].sum():.0f} mm, NWP toplamı {nwp[gecerli].sum():.0f} mm, "
        f"günlük korelasyon {iliski}"
    )


def calistir(ayar: Ayar, klasor: Path, cikti: Path) -> dict[str, np.ndarray]:
    """Testi çalıştırır. Yöntem adı -> (başlangıç, ufuk) tahmin eksi ölçüm farkı döner (mm)."""
    noktalar: list[tuple[GunlukVeri, int]] = []
    for istasyon in YAGIS_ISTASYONLARI:
        v = istasyon_yukle(istasyon, ayar, klasor)
        print(veri_ozeti(v, ayar))
        noktalar.extend((v, k) for k in baslangic_konumlari(v, ayar))
    if not noktalar:
        raise SystemExit("Hata: seçilen dönemde geçerli tahmin başlangıcı yok.")

    ufuk = ayar.ufuk
    gercek = np.stack([v.olcum[k : k + ufuk] for v, k in noktalar])
    baglamlar = [veri.bosluk_doldur(v.olcum[k - ayar.baglam : k]) for v, k in noktalar]
    tahmin: dict[str, np.ndarray] = {
        KURU: np.zeros_like(gercek),
        ORTALAMA: np.stack([np.full(ufuk, b[-ORTALAMA_PENCERESI:].mean()) for b in baglamlar]),
        NWP: np.stack([nwp_gunluk_dik(v.nwp, k, ufuk) for v, k in noktalar]),
        NWP_OLCEKLI: np.stack([nwp_olcekli(v.olcum, v.nwp, k, ufuk) for v, k in noktalar]),
    }
    if ayar.timesfm:
        tahminci = modeller.TimesFMTahminci()
        t0 = time.perf_counter()
        tahmin[TFM] = np.stack(tahminci.tek_degiskenli(baglamlar, ufuk))
        ortaklar = [
            np.concatenate(
                [veri.bosluk_doldur(v.nwp[0, k - ayar.baglam : k]), nwp_gunluk_dik(v.nwp, k, ufuk)]
            )
            for v, k in noktalar
        ]
        yuzdelik = np.stack(
            [
                tahminci.ortak_degiskenli_yuzdelik(b, o, ufuk)
                for b, o in zip(baglamlar, ortaklar, strict=True)
            ]
        )
        tahmin[TFM_NWP] = yuzdelik[:, :, modeller.MEDYAN]
        tahmin[TFM_NWP_ORT] = np.clip(yuzdelik, 0.0, None).mean(axis=2)
        print(f"süre: TimesFM: {time.perf_counter() - t0:.1f} sn / {len(noktalar)} tahmin")

    fark = {ad: np.clip(deger, 0.0, None) - gercek for ad, deger in tahmin.items()}
    raporla(fark, noktalar, ayar, cikti)
    return fark


def raporla(
    fark: dict[str, np.ndarray],
    noktalar: list[tuple[GunlukVeri, int]],
    ayar: Ayar,
    cikti: Path,
) -> None:
    """Ortalama mutlak hata ve karekök ortalama kare hata tablolarını yazdırır, kaydeder."""
    cikti.mkdir(parents=True, exist_ok=True)
    gun_adlari = [f"{g}. gün" for g in range(1, ayar.ufuk + 1)]
    olcutler = {
        "Ortalama mutlak hata (mm/gün)": lambda f: np.nanmean(np.abs(f), axis=0),
        "Karekök ortalama kare hata (mm/gün)": lambda f: np.sqrt(np.nanmean(f**2, axis=0)),
    }
    ek = donem_eki(ayar.test_baslangic, ayar.test_bitis)
    ilk_gun = min(v.gunler[k] for v, k in noktalar).date()
    son_gun = max(v.gunler[k] for v, k in noktalar).date()
    print(f"\nTahmin başlangıç günleri: {ilk_gun} .. {son_gun}")
    tablolar: list[pd.DataFrame] = []
    for baslik, olcut in olcutler.items():
        tablo = pd.DataFrame({ad: olcut(f) for ad, f in fark.items()}, index=gun_adlari).T
        tablo["ortalama"] = tablo.mean(axis=1)
        print(f"\nGünlük yağış miktarı: {baslik}, düşük olan iyi. {len(noktalar)} tahmin başlangıcı")
        print(tablo.round(2).to_string())
        tablolar.append(tablo.round(3).assign(olcut=baslik))
    pd.concat(tablolar).to_csv(cikti / f"yagis_miktari{ek}_gun.csv")

    adlar = np.array([v.istasyon.ad for v, _ in noktalar])
    satirlar = {
        ad: {
            istasyon: float(np.sqrt(np.nanmean(f[adlar == istasyon] ** 2)))
            for istasyon in dict.fromkeys(adlar)
        }
        for ad, f in fark.items()
    }
    istasyon_tablosu = pd.DataFrame(satirlar).T
    print(f"\nİstasyona göre karekök ortalama kare hata (mm/gün), {ayar.ufuk} günün ortalaması")
    print(istasyon_tablosu.round(2).to_string())
    istasyon_tablosu.round(3).to_csv(cikti / f"yagis_miktari{ek}_istasyon.csv")

    if TFM_NWP not in fark:
        return
    haftalar = np.array([v.gunler[k].toordinal() // 7 for v, k in noktalar])
    karsilastirmalar = (
        ("mutlak hata", TFM_NWP, np.abs),
        ("kare hata", TFM_NWP_ORT, np.square),
    )
    print("\nTimesFM 3.0 + NWP ile fark; eksi değer TimesFM 3.0 + NWP daha iyi demek")
    for olcut_adi, yontem, donusum in karsilastirmalar:
        for rakip in (NWP, NWP_OLCEKLI):
            for etiket, dilim in (("1-3. gün", slice(0, 3)), ("4-7. gün", slice(3, ayar.ufuk))):
                ort, alt, ust = fark_guven_araligi(
                    donusum(fark[yontem][:, dilim]), donusum(fark[rakip][:, dilim]), haftalar
                )
                print(
                    f"  {olcut_adi} | {yontem} - {rakip} | {etiket}: "
                    f"{ort:+.2f} (%95: {alt:+.2f} .. {ust:+.2f})"
                )


def ayar_oku() -> Ayar:
    """Komut satırı seçeneklerini okur."""
    ayrici = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ayrici.add_argument("--baglam", type=int, default=512, help="geçmiş uzunluğu, gün")
    ayrici.add_argument("--timesfm-yok", action="store_true", help="TimesFM'i çalıştırma")
    ayrici.add_argument(
        "--test-baslangic",
        type=date.fromisoformat,
        default=VARSAYILAN_TEST_BASLANGIC,
        help="ilk tahmin günü, YYYY-AA-GG",
    )
    ayrici.add_argument(
        "--test-bitis",
        type=date.fromisoformat,
        default=VARSAYILAN_TEST_BITIS,
        help="son tahmin günü, YYYY-AA-GG",
    )
    secim = ayrici.parse_args()
    if secim.test_baslangic > secim.test_bitis:
        ayrici.error("test başlangıcı test bitişinden sonra olamaz.")
    if secim.test_bitis > VARSAYILAN_VERI_BITIS:
        ayrici.error(f"test bitişi veri bitişinden ({VARSAYILAN_VERI_BITIS}) sonra olamaz.")
    return Ayar(
        test_baslangic=secim.test_baslangic,
        test_bitis=secim.test_bitis,
        baglam=secim.baglam,
        timesfm=not secim.timesfm_yok,
    )


if __name__ == "__main__":
    calistir(ayar_oku(), KOK / "data", KOK / "sonuclar")

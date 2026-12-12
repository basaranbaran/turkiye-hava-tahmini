"""Tahmin yöntemleri: basit referanslar, NWP ve TimesFM 3.0.

Ortak kural: `baslangic` ilk tahmin saatinin dizideki konumudur. Yöntem yalnızca
`baslangic` konumundan önceki ölçümleri ve o ana kadar yayımlanmış NWP tahminini kullanır.

`nwp_gunleri` biçimi (gün_sayısı, zaman). Satır k-1, k gün önce yayımlanmış tahmindir.
"""

from __future__ import annotations

import os
import warnings

import numpy as np

GUN_SAAT = 24
# TimesFM yüzdelik çıktısındaki sütun konumları (%10, %50, %90).
ALT, MEDYAN, UST = 0, 4, 8
# NWP saatlik yağışı bu değerden büyükse ya da eşitse "yağış var" sayılır (mm/sa).
YAGIS_OLAY_ESIGI = 0.1
# Kalibrasyon için NWP yağış miktarı kutularının sınırları (mm/sa).
YAGIS_KUTULARI: tuple[float, ...] = (0.05, 0.5, 2.0)


def sinirla(dizi: np.ndarray, alt: float | None, ust: float | None) -> np.ndarray:
    """Değerleri [alt, ust] aralığına çeker. Sınır None ise o yönde sınır yoktur."""
    if alt is None and ust is None:
        return dizi
    return np.clip(dizi, alt, ust)


def sureklilik(gecmis: np.ndarray, ufuk: int) -> np.ndarray:
    """Son 24 saati ufuk boyunca tekrar eder ("yarın da bugün gibi olur")."""
    son_gun = np.asarray(gecmis, dtype=np.float64)[-GUN_SAAT:]
    return np.tile(son_gun, ufuk // GUN_SAAT + 1)[:ufuk]


def _ongoru_gunu(gun_sayisi: int, ufuk: int) -> np.ndarray:
    """Ufkun her saati için kullanılacak `nwp_gunleri` satırını verir."""
    return np.minimum(np.arange(ufuk) // GUN_SAAT, gun_sayisi - 1)


def nwp_dik(nwp_gunleri: np.ndarray, baslangic: int, ufuk: int) -> np.ndarray:
    """Başlangıç anında elde olan NWP tahminini ufuk boyunca birleştirir.

    Ufkun k. günü için satır k-1 kullanılır. Böylece her değer, başlangıç
    anından önce yayımlanmış bir tahminden gelir.
    """
    gun = _ongoru_gunu(nwp_gunleri.shape[0], ufuk)
    return nwp_gunleri[gun, baslangic + np.arange(ufuk)].astype(np.float64)


def saatlik_sapma(
    olcum: np.ndarray, tahmin: np.ndarray, baslangic: int, pencere: int = 720
) -> np.ndarray:
    """Günün saatine göre ortalama (ölçüm - tahmin) farkını verir.

    Yalnızca `baslangic` öncesindeki `pencere` saati kullanır. Dönen dizinin
    0. elemanı, `baslangic` konumundaki saatle aynı gün saatine aittir.
    """
    if pencere % GUN_SAAT != 0:
        raise ValueError("pencere 24'ün katı olmalı.")
    if baslangic < pencere:
        raise ValueError("Sapma penceresi için yeterli geçmiş yok.")
    fark = olcum[baslangic - pencere : baslangic] - tahmin[baslangic - pencere : baslangic]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        sapma = np.nanmean(fark.reshape(-1, GUN_SAAT), axis=0)
    return np.nan_to_num(sapma, nan=0.0)


def _gun_gun_duzelt(
    hedef: np.ndarray, nwp_gunleri: np.ndarray, baslangic: int, ufuk: int, pencere: int
) -> np.ndarray:
    """Birleştirilmiş NWP'yi öngörü gününe göre `hedef` düzeyine çeker.

    Her öngörü günü için, o günün tahmininin `hedef`e göre son `pencere` saatteki
    saatlik ortalama sapması eklenir.
    """
    saatler = np.arange(ufuk)
    gun = _ongoru_gunu(nwp_gunleri.shape[0], ufuk)
    sonuc = nwp_dik(nwp_gunleri, baslangic, ufuk)
    for k in np.unique(gun):
        sapma = saatlik_sapma(hedef, nwp_gunleri[k], baslangic, pencere)
        secili = gun == k
        sonuc[secili] += sapma[saatler[secili] % GUN_SAAT]
    return sonuc


def nwp_sapma_duzeltilmis(
    olcum: np.ndarray,
    nwp_gunleri: np.ndarray,
    baslangic: int,
    ufuk: int,
    pencere: int = 720,
) -> np.ndarray:
    """NWP tahminine, her öngörü günü için son `pencere` saatin ölçüme göre sapmasını ekler."""
    return _gun_gun_duzelt(olcum, nwp_gunleri, baslangic, ufuk, pencere)


def nwp_hizali(
    nwp_gunleri: np.ndarray, baslangic: int, ufuk: int, pencere: int = 720
) -> np.ndarray:
    """Birleştirilmiş NWP'yi 1 gün önceki tahminin (satır 0) düzeyine hizalar.

    Uzak öngörü günleri başka bir NWP modelinden gelir ve sistematik fark taşır.
    Hizalama bu farkı giderir. Ölçüm kullanmaz.
    """
    return _gun_gun_duzelt(nwp_gunleri[0], nwp_gunleri, baslangic, ufuk, pencere)


def ortak_degisken_dizisi(
    nwp_gunleri: np.ndarray, baslangic: int, baglam: int, ufuk: int, hizala: bool = False
) -> np.ndarray:
    """TimesFM için NWP ortak değişkenini kurar: geçmiş + gelecek, uzunluk baglam + ufuk.

    Geçmiş kısım 1 gün önce yayımlanmış tahmindir. Gelecek kısım birleştirilmiş
    tahmindir; `hizala` doğruysa `nwp_hizali` ile geçmiş kısmın düzeyine çekilir.
    """
    gecmis = nwp_gunleri[0, baslangic - baglam : baslangic].astype(np.float64)
    gelecek = (
        nwp_hizali(nwp_gunleri, baslangic, ufuk)
        if hizala
        else nwp_dik(nwp_gunleri, baslangic, ufuk)
    )
    return np.concatenate([gecmis, gelecek])


def olay_orani(olay: np.ndarray, baslangic: int, pencere: int = 720) -> float:
    """`baslangic` öncesindeki `pencere` saatte olayın (0/1) görülme oranını verir."""
    kesit = olay[baslangic - pencere : baslangic]
    gecerli = kesit[~np.isnan(kesit)]
    return float(gecerli.mean()) if gecerli.size else 0.0


def kutu_olasiliklari(
    olay: np.ndarray,
    tahmin: np.ndarray,
    baslangic: int,
    kutular: tuple[float, ...] = YAGIS_KUTULARI,
    onsel: float = 10.0,
) -> np.ndarray:
    """NWP miktar kutularına göre olayın (0/1) geçmişteki görülme oranını verir.

    `baslangic` öncesindeki bütün veriyi kullanır. Az örnekli kutu, `onsel`
    ağırlığıyla genel orana çekilir. Dönen dizinin uzunluğu len(kutular) + 1'dir.
    """
    olay_gecmis, tahmin_gecmis = olay[:baslangic], tahmin[:baslangic]
    gecerli = ~np.isnan(olay_gecmis) & ~np.isnan(tahmin_gecmis)
    olay_gecmis, tahmin_gecmis = olay_gecmis[gecerli], tahmin_gecmis[gecerli]
    genel = float(olay_gecmis.mean()) if olay_gecmis.size else 0.0
    kutu = np.digitize(tahmin_gecmis, kutular)
    olasilik = np.empty(len(kutular) + 1)
    for k in range(olasilik.size):
        secili = kutu == k
        olasilik[k] = (olay_gecmis[secili].sum() + onsel * genel) / (secili.sum() + onsel)
    return olasilik


def nwp_olay_olasiligi(
    olay: np.ndarray,
    nwp_gunleri: np.ndarray,
    baslangic: int,
    ufuk: int,
    kutular: tuple[float, ...] = YAGIS_KUTULARI,
) -> np.ndarray:
    """NWP yağış miktarını olay olasılığına çevirir. Kalibrasyon her öngörü günü için ayrıdır."""
    gun = _ongoru_gunu(nwp_gunleri.shape[0], ufuk)
    dikili = nwp_dik(nwp_gunleri, baslangic, ufuk)
    sonuc = np.empty(ufuk)
    for k in np.unique(gun):
        olasilik = kutu_olasiliklari(olay, nwp_gunleri[k], baslangic, kutular)
        secili = gun == k
        sonuc[secili] = olasilik[np.digitize(dikili[secili], kutular)]
    return sonuc


ARKA_UC_DEGISKENI = "HAVA_ARKA_UC"
ARKA_UCLAR = ("mlx", "torch")


def arka_uc_sirasi(istek: str | None) -> tuple[str, ...]:
    """Denenecek arka uçları sırayla verir. İstek boşsa önce MLX, sonra PyTorch denenir."""
    if not istek:
        return ARKA_UCLAR
    ad = istek.strip().lower()
    if ad not in ARKA_UCLAR:
        raise ValueError(f"{ARKA_UC_DEGISKENI} 'mlx' ya da 'torch' olmalı: {istek!r}")
    return (ad,)


def _tahminci_sinifi(ad: str) -> type:
    if ad == "mlx":
        from timesfm3.mlx import TimesFM3Forecaster
    else:
        from timesfm3.torch.timesfm3_forecaster import TimesFM3Forecaster
    return TimesFM3Forecaster


class TimesFMTahminci:
    """TimesFM 3.0 sarmalayıcısı. Apple Silicon'da MLX, diğer sistemlerde PyTorch kullanır.

    `HAVA_ARKA_UC` ortam değişkeni ("mlx" ya da "torch") arka ucu zorlar.
    """

    def __init__(self, kontrol_noktasi: str = "google/timesfm-3.0-pytorch") -> None:
        hata: ImportError | None = None
        for ad in arka_uc_sirasi(os.environ.get(ARKA_UC_DEGISKENI)):
            try:
                sinif = _tahminci_sinifi(ad)
            except ImportError as e:
                hata = e
                continue
            self.arka_uc = ad
            self._model = sinif.from_pretrained(kontrol_noktasi)
            return
        raise ImportError("TimesFM arka ucu bulunamadı. `uv sync` komutunu çalıştır.") from hata

    def tek_degiskenli(
        self, baglamlar: list[np.ndarray], ufuk: int, parti: int = 32
    ) -> list[np.ndarray]:
        """Yalnızca geçmiş ölçümle tahmin üretir. Bağlamları partiler halinde işler."""
        tahminler: list[np.ndarray] = []
        for ilk in range(0, len(baglamlar), parti):
            dilim = [np.asarray(b, dtype=np.float32) for b in baglamlar[ilk : ilk + parti]]
            for cikti in self._model.predict_batch(dilim, horizon=ufuk):
                tahminler.append(np.asarray(cikti.forecast, dtype=np.float64))
        return tahminler

    def ortak_degiskenli_yuzdelik(
        self, baglam: np.ndarray, ortak: np.ndarray, ufuk: int
    ) -> np.ndarray:
        """Geçmiş ölçüm + NWP tahmini (geçmiş ve gelecek ortak değişken) ile tahmin üretir.

        Dönen dizi (ufuk, 9) biçimindedir. Sütunlar %10, %20, ..., %90 yüzdelikleridir.
        """
        if ortak.shape[-1] != baglam.shape[-1] + ufuk:
            raise ValueError("Ortak değişken uzunluğu baglam + ufuk olmalı.")
        cikti = self._model.predict(
            np.asarray(baglam, dtype=np.float32),
            horizon=ufuk,
            past_future_covariates=np.asarray(ortak, dtype=np.float32)[None, :],
            return_quantiles=True,
            padding_mode="edge",
        )
        return np.asarray(cikti.quantiles, dtype=np.float64)

    def ortak_degiskenli(self, baglam: np.ndarray, ortak: np.ndarray, ufuk: int) -> np.ndarray:
        """`ortak_degiskenli_yuzdelik` çıktısının medyanını (nokta tahmini) verir."""
        return self.ortak_degiskenli_yuzdelik(baglam, ortak, ufuk)[:, MEDYAN]

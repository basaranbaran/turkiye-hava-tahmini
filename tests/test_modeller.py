from __future__ import annotations

import numpy as np
import pytest

from hava import modeller
from hava.backtest import fark_guven_araligi, gun_bazli_ortalama


def test_sureklilik_son_gunu_tekrar_eder() -> None:
    gecmis = np.arange(72, dtype=float)
    tahmin = modeller.sureklilik(gecmis, 48)
    assert tahmin.shape == (48,)
    np.testing.assert_array_equal(tahmin[:24], gecmis[-24:])
    np.testing.assert_array_equal(tahmin[24:], gecmis[-24:])


def test_nwp_dik_her_gun_icin_dogru_satiri_kullanir() -> None:
    # Satır k-1'in bütün değerleri k: birleştirilmiş tahminde k. günün değeri k olmalı.
    nwp = np.repeat(np.arange(1, 8, dtype=float)[:, None], 400, axis=1)
    tahmin = modeller.nwp_dik(nwp, baslangic=100, ufuk=168)
    for gun in range(7):
        np.testing.assert_array_equal(tahmin[gun * 24 : (gun + 1) * 24], gun + 1)


def test_nwp_dik_gelecekteki_konumlari_okur() -> None:
    nwp = np.tile(np.arange(400, dtype=float), (7, 1))
    tahmin = modeller.nwp_dik(nwp, baslangic=100, ufuk=48)
    np.testing.assert_array_equal(tahmin, np.arange(100, 148))


def test_saatlik_sapma_gunun_saatine_gore_hesaplar() -> None:
    uzunluk = 24 * 40
    tahmin = np.zeros(uzunluk)
    # Ölçüm, günün saatine eşit: sapma[s] = (baslangic + s) % 24 olmalı.
    olcum = (np.arange(uzunluk) % 24).astype(float)
    baslangic = 24 * 35 + 5
    sapma = modeller.saatlik_sapma(olcum, tahmin, baslangic, pencere=720)
    np.testing.assert_allclose(sapma, (baslangic + np.arange(24)) % 24)


def test_saatlik_sapma_gelecegi_kullanmaz() -> None:
    uzunluk = 24 * 40
    olcum = np.ones(uzunluk)
    tahmin = np.zeros(uzunluk)
    baslangic = 24 * 35
    olcum[baslangic:] = 1000.0
    np.testing.assert_allclose(modeller.saatlik_sapma(olcum, tahmin, baslangic), 1.0)


def test_saatlik_sapma_eksik_olcumu_atlar() -> None:
    uzunluk = 24 * 40
    olcum = np.full(uzunluk, 2.0)
    olcum[::24] = np.nan
    sapma = modeller.saatlik_sapma(olcum, np.zeros(uzunluk), 24 * 35)
    assert sapma[0] == 0.0  # bu saat için hiç ölçüm yok
    np.testing.assert_allclose(sapma[1:], 2.0)


def test_nwp_sapma_duzeltilmis_sabit_farki_giderir() -> None:
    uzunluk = 24 * 50
    nwp = np.zeros((7, uzunluk))
    olcum = np.full(uzunluk, 1.5)
    tahmin = modeller.nwp_sapma_duzeltilmis(olcum, nwp, baslangic=24 * 40, ufuk=168)
    np.testing.assert_allclose(tahmin, 1.5)


def test_ortak_degisken_dizisi_uzunlugu_ve_icerigi() -> None:
    nwp = np.stack([np.full(600, float(k)) for k in range(1, 8)])
    ortak = modeller.ortak_degisken_dizisi(nwp, baslangic=300, baglam=200, ufuk=168)
    assert ortak.shape == (368,)
    np.testing.assert_array_equal(ortak[:200], 1.0)
    np.testing.assert_array_equal(ortak[200:224], 1.0)
    np.testing.assert_array_equal(ortak[-24:], 7.0)


def test_saatlik_sapma_gecersiz_pencereyi_reddeder() -> None:
    with pytest.raises(ValueError):
        modeller.saatlik_sapma(np.zeros(100), np.zeros(100), 50, pencere=25)


def test_gun_bazli_ortalama() -> None:
    hata = np.concatenate([np.full((3, 24), 1.0), np.full((3, 24), 3.0)], axis=1)
    hata[0, 0] = np.nan
    np.testing.assert_allclose(gun_bazli_ortalama(hata), [1.0, 3.0])


def _sabit_gunler(uzunluk: int = 24 * 50) -> np.ndarray:
    """Satır k-1'in bütün değerleri k olan NWP dizisi."""
    return np.repeat(np.arange(1, 8, dtype=float)[:, None], uzunluk, axis=1)


def test_nwp_sapma_duzeltilmis_her_ongoru_gununu_ayri_duzeltir() -> None:
    nwp = _sabit_gunler()
    olcum = np.full(nwp.shape[1], 10.0)
    tahmin = modeller.nwp_sapma_duzeltilmis(olcum, nwp, baslangic=24 * 40, ufuk=168)
    np.testing.assert_allclose(tahmin, 10.0)


def test_nwp_hizali_uzak_gunleri_birinci_gun_duzeyine_ceker() -> None:
    hizali = modeller.nwp_hizali(_sabit_gunler(), baslangic=24 * 40, ufuk=168)
    np.testing.assert_allclose(hizali, 1.0)


def test_ortak_degisken_dizisi_hizalama_secenegi() -> None:
    nwp = _sabit_gunler()
    ham = modeller.ortak_degisken_dizisi(nwp, baslangic=24 * 40, baglam=48, ufuk=168)
    hizali = modeller.ortak_degisken_dizisi(nwp, baslangic=24 * 40, baglam=48, ufuk=168, hizala=True)
    np.testing.assert_array_equal(ham[-24:], 7.0)
    np.testing.assert_allclose(hizali, 1.0)


def test_sinirla() -> None:
    dizi = np.array([-2.0, 0.5, 3.0])
    np.testing.assert_array_equal(modeller.sinirla(dizi, None, None), dizi)
    np.testing.assert_array_equal(modeller.sinirla(dizi, 0.0, None), [0.0, 0.5, 3.0])
    np.testing.assert_array_equal(modeller.sinirla(dizi, 0.0, 1.0), [0.0, 0.5, 1.0])


def test_olay_orani_yalniz_pencereyi_ve_gecerli_olcumu_sayar() -> None:
    olay = np.zeros(1000)
    olay[100:200] = 1.0  # pencerenin dışında
    olay[900:910] = 1.0
    olay[910:920] = np.nan
    olay[950:] = 1.0  # başlangıçtan sonra
    assert modeller.olay_orani(olay, baslangic=950, pencere=100) == pytest.approx(10 / 90)


def _yagis_ornegi() -> tuple[np.ndarray, np.ndarray]:
    """1000 saat: her 5 saatte bir yağış var ve NWP o saatlerde 1 mm veriyor."""
    olay = np.zeros(1000)
    olay[::5] = 1.0
    return olay, olay.copy()


def test_kutu_olasiliklari() -> None:
    olay, tahmin = _yagis_ornegi()
    olasilik = modeller.kutu_olasiliklari(olay, tahmin, baslangic=1000)
    assert olasilik.shape == (4,)
    assert olasilik[0] == pytest.approx(2 / 810)  # kuru kutu: 800 örnek, olay yok
    assert olasilik[2] == pytest.approx(202 / 210)  # 0.5-2 mm kutusu: 200 örnek, hepsi olay
    assert olasilik[1] == olasilik[3] == pytest.approx(0.2)  # boş kutu genel orana eşit


def test_kutu_olasiliklari_gelecegi_kullanmaz() -> None:
    olay, tahmin = _yagis_ornegi()
    beklenen = modeller.kutu_olasiliklari(olay, tahmin, baslangic=500)
    olay[500:] = 1.0
    np.testing.assert_allclose(modeller.kutu_olasiliklari(olay, tahmin, baslangic=500), beklenen)


def test_nwp_olay_olasiligi_her_ongoru_gununu_ayri_kalibre_eder() -> None:
    olay, g1 = _yagis_ornegi()
    nwp = np.zeros((7, olay.size))
    nwp[0] = g1  # 1. gün tahmini kusursuz; diğer günler hep kuru diyor
    olasilik = modeller.nwp_olay_olasiligi(olay, nwp, baslangic=800, ufuk=48)
    birinci_gun = olay[800:824] == 1.0
    assert (olasilik[:24][birinci_gun] > 0.9).all()
    assert (olasilik[:24][~birinci_gun] < 0.01).all()
    np.testing.assert_allclose(olasilik[24:], 0.2, atol=0.01)  # bilgi yok: genel oran


def test_fark_guven_araligi_isareti() -> None:
    a = np.full((50, 24), 1.0)
    b = np.full((50, 24), 2.0)
    ort, alt, ust = fark_guven_araligi(a, b, bloklar=np.arange(50) // 5)
    assert ort == pytest.approx(-1.0)
    assert alt <= ort <= ust < 0


def test_fark_guven_araligi_olcumu_olmayan_baslangici_saymaz() -> None:
    a = np.full((50, 3), 1.0)
    b = np.full((50, 3), 2.0)
    a[7] = np.nan  # bu başlangıcın bütün ölçümleri eksik
    b[7] = np.nan
    ort, alt, ust = fark_guven_araligi(a, b, bloklar=np.arange(50) // 5)
    assert ort == pytest.approx(-1.0)
    assert alt == pytest.approx(-1.0) and ust == pytest.approx(-1.0)


def test_fark_guven_araligi_blok_sayisi_azalinca_genisler() -> None:
    uretec = np.random.default_rng(1)
    # Her blok kendi içinde aynı farkı taşır: bağımsız örnek sayısı blok sayısıdır.
    blok_farki = uretec.normal(0.0, 1.0, size=20)
    a = np.repeat(blok_farki, 10)[:, None] * np.ones((1, 24))
    b = np.zeros_like(a)
    _, alt_blok, ust_blok = fark_guven_araligi(a, b, bloklar=np.repeat(np.arange(20), 10))
    _, alt_tek, ust_tek = fark_guven_araligi(a, b, bloklar=np.arange(200))
    assert (ust_blok - alt_blok) > 2 * (ust_tek - alt_tek)


def test_arka_uc_sirasi() -> None:
    assert modeller.arka_uc_sirasi(None) == ("mlx", "torch")
    assert modeller.arka_uc_sirasi("") == ("mlx", "torch")
    assert modeller.arka_uc_sirasi(" Torch ") == ("torch",)
    assert modeller.arka_uc_sirasi("mlx") == ("mlx",)
    with pytest.raises(ValueError, match="HAVA_ARKA_UC"):
        modeller.arka_uc_sirasi("jax")

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from hava import site, tazelik

SIMDI = datetime(2026, 12, 15, 9, 30, tzinfo=UTC)
ESIK = timedelta(minutes=150)


def test_veri_yasi_damgadan_bu_yana_gecen_sureyi_verir() -> None:
    assert tazelik.veri_yasi({"uretildi": "2026-12-14T19:48Z"}, SIMDI) == timedelta(hours=13, minutes=42)


@pytest.mark.parametrize(
    "belge",
    [None, [], "metin", {}, {"uretildi": None}, {"uretildi": 5}, {"uretildi": "dün"}, {"uretildi": "2026-12-14"}],
)
def test_veri_yasi_okunamayan_belgede_none_doner(belge: object) -> None:
    assert tazelik.veri_yasi(belge, SIMDI) is None


def test_veri_yasi_sitenin_yazdigi_damgayi_okur() -> None:
    # hava.site damga biçimini değiştirirse bu test kırılır; denetim sessizce bozulmaz.
    yas = tazelik.veri_yasi({"uretildi": site._zaman(SIMDI)}, SIMDI)
    assert yas == timedelta(0)


@pytest.mark.parametrize(
    ("yas", "beklenen"),
    [
        (timedelta(0), True),
        (timedelta(minutes=149), True),
        (timedelta(minutes=150), False),
        (timedelta(hours=14), False),
        (timedelta(minutes=-5), False),
        (None, False),
    ],
)
def test_taze_mi(yas: timedelta | None, beklenen: bool) -> None:
    assert tazelik.taze_mi(yas, ESIK) is beklenen


def test_yayindaki_belge_https_olmayan_adresi_indirmez(tmp_path: Path) -> None:
    dosya = tmp_path / "tahmin.json"
    dosya.write_text('{"uretildi": "2026-12-15T09:00Z"}', encoding="utf-8")
    assert tazelik.yayindaki_belge(dosya.as_uri()) is None


def _calistir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, belge: object, capsys: pytest.CaptureFixture[str]
) -> tuple[str, str]:
    cikti = tmp_path / "github_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(cikti))
    monkeypatch.setattr(tazelik, "yayindaki_belge", lambda adres: belge)
    assert tazelik.main(["https://ornek.invalid/tahmin.json", "--esik-dakika", "150"]) == 0
    return cikti.read_text(encoding="utf-8"), capsys.readouterr().out


def test_main_taze_veride_true_yazar(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    yeni = (datetime.now(UTC) - timedelta(minutes=20)).strftime(tazelik.DAMGA_BICIMI)
    cikti, metin = _calistir(monkeypatch, tmp_path, {"uretildi": yeni}, capsys)
    assert cikti == "taze=true\n"
    assert "Güncelleme atlanır." in metin


def test_main_eski_veride_false_yazar(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    eski = (datetime.now(UTC) - timedelta(hours=14)).strftime(tazelik.DAMGA_BICIMI)
    cikti, metin = _calistir(monkeypatch, tmp_path, {"uretildi": eski}, capsys)
    assert cikti == "taze=false\n"
    assert "Güncelleme çalışır." in metin


def test_main_veri_okunamazsa_false_yazar(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cikti, metin = _calistir(monkeypatch, tmp_path, None, capsys)
    assert cikti == "taze=false\n"
    assert "okunamadı" in metin


def test_main_github_output_yokken_hata_vermez(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    monkeypatch.setattr(tazelik, "yayindaki_belge", lambda adres: None)
    assert tazelik.main(["https://ornek.invalid/tahmin.json"]) == 0

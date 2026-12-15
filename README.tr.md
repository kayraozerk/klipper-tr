# Klipper

[English](README.md)

[![CI](https://github.com/kayraozerk/klipper-tr/actions/workflows/ci.yml/badge.svg)](https://github.com/kayraozerk/klipper-tr/actions/workflows/ci.yml)
![Sürüm](https://img.shields.io/badge/sürüm-0.1.0.dev0-orange)
![Python](https://img.shields.io/badge/Python-3.11-blue)
![Hedef](https://img.shields.io/badge/hedef-Apple%20Silicon-black)
[![Lisans](https://img.shields.io/badge/lisans-MIT-green)](LICENSE)

Klipper, uzun Türkçe yayınları kendi bilgisayarınızda altyazılı dikey kliplere dönüştürmenizi amaçlıyor.

**Geliştirme aşamasında (WIP)** — Komut satırından sürümü görebilirsiniz.
`klipper doctor` yerel medya ortamını denetler. Video düzenleme ve dışa aktarma üzerinde çalışmalar sürüyor.

## Neden Klipper?

Hedef, Türkçe konuşma içeren kayıtları ücretsiz ve çevrimdışı işleyebilmek.
Editörler dışa aktarmayı onaylamadan önce özel adları düzeltebilecek, klibin
başlangıç ve bitişini ayarlayabilecek ve altyazıları gözden geçirebilecek.
Klipper paylaşım yapmaz. Kendi kayıtlarınızı veya düzenleme izniniz olan kayıtları kullanın.

## Durum ve yol haritası

| Aşama | Durum |
| --- | --- |
| Python paketi, komut satırı ve testler | Hazır |
| Medya kontrolleri | Hazır |
| Yerel proje dosyaları | Planlandı |
| Türkçe konuşma dökümü ve klip önerileri | Planlandı |
| Masaüstünde inceleme, altyazı ve dikey video çıktısı | Planlandı |

## Kaynak koddan kurulum

[uv](https://docs.astral.sh/uv/getting-started/installation/) ve Git'i kurun.
İlk kurulumda bağımlılıkları ve gerekirse Python 3.11'i indirmek için internet bağlantısı gerekir.
`doctor` komutunu çalıştırmadan önce libass destekli FFmpeg kurun. macOS’ta
`brew install ffmpeg-full` komutunu çalıştırın ve `$(brew --prefix ffmpeg-full)/bin`
dizinini `PATH` değişkenine ekleyin. Ubuntu’da `ffmpeg` paketini apt ile kurun.

```sh
git clone https://github.com/kayraozerk/klipper-tr.git
cd klipper-tr
uv sync --locked
uv run --offline klipper --version
uv run --offline klipper doctor
```

İsteğe bağlı masaüstü arayüzü ve Apple Silicon konuşma tanıma bağımlılıkları için
[katkı rehberine](CONTRIBUTING.md) bakın.

## Lisans

[MIT](LICENSE) · [Değişiklik geçmişi](CHANGELOG.md) · [Güvenlik](SECURITY.md)

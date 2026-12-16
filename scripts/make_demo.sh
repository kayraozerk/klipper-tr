#!/usr/bin/env bash
# Build the synthetic demo used by the README: a generated test video with
# macOS text-to-speech narration, one `klipper auto` run, and a hero GIF.
# No real recording is involved. Requires macOS, ffmpeg, uv and the ASR model.
#
# Usage: scripts/make_demo.sh [PARENT_DIR]  (a new klipper-demo.* folder is created inside)
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
parent="${1:-${TMPDIR:-/tmp}}"
mkdir -p "$parent"
parent="$(cd "$parent" && pwd)"
# Always work in a fresh directory, so nothing the user already has is touched.
work="$(mktemp -d "$parent/klipper-demo.XXXXXX")"
voice="Cem (Enhanced)"

cat > "$work/metin.txt" <<'TXT'
Merhaba, bugün evde ücretsiz video kliplemek için üç basit adımı anlatacağım.
Önce kaydınızı bilgisayarınıza alın, çünkü bütün işlem çevrimdışı çalışır.
İkinci olarak kırk beş dakikalık bir yayından yalnızca otuz saniyelik en güçlü anı seçin.
Bunun nedeni şu: izleyicinin dikkati ilk beş saniyede belirleniyor ve uzun kliplerin yüzde yetmişi yarıda bırakılıyor.
Üçüncü olarak altyazıyı mutlaka gözden geçirin, çünkü yanlış yazılmış bir isim bütün klibin güvenini bozar.
Şimdi ekranı açın ve dosyanızı pencereye sürükleyin.
Klipper konuşmayı yazıya döker, üç aday önerir ve her biri için dikey bir klip hazırlar.
Her klibi paylaşmadan önce baştan sona izleyin, çünkü hiçbir araç sizin yerinize sorumluluk almaz.
Toplam süre bir dakikanın altında, ses seviyesi ise yayın platformlarına uygun hale getirilir.
Bu kadar basit, teşekkür ederim ve bir sonraki videoda görüşmek üzere.
TXT

say -v "$voice" -f "$work/metin.txt" -o "$work/konusma.aiff"
dur="$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$work/konusma.aiff")"
ffmpeg -y -loglevel error \
  -f lavfi -i "testsrc2=size=1920x1080:rate=30" -i "$work/konusma.aiff" \
  -t "$dur" -c:v libx264 -pix_fmt yuv420p -c:a aac -shortest \
  "$work/Demo Röportaj.mp4"

(cd "$root" && uv run --group asr klipper auto "$work/Demo Röportaj.mp4" \
  --out "$work/çıktılar" --max 1 --demo-permission)

clip="$(find "$work/çıktılar" -name 'c1.mp4' -print -quit)"
[ -n "$clip" ] || { echo "No clip was produced" >&2; exit 1; }

# Two-pass palette GIF; shrink until it fits in 8 MB.
for width in 360 300 240; do
  ffmpeg -y -loglevel error -i "$clip" \
    -vf "fps=10,scale=${width}:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=96[p];[b][p]paletteuse=dither=bayer:bayer_scale=4" \
    "$work/hero.gif"
  size="$(stat -f%z "$work/hero.gif" 2>/dev/null || stat -c%s "$work/hero.gif")"
  [ "$size" -le 8000000 ] && break
done
cp "$work/hero.gif" "$root/docs/assets/hero.gif"
echo "docs/assets/hero.gif: $size bytes"

# Before/after frame: the plain source frame next to the captioned clip frame.
ffmpeg -y -loglevel error -ss 6 -i "$work/Demo Röportaj.mp4" -frames:v 1 \
  -vf "scale=-2:640" "$work/once.png"
ffmpeg -y -loglevel error -ss 6 -i "$clip" -frames:v 1 -vf "scale=-2:640" "$work/sonra.png"
ffmpeg -y -loglevel error -i "$work/once.png" -i "$work/sonra.png" \
  -filter_complex "hstack=inputs=2" "$root/docs/assets/before-after.png"
echo "docs/assets/before-after.png written"

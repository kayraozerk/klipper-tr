"""Single source of the desktop's Turkish interface copy.

Rules (A · arayüz dili): sentence case, tabs and headings are nouns, buttons
are imperative verbs, no CLI names or flags outside the Gelişmiş screen.
New templates use named fields so a translation may reorder them. Error
texts live in ``klipper.errors.CATALOG`` and are shared with the CLI.
"""

# --- Window and navigation -------------------------------------------------
TITLE = "Klipper"
TITLE_PROJECT = "Klipper — {project}"
HOME = "Ana Menü"
REVIEW = "Adaylar"
EDIT = "Düzenle"
RESULTS = "Klipler"
TOOLS = "Gelişmiş"
TOOLS_MENU = "Gelişmiş komutlar"
SETTINGS = "Ayarlar"
MORE = "⋯"
MORE_TIP = "Diğer"
GEAR = "⚙"
SETTINGS_TIP = "Ayarlar (⌘,)"

# --- Ana Menü ---------------------------------------------------------------
DROP = "Videoyu buraya sürükleyin"
INTRO = (
    "Uzun bir videodaki ana fikirleri bulur, her birini altyazılı dikey klibe "
    "dönüştürür. Her şey bilgisayarınızda, internetsiz çalışır."
)
OPEN = "Video seç…"
OPEN_TIP = "Video seç (⌘O)"
CHANGE_VIDEO = "Değiştir"
OPEN_PROJECT = "Mevcut projeyi aç…"
RECENT = "Son projeler"
RECENT_NONE = "Henüz proje yok. Başlamak için soldan bir video ekleyin."
RECENT_ROW = "{name}\n{candidates} aday · {clips} klip · {when}   ●  {state}"
STATE_DONE = "Klipler hazır"
STATE_REVIEW = "İnceleniyor"
STATE_NEW = "Yarım kaldı"
VIDEO_INFO = "{duration} · {width}×{height}"
USE = "Bu videoyu kullanma iznim var"
DEMO = "Tanıtım materyallerinde de kullanılabilir"
DEMO_TIP = "Klipper demosu ve README için ayrı izin"
AUTO = "Klipleri hazırla"
STEP = "Adım adım ilerle ›"
STEP_TIP = "Projeyi açar; konuşmayı yazıya dökmeyi ve aramayı siz başlatırsınız."
SECTION = "Yalnız bu aralık (isteğe bağlı)"
SECTION_HINT = "ör. 10:00-25:00"
SECTION_NOTE = "Sürükleyerek ya da yazarak videonun yalnız bir bölümünü seçin."
OUTPUT = "Kayıt yeri"
OUTPUT_CHANGE = "Değiştir…"
OUTPUT_SHOW = "Finder'da göster"
OUTPUT_ENV = "KLIPPER_OUTPUT_DIR ortam değişkeni bu klasörü belirliyor."

# --- Clip count, sensitivity, deep analysis --------------------------------
LIMIT = "En fazla"
LIMIT_AUTO = "Otomatik"
LIMIT_SUFFIX = " klip"
LIMIT_NOTE_AUTO = (
    "Klipper videodaki ana fikirleri bulur ve her biri için bir klip hazırlar. "
    "Daha az güçlü fikir bulursa daha az üretir."
)
LIMIT_NOTE = (
    "Klipper ana fikirleri bulur; {count} klipten fazla üretmez, "
    "daha az bulursa daha az üretir."
)
SENSITIVITY = "Hassasiyet"
SENSITIVITY_TIP = "Bir bölümün ana fikir sayılması için ne kadar güçlü olması gerekir"
SENSITIVITIES = {
    "selective": "Seçici",
    "balanced": "Dengeli",
    "generous": "Cömert",
}
DEEP = "Derin analiz"
DEEP_TIP = "Yerel dil modeliyle ana fikirleri ve başlıkları daha iyi bulur"
BUDGET_TITLE = "Uzun sürebilir"
BUDGET_ASK = "{message}\n\nYine de bütün klipler hazırlansın mı?"
BUDGET_YES = "Hazırla"
BUDGET_NO = "Vazgeç"
BUDGET_SKIPPED = "Klipler hazırlanmadı. Adaylar incelemeye hazır."

# --- Ayarlar ----------------------------------------------------------------
SETTINGS_TITLE = "Ayarlar"
SET_OUTPUT = "Çıktı klasörü"
SET_OUTPUT_DEFAULT = "Varsayılan: {path}"
SET_LIMIT = "Varsayılan klip sınırı"
SET_SENSITIVITY = "Varsayılan hassasiyet"
SET_DEEP = "Derin analiz açık başlasın"
SET_PERMISSION = "Yeni videolarda kullanım izni işaretli gelsin"
SET_PERMISSION_TIP = (
    "Kapalıysa her videoda izni bilinçli olarak işaretlersiniz (önerilen)."
)
SET_VERSION = "Sürüm {version}"
SET_SAVE = "Kaydet"
SET_RESET = "Varsayılana dön"

# --- Status bar and progress ------------------------------------------------
CHECKING = "Sistem kontrol ediliyor…"
SYSTEM_OK = "Sistem hazır ✓"
SYSTEM_ISSUES = "Sistemde {count} sorun var ›"
STATUS_ITEMS = (
    "Konuşma tanıma modeli ({model}) {model_ok}\nİnternetsiz çalışma {offline}\n"
    "Video araçları (FFmpeg) {ffmpeg}\nAltyazı yazı tipi {font}"
)
CHECK_FAILED = "Sistem kontrolü tamamlanamadı ›"
START = "Çalıştır"
CANCEL = "İptal"
RETRY = "Tekrar dene"
STOPPED = "İşlem iptal edildi."
READY = "Hazır"
DONE = "Tamamlandı"
FAIL = "İşlem tamamlanamadı"
DETAILS = "Ayrıntılar ▸"
DETAILS_OPEN = "Ayrıntılar ▾"
STAGES = {
    "auto": "Klipler hazırlanıyor…",
    "init": "Proje hazırlanıyor…",
    "transcribe": "Konuşma metne dökülüyor…",
    "suggest": "Ana fikirler aranıyor…",
    "review": "Aday hazırlanıyor…",
    "proof": "Taslak oluşturuluyor…",
    "approve": "Tam kalite hazırlanıyor…",
    "export": "Dışa aktarılıyor…",
    "edit": "Değişiklik kaydediliyor…",
    "measure": "Ölçüm kaydediliyor…",
    "doctor": "Sistem kontrol ediliyor…",
    "bench": "Hız ölçülüyor…",
    "cut": "Kesiliyor…",
}
RUNNING = "İşlem sürüyor…"
PHASES = {
    "project": "Video okunuyor",
    "transcribe": "Konuşma metne dökülüyor",
    "suggest": "Ana fikirler aranıyor",
    "render": "Klipler oluşturuluyor",
}
PHASES_DONE = {
    "project": "Video okundu",
    "transcribe": "Konuşma metne döküldü",
    "suggest": "Ana fikirler bulundu",
    "render": "Klipler oluşturuldu",
}
PROGRESS = "{stage} · {done}/{total} {unit}"
PROGRESS_LEFT = "{text} · ~{left} kaldı"
UNIT_PARTS = "bölüm"
UNIT_CLIPS = "klip"
TRANSCRIBED = "Metne dökülüyor · {}/{} bölüm"
CLIPS_READY = "{count} klip hazır."
NO_CLIPS = "Bu videoda klip çıkacak kadar güçlü bir fikir bulunamadı."

# --- Gelişmiş (CLI forms) ---------------------------------------------------
MISSING = "Bu alanı doldurun: {}"
INVALID = "Değeri kontrol edin: {}"
DASH_SEPARATOR = "{field} alanına tek başına -- yazılamaz."
REQUIRED = "* zorunlu"
HELP = "Bu komutun yardımı"
GENERAL_HELP = "Tüm komutlar"
VERSION = "Sürüm bilgisi"
ADVANCED_NOTE = "Her komut, terminaldeki “klipper <komut>” ile aynıdır."
COPY_COMMAND = "Terminal komutunu kopyala"
COPIED = "Komut panoya kopyalandı."
DEFAULT = "Varsayılan"
DEFAULT_HINT = "Varsayılan: {}"
BROWSE = "Gözat…"
FILE = "Video seçin"
FOLDER = "Klasör seçin"
SAVE = "Kaydedilecek yeri seçin"
COMMAND_ROW = "{title} — {name}"
COMMANDS = {
    "doctor": "Sistemi kontrol et",
    "auto": "Klipleri otomatik hazırla",
    "init": "Proje oluştur",
    "transcribe": "Konuşmayı yazıya dök",
    "suggest": "Ana fikirleri bul",
    "review": "Adayı incele",
    "edit": "Klibi düzenle",
    "proof": "Taslak/tam kalite oluştur",
    "approve": "Klibi onayla",
    "export": "Dışa aktar",
    "measure": "Pilot ölçümü kaydet",
    "cut": "Hızlı dikey kesim (altyazısız)",
    "bench": "Hız testi",
    "gui": "Masaüstü uygulamasını aç",
}
FIELDS = {
    "source": "Video",
    "project": "Proje klasörü",
    "candidate": "Aday kimliği veya sıra numarası",
    "start": "Başlangıç (sn)",
    "end": "Bitiş (sn)",
    "audio_track": "Ses kanalı (0 = ilk)",
    "output": "Kaydedilecek dosya",
    "force": "Metni baştan çıkar (eski metin arşivlenir, düzenlemeler sıfırlanır)",
    "json_progress": "İlerlemeyi JSON satırlarıyla bildir",
    "quick": "Taslak (540×960, hızlı)",
    "revision": "Onaylanacak düzenleme no.",
    "expect_revision": "Beklenen düzenleme no.",
    "output_dir": "Çıktı klasörü",
    "out": "Çıktı klasörü",
    "section": "Yalnız bu aralık (ör. 10:00-25:00)",
    "use_permission": USE,
    "demo_permission": DEMO,
    "include_question": "Soruyu da ekle",
    "context": "Önceki/sonraki bölüm (sn)",
    "at": "Videoda konum (sn)",
    "used": "Klip kullanıldı mı?",
    "edits": "Düzeltme sayısı",
    "active_min": "Aktif çalışma (dk)",
    "total_min": "Bekleme dahil toplam (dk)",
    "method": "Yöntem",
    "fresh": "Önceki projeyi sürdürmeden yeni proje aç",
    "maximum": "En fazla klip (boş = otomatik)",
    "sensitivity": SENSITIVITY,
    "yes": "Uzun hazırlama süresini önceden onayla",
    "model": "Konuşma tanıma modeli",
    "allow_language_mismatch": "Ses Türkçe görünmese de devam et",
    "select_only": "Yalnız seçimi kaydet (önizleme üretme)",
    "style": "Altyazı stili",
    "snap": "Hizalama",
    "deep_analysis": "Derin analiz (yerel model; yoksa hızlı seçim)",
    "download_models": "Derin analiz modellerini indir (~5 GB, internet gerekir)",
    "start_word": "Başlangıcı kelime kaydır (− geri)",
    "end_word": "Bitişi kelime kaydır (− geri)",
    "replace": "Bul ve değiştir (iki değer)",
    "cue": "Altyazı numarası",
    "text": "Altyazının yeni metni",
    "split": "Altyazıyı ikiye böl",
    "split_at": "Bölmede ilk parçadaki kelime sayısı",
    "merge": "Sonraki altyazıyla birleştir",
    "reset_captions": "Altyazı düzeltmelerini sil, otomatiğe dön",
    "add_term": "Doğru yazımı hatırla",
    "dry_run": "Yalnız kaydedilecek dosya adını göster",
    "frame": "Görüntü",
    "crop": "Kırpma alanı (x, y, genişlik, yükseklik; 0–1)",
    "protect": "Korunan alanlar (x, y, genişlik, yükseklik; 0–1), boşlukla ayırın",
    "clear_protect": "Bütün korunan alanları kaldır",
}
CHOICES = {
    "yes": "Evet",
    "no": "Hayır",
    "manual": "Elle",
    "klipper": "Klipper",
    "reels": "Reels",
    "sade": "Sade",
    "word": "Kelime",
    "sentence": "Cümle",
    "free": "Serbest",
    "fit": "Tamamını göster",
    "crop": "Kırp (9:16)",
    **SENSITIVITIES,
}

# --- Adaylar ----------------------------------------------------------------
PREVIEW = "Video"
INSPECT = "Neden bu aday?"
BEFORE = "‹ Önceki 10 sn"
AFTER = "Sonraki 10 sn ›"
NO_CONTEXT = "Videonun başına/sonuna gelindi."
PLAY = "⏯"
PLAY_TIP = "Oynat / duraklat (boşluk)"
BACK = "⏪ 5 sn"
BACK_TIP = "5 sn geri (J)"
FORWARD = "5 sn ⏩"
FORWARD_TIP = "5 sn ileri (L)"
NO_MEDIA = "Video oynatıcı yüklenemedi. Oynatma kullanılamıyor."
PLAY_ERROR = "Video oynatılamadı"
REVIEW_COUNT = "Adaylar ({count})"
CANDIDATE = "{number} · {start}–{end} · {seconds} sn · {strength}\nAna fikir: {idea}"
STRENGTH = "Güç {strength}"
CONFIDENCE_STRONG = "Güçlü"
CONFIDENCE_MEDIUM = "Orta"
CONFIDENCE_WEAK = "Zayıf"
CONFIDENCE_DOTS = "{label} {filled}{empty}"
CONFIDENCE_UNAVAILABLE = "—"
CONFIDENCE_LEGACY = "eski ölçek"
CONFIDENCE_INVALID = "geçersiz puan"
CONFIDENCE_SCORE = "Puan {score}"
WHY_GOOD = "Neden seçildi"
WARNINGS_TITLE = "Dikkat"
WARNINGS = {
    "soru_eksik": "Soru kırpılmış olabilir",
    "olumsuzluk": "Olumsuz ifade var",
    "kisi_kurum_adi": "Kişi/kurum adı geçiyor",
    "tavsiye": "Tavsiye içeriyor",
}
NO_FLAGS = "Dikkat edilecek bir şey yok."
NONE = NO_CLIPS
NEXT_TRANSCRIBE = "Önce konuşmayı yazıya dökün."
NEXT_SUGGEST = "Konuşma metni hazır. Ana fikirleri bulmak için aramayı başlatın."
TRANSCRIBE = "Yazıya dök"
SUGGEST = "Ana fikirleri bul"
RETRANSCRIBE = "Yeniden yazıya dök"
RESUGGEST = "Ana fikirleri yeniden ara"
REJECT = "Ele"
REJECTED = "Elendi"
RESTORE = "Geri al"
PROOF = "Taslak izle"
APPROVE = "Onayla"
APPROVE_TIP = "Tam kalitede hazırlar ve onaylar"
EXPORT = "Dışa aktar"
APPROVAL = "Onay bekliyor"
APPROVED = "Onaylandı ✓"
REPROOF = "Değişti, yeniden onaylayın"
FORMAT = "Reels için hazır (1080×1920)"
FORMAT_TIP = "1080 × 1920 · H.264 · AAC · {} LUFS · MP4 + SRT + JSON"
MEASURE = "Pilot ölçümü"
SAVE_MEASURE = "Kaydet"
CLOSE = "Kapat"
OPEN_ERROR = "Proje açılamadı"
MISSING_GUI = "Masaüstü için uv sync --group gui çalıştırın."

# --- Klipler ----------------------------------------------------------------
SHOW = "Finder'da göster"
WATCH = "Paylaşmadan önce her klibi izleyin ve altyazıları kontrol edin."
NO_EXPORTS = "Henüz dışa aktarılmış klip yok."
RESULTS_COUNT = "Klipler ({count})"

# --- Düzenle ----------------------------------------------------------------
EDIT_TITLE = "Aday {}   ·   {}–{}"
TIME = "Süre"
CAPTIONS = "Altyazılar"
FRAMING = "Kadraj"
START_AT = "Başlangıç   {}"
END_AT = "Bitiş   {}"
LESS_WORD = "◀ 1 kelime"
MORE_WORD = "1 kelime ▶"
DURATION = "Süre {} sn {} (15–180 sn, ideal 90 sn'ye kadar)"
CLICK_SETS = "Metne tıklayınca:"
CLICK_START = "başlangıcı taşı"
CLICK_END = "bitişi taşı"
SENTENCE_SNAP = "Cümle başına/sonuna hizala"
CLICK_HINT = (
    "Tıkladığınız kelimeye hizalanır. ⌥ ile tıklarsanız tam o ana keser. "
    "Kısayollar: [ ] başlangıç, { } bitiş."
)
NO_WARNINGS = "Dikkat edilecek bir şey yok."
REVISION = "Düzenleme no. {}"
QUICK = "Taslak oluştur"
QUICK_AUTO = "Her değişiklikte taslağı yenile"
BACK_TO_REVIEW = "‹ Adaylar"
EXPORT_E = "Dışa aktar"
EXPORT_TIP = "Dışa aktar (⌘E)"
CUE_HEADERS = ("Zaman", "Metin", "Durum")
CUE_OK = "✓"
CUE_OVERFLOW = "✗ satıra sığmıyor"
CUE_FAST = "⚠ hızlı: {:.0f} karakter/sn"
SAVE_TEXT = "Kaydet"
SPLIT = "İkiye böl"
MERGE = "Sonrakiyle birleştir"
RESET = "Değişiklikleri geri al (otomatik altyazı)"
FIND = "Bul"
REPLACE = "Değiştir"
REPLACE_ALL = "Tümünü değiştir"
ADD_TERM = "Doğru yazımı hatırla"
TERM_HINT = (
    "Bu yazım sonraki videolarda kullanılır. Bu projedeki metin değişmez. "
    "Bu projeye de uygulamak için Adaylar ekranındaki “Yeniden yazıya dök”ü "
    "kullanın."
)
CAPTION_NOTE = "Elle düzelttiğiniz altyazıda kelime kelime vurgu kapanır."
MANUAL = "Elle düzeltildi"
AUTOMATIC = "Otomatik"
SELECT_CUE = "Önce bir altyazı satırı seçin."
MODE = "Görüntü"
FIT = "Tamamını göster"
CROP = "Kırp (9:16)"
FRAMING_NOTE = (
    "① Çerçeveyi sürükleyin, tekerlekle büyütün.\n"
    "② Logo veya konuğu korumak için “Korunan alan çiz”i seçip üzerine çizin.\n"
    "③ Kırpma korunan alanı keserse otomatik olarak “Tamamını göster”e geçilir.\n"
    "Sağdaki çizgiler Reels güvenli alanını ve altyazı konumunu gösterir."
)
SOURCE_FRAME = "Orijinal"
RESULT_FRAME = "Sonuç (9:16)"
DRAW_REGION = "Korunan alan çiz"
UNDO_REGION = "Sonuncuyu sil"
CLEAR_REGIONS = "Tümünü temizle"
SAVE_FRAME = "Kadrajı kaydet"
REGIONS = "{} korunan alan"
NO_STILL = "Videodan kare alınamadı; yaklaşık görünüm gösteriliyor."
FALLBACK_PREVIEW = "Korunan alan kesiliyor → Tamamını göster kullanılacak"
LOWER_THIRD = "isim bandı"
EDIT_ERROR = "Düzenleme ekranı açılamadı"
EXPORT_TITLE = "Dışa aktar"
TEMPLATE = "Altyazı stili"
TEMPLATE_NOTE = "Stili değiştirirseniz klibi yeniden onaylamanız gerekir."
TEMPLATE_CHANGED = "Stil değişti. Yeniden onaylayın."
TARGET = "Kaydedilecek yer:  {}"
TARGET_TAKEN = "{} zaten var; {} adıyla kaydedilecek."
EXPORT_NEEDS_APPROVAL = "Dışa aktarmadan önce klibi onaylayın."

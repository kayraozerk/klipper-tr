"""Turkish interface copy. CLI identifiers and log lines stay verbatim."""

TITLE = "Klipper"
HOME = "Başlangıç"
REVIEW = "Adaylar"
TOOLS = "Araçlar"
RESULTS = "Çıktılar"
OPEN = "Dosya Aç"
OPEN_PROJECT = "Proje klasörünü aç"
DROP = "Kaydı buraya sürükleyin"
INTRO = "Uzun bir kayıttaki ana fikirleri bulup her biri için altyazılı dikey klip oluşturun. Kaç klip çıkacağına uygulama karar verir."
RECENT = "Son projeler"
RECENT_NONE = "Henüz proje yok. Bir kayıt veya proje klasörü açın."
RECENT_ROW = "{}    ·    {} aday   /   {} çıktı"
USE = "Kaydı kullanma iznim var"
DEMO = "Demo ve README için ayrıca izin verildi"
AUTO = "Otomatik klip çıkar"
STEP = "Projeyi aç / adım adım"
SECTION = "Bölüm seçimi (isteğe bağlı)   10:00-25:00"
SECTION_NOTE = "Bölüm seçimi adım adım akışta geçerlidir."
CHECKING = "Ortam denetleniyor…"
STATUS = "Model  {} {}     ·     Çevrimdışı {}     ·     FFmpeg / libass {}     ·     Yazı tipi {}"
CHECK_FAILED = "Ortam denetlenemedi. Araçlar → doctor ile ayrıntıları görün."
START = "Çalıştır"
CANCEL = "İptal"
RETRY = "Yeniden başlat"
STOPPED = "İş iptal edildi."
READY = "Hazır"
DONE = "Tamamlandı"
FAIL = "İş başarısız oldu"
RUNNING = "{} çalışıyor…"
MISSING = "Bu alanı doldurun: {}"
INVALID = "Değeri kontrol edin: {}"
REQUIRED = "* Zorunlu alan"
HELP = "Komut yardımı"
GENERAL_HELP = "Genel yardım"
VERSION = "Sürüm"
DEFAULT = "Varsayılan"
DEFAULT_HINT = "Varsayılan: {}"
BROWSE = "Seç…"
FILE = "Dosya seçin"
FOLDER = "Klasör seçin"
SAVE = "Çıktı dosyasını seçin"
COMMANDS = {
    "doctor": "Ortamı denetle",
    "auto": AUTO,
    "init": "Proje oluştur",
    "transcribe": "Döküm oluştur",
    "suggest": "Adayları bul",
    "review": "Adayı incele",
    "edit": "Klibi düzelt",
    "proof": "Prova oluştur",
    "approve": "Provayı onayla",
    "export": "Dışa aktar",
    "measure": "Ölçüm kaydet",
    "cut": "Dikey kesit oluştur",
    "bench": "Performansı ölç",
    "gui": "Ana ekranı aç",
}
FIELDS = {
    "source": "Kaynak video",
    "project": "Proje klasörü",
    "candidate": "Aday kimliği veya sıra numarası",
    "start": "Başlangıç (sn)",
    "end": "Bitiş (sn)",
    "audio_track": "Ses izi (0 ilk iz)",
    "output": "Çıktı dosyası",
    "force": "Eski dökümü arşivle ve bağlı düzenlemeleri sıfırla",
    "json_progress": "İlerlemeyi JSON satırlarıyla bildir",
    "quick": "Hızlı prova (540 × 960)",
    "revision": "Onaylanacak güncel revizyon",
    "output_dir": "Çıktı klasörü",
    "out": "Çıktı klasörü",
    "section": "Bölüm (ör. 10:00-25:00)",
    "use_permission": USE,
    "demo_permission": DEMO,
    "include_question": "Soruyu dahil et",
    "context": "İki taraftaki bağlam (sn)",
    "at": "Kaynakta konum (sn)",
    "used": "Klip kullanıldı mı?",
    "edits": "Düzeltme sayısı",
    "active_min": "Aktif çalışma (dk)",
    "total_min": "Bekleme dahil toplam (dk)",
    "method": "Yöntem",
    "fresh": "Önceki projeyi sürdürmeden yeni proje aç",
    "maximum": "En fazla klip sayısı (boş: Otomatik)",
    "sensitivity": "Hassasiyet",
    "yes": "Uzun render süresini önceden onayla",
    "model": "Yerel model",
    "allow_language_mismatch": "Dil uyuşmazlığına rağmen devam et",
    "select_only": "Bağlam videosu üretmeden seçimi kaydet",
    "style": "Altyazı şablonu",
    "snap": "Sınırın oturacağı yer",
    "start_word": "Başlangıcı kelime kaydır (− geri)",
    "end_word": "Bitişi kelime kaydır (− geri)",
    "replace": "Bul ve değiştir (iki değer)",
    "cue": "Altyazı numarası",
    "text": "Altyazının yeni metni",
    "split": "Altyazıyı ikiye böl",
    "split_at": "Bölmede ilk parçadaki kelime sayısı",
    "merge": "Sonraki altyazıyla birleştir",
    "reset_captions": "Altyazı düzeltmelerini sil, otomatiğe dön",
    "add_term": "Sözlüğe eklenecek yazım",
    "dry_run": "Yalnız kaydedilecek dosya adını göster",
    "frame": "Kadraj modu",
    "crop": "9:16 kırpma dikdörtgeni (x,y,g,y; 0–1)",
    "protect": "Korunan bölgeler (x,y,g,y; 0–1), birden çoksa boşlukla ayırın",
    "clear_protect": "Bütün korunan bölgeleri kaldır",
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
    "fit": "Sığdır (fit)",
    "crop": "Sabit 9:16 kırpma",
    "selective": "Seçici",
    "balanced": "Dengeli",
    "generous": "Cömert",
}
PREVIEW = "Önizleme   /   9:16"
INSPECT = "İnceleme"
BEFORE = "‹ 10 sn öncesi"
AFTER = "10 sn sonrası ›"
NO_CONTEXT = "Bu yönde başka görüntü yok."
PLAY = "Oynat / Duraklat"
BACK = "−5 sn"
FORWARD = "+5 sn"
NO_MEDIA = "Qt Multimedia yüklenemedi. Oynatma kullanılamıyor."
PLAY_ERROR = "Video oynatılamadı"
CANDIDATE = "{}    {} – {}    ·    {:g} sn\n{}"
POINTS = "Puan  {:g}"
WARNINGS = {
    "soru_eksik": "Soru eksik",
    "olumsuzluk": "Olumsuzluk",
    "kisi_kurum_adi": "Kişi veya kurum adı",
    "tavsiye": "Tavsiye",
}
NO_FLAGS = "Eşleşen uyarı yok."
NONE = "Uygun aday bulunamadı."
NEXT_TRANSCRIBE = "Önce kaydı yazıya dökün."
NEXT_SUGGEST = "Döküm hazır. Adayları bulmak için taramayı başlatın."
REJECT = "Reddet"
REJECTED = "Reddedildi"
RESTORE = "Geri al"
PROOF = "Prova"
APPROVE = "Onayla"
EXPORT = "Dışa aktar"
APPROVAL = "Onay gerekli"
APPROVED = "Onaylandı"
REPROOF = "Yeniden prova gerekli"
FORMAT = "1080 × 1920   ·   H.264   ·   AAC   ·   {} LUFS\nMP4 + SRT + JSON"
MEASURE = "Ölçüm"
SAVE_MEASURE = "Ölçümü kaydet"
CLOSE = "Kapat"
SHOW = "Klasörde göster"
WATCH = "Paylaşmadan önce her klibi izleyin ve altyazıları kontrol edin."
OPEN_ERROR = "Proje açılamadı"
QUESTION_LIMIT = (
    "Soru eklenince süre 15–180 sn sınırının dışına çıkıyor. Bu seçim elendi."
)
NO_QUESTION = "Bu adayla ilişkili soru bulunamadı."
MISSING_GUI = "Masaüstü için uv sync --group gui çalıştırın."
TRANSCRIBED = "Döküm bölümü {}/{}"
NO_MODEL = "Yerel model bulunamadı veya eksik. Model kurulumunu kontrol edin."
MINUTES_ERROR = "Toplam süre aktif süreden kısa olamaz."
EDIT = "Düzelt"
EDIT_TITLE = "Düzelt   ·   aday {}   ·   {} – {}"
TIME = "Zaman"
CAPTIONS = "Altyazı"
FRAMING = "Kadraj"
START_AT = "Başlangıç   {}"
END_AT = "Bitiş   {}"
LESS_WORD = "− kelime"
MORE_WORD = "+ kelime"
DURATION = "Süre  {:.1f} sn   {}   (15–180 sn, tercihen 90 sn'ye kadar)"
CLICK_SETS = "Dökümde tıklama:"
CLICK_START = "Başlangıcı ayarlar"
CLICK_END = "Bitişi ayarlar"
SENTENCE_SNAP = "Cümle sınırına oturt"
CLICK_HINT = "Tıklanan sınır kelimeye oturur. Alt (⌥) ile tıklarsanız serbest keser. Kısayol: [ ] başlangıç, { } bitiş."
NO_WARNINGS = "Uyarı yok."
REVISION = "Revizyon {}"
QUICK = "Hızlı prova"
QUICK_AUTO = "Her düzeltmeden sonra hızlı prova"
BACK_TO_REVIEW = "Adaylara dön"
EXPORT_E = "Dışa Aktar  ⌘E"
CUE_HEADERS = ("Zaman", "Metin", "Durum")
CUE_OK = "✓"
CUE_OVERFLOW = "✗ taşma"
CUE_FAST = "⚠ hız {:.0f} kr/sn"
SAVE_TEXT = "Metni kaydet"
SPLIT = "Böl"
MERGE = "Sonrakiyle birleştir"
RESET = "Otomatik altyazıya dön"
FIND = "Bul"
REPLACE = "Değiştir"
REPLACE_ALL = "Tümünü değiştir"
ADD_TERM = "Sözlüğe ekle"
TERM_HINT = "Doğru yazımı sonraki dökümlerde kullanır. Bu projenin dökümü değişmez. Aynı kaydı yeniden döküme sokmak için --force gerekir."
CAPTION_NOTE = "Metin düzeltmesi dökümü yeniden çalıştırmaz. Elle düzeltilen altyazılarda kelime vurgusu kapanır. Anlam otomatik kısaltılmaz."
MANUAL = "Elle düzeltilmiş altyazı"
AUTOMATIC = "Otomatik altyazı"
SELECT_CUE = "Önce bir altyazı satırı seçin."
MODE = "Kadraj modu"
FIT = "Sığdır (fit)"
CROP = "Sabit 9:16 kırpma"
FRAMING_NOTE = "Kaynak karesinde 9:16 dikdörtgeni sürükleyin, tekerlekle büyütüp küçültün. Logo veya konuğu korumak için “Korunan bölge çiz” seçiliyken üzerine dikdörtgen çizin. Kırpma korunan bir bölgeyi keserse klip otomatik olarak sığdırılır. Kadraj değişikliği dökümü yeniden çalıştırmaz, onayı düşürür. Sağdaki çizgiler Instagram Reels güvenli alanını ve altyazı konumunu gösterir."
SOURCE_FRAME = "Kaynak karesi"
RESULT_FRAME = "9:16 sonuç"
DRAW_REGION = "Korunan bölge çiz"
UNDO_REGION = "Son bölgeyi sil"
CLEAR_REGIONS = "Bölgeleri temizle"
SAVE_FRAME = "Kadrajı kaydet"
REGIONS = "Korunan bölge: {}"
NO_STILL = "Kaynak karesi okunamadı; şematik önizleme gösteriliyor."
FALLBACK_PREVIEW = "Kırpma korunan bölgeyi kesiyor → sığdır (fit)"
LOWER_THIRD = "alt bant"
EDIT_ERROR = "Düzeltme görünümü açılamadı"
EXPORT_TITLE = "Dışa aktar"
TEMPLATE = "Altyazı şablonu"
TEMPLATE_NOTE = "Şablonu değiştirmek onayı düşürür; ardından yeniden Onayla gerekir."
TEMPLATE_CHANGED = "Şablon değişti. Onayla ile tam provayı yeniden onaylayın."
TARGET = "Kaydedilecek dosya:  {}"
TARGET_TAKEN = "{} zaten var. Üzerine yazılmaz; {} olarak kaydedilecek."
EXPORT_NEEDS_APPROVAL = "Dışa aktarmadan önce Onayla ile güncel revizyonu onaylayın."

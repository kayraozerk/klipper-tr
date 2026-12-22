"""Exercise the real desktop forms, process boundary and synthetic clip pipeline."""

import argparse
import json
import os
import shlex
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

import hashlib

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QLabel,
    QListView,
    QPushButton,
)
from pytestqt.qtbot import QtBot

from klipper import store
from klipper.application import editing
from klipper.captions.style import available_styles
from klipper.cli import build_parser
from klipper.desktop import strings as tr
from klipper.desktop.forms import Form, Tools, registry
from klipper.desktop.jobs import Job
from klipper.desktop.window import Window
from klipper.domain import CandidateFlag, Project, Range


def test_forms_cover_every_option(qtbot: QtBot) -> None:
    """Every parser action has a widget, including both boolean polarities."""
    parser = build_parser()
    commands = next(
        a for a in parser._actions if isinstance(a, argparse._SubParsersAction)
    )
    tools = Tools()
    qtbot.addWidget(tools)
    assert set(commands.choices) == set(tools.forms)
    for name, sub in commands.choices.items():
        form = tools.forms[name]
        for action in sub._actions:
            if (
                isinstance(action, argparse._HelpAction)
                or action.help == argparse.SUPPRESS
            ):
                continue
            assert action.dest in form.fields
            assert form.fields[action.dest].objectName() == action.dest
            assert action.option_strings == next(
                a.option_strings for a in form.actions if a.dest == action.dest
            )


EXAMPLES = [
    ["gui"],
    ["doctor", "--json-progress"],
    [
        "cut",
        "a b.mp4",
        "--start",
        "2.5",
        "--end",
        "8",
        "--audio-track",
        "1",
        "--output",
        "out.mp4",
    ],
    ["transcribe", "p", "--force", "--json-progress"],
    ["proof", "p", "--quick"],
    ["approve", "p", "--revision", "4"],
    ["export", "p", "--output-dir", "a b"],
    [
        "init",
        "s",
        "--section",
        "1:00-2:10",
        "--use-permission",
        "--no-demo-permission",
    ],
    ["suggest", "p", "--json-progress"],
    [
        "review",
        "p",
        "2",
        "--no-include-question",
        "--context",
        "9",
        "--at",
        "4",
        "--select-only",
        "--style",
        "sade",
    ],
    ["review", "p"],
    [
        "edit",
        "p",
        "2",
        "--start",
        "12.5",
        "--end",
        "50",
        "--snap",
        "sentence",
        "--start-word",
        "-1",
        "--end-word",
        "2",
        "--replace",
        "eski metin",
        "yeni metin",
        "--cue",
        "3",
        "--text",
        "Yeni metin",
        "--split",
        "--split-at",
        "2",
        "--merge",
        "--reset-captions",
        "--style",
        "sade",
        "--frame",
        "crop",
        "--crop",
        "0.3,0,0.3164,1",
        "--protect",
        "0.1,0.1,0.2,0.2",
        "--clear-protect",
        "--add-term",
        "Ad Soyad",
        "--json-progress",
    ],
    ["export", "p", "--dry-run"],
    [
        "measure",
        "p",
        "--used",
        "no",
        "--edits",
        "0",
        "--active-min",
        "1.5",
        "--total-min",
        "2",
        "--method",
        "manual",
        "--candidate",
        "c1",
    ],
    [
        "auto",
        "s",
        "--out",
        "o",
        "--fresh",
        "--yes",
        "--no-use-permission",
        "--demo-permission",
        "--max",
        "2",
        "--sensitivity",
        "selective",
        "--json-progress",
        "--model",
        "local",
    ],
    # Empty limit field: no --max flag, i.e. automatic.
    ["auto", "s", "--no-use-permission", "--no-demo-permission"],
    ["suggest", "p", "--max", "10", "--sensitivity", "generous"],
    ["bench", "s", "--max", "1", "--model", "small"],
    ["bench", "s", "--max", "999"],
]


def test_argv_examples_cover_every_subcommand() -> None:
    assert set(registry(build_parser())) == {example[0] for example in EXAMPLES}


@pytest.mark.parametrize("example", EXAMPLES)
def test_argv_round_trip(qtbot: QtBot, example: list[str]) -> None:
    parser = build_parser()
    name, *tokens = example
    form = Form(name, registry(parser)[name])
    qtbot.addWidget(form)
    for action in form.actions:
        field = form.fields[action.dest]
        if action.option_strings:
            flag = next((opt for opt in action.option_strings if opt in tokens), None)
            if not flag:
                continue
            if isinstance(field, QCheckBox):
                field.setChecked(not flag.startswith("--no-"))
                continue
            start = tokens.index(flag) + 1
            value = (
                shlex.join(tokens[start : start + action.nargs])
                if isinstance(action.nargs, int)
                else tokens[start]
            )
        else:
            if not tokens:
                continue
            value = tokens.pop(0)
        if isinstance(field, QComboBox):
            field.setCurrentIndex(field.findData(value))
        else:
            field.setText(value)
    assert parser.parse_args(form.arguments()) == parser.parse_args(example)


def test_repeated_option(qtbot: QtBot) -> None:
    """Several protected regions in one field become one flag each."""
    parser = build_parser()
    form = Form("edit", registry(parser)["edit"])
    qtbot.addWidget(form)
    form.fields["project"].setText("p")
    form.fields["protect"].setText("0.1,0.1,0.2,0.2 0.5,0.5,0.1,0.1")
    argv = form.arguments()
    assert argv[-2:] == [
        "--protect=0.1,0.1,0.2,0.2",
        "--protect=0.5,0.5,0.1,0.1",
    ]
    assert len(parser.parse_args(argv).protect) == 2
    form.fields["protect"].setText("0.1,0.1,0.2")
    with pytest.raises(ValueError):
        form.arguments()


def test_form_preserves_values_starting_with_a_dash(qtbot: QtBot) -> None:
    parser = build_parser()
    form = Form("cut", registry(parser)["cut"])
    qtbot.addWidget(form)
    form.fields["source"].setText("-source.mp4")
    form.fields["start"].setText("0")
    form.fields["end"].setText("1")
    form.fields["output"].setText("-my clip.mp4")
    argv = form.arguments()
    assert argv[1] == "./-source.mp4"
    assert "--output=-my clip.mp4" in argv
    parsed = parser.parse_args(argv)
    assert parsed.source == Path("-source.mp4")
    assert parsed.output == Path("-my clip.mp4")

    form = Form("edit", registry(parser)["edit"])
    qtbot.addWidget(form)
    form.fields["project"].setText("p")
    form.fields["start_word"].setText("-5")
    form.fields["text"].setText("--başlık")
    argv = form.arguments()
    assert "--start-word=-5" in argv
    assert "--text=--başlık" in argv
    parsed = parser.parse_args(argv)
    assert (parsed.start_word, parsed.text) == (-5, "--başlık")


@pytest.mark.parametrize(
    ("find", "replacement"),
    [("eski", "-yeni"), ("--cue", "yeni metin"), ("-eski", "--"), ("-eski", "")],
)
def test_replacement_preserves_dash_prefixed_values(
    window: Window, monkeypatch: pytest.MonkeyPatch, find: str, replacement: str
) -> None:
    parser = build_parser()
    form = window.tools.forms["edit"]
    form.fields["project"].setText("p")
    form.fields["replace"].setText(shlex.join([find, replacement]))
    assert parser.parse_args(form.arguments()).replace == [find, replacement]

    editor = window.editor
    editor.find.setText(find)
    editor.replacement.setText(replacement)
    calls: list[list[str]] = []
    monkeypatch.setattr(
        editor, "edit", lambda *args: calls.append(["edit", "p", *args])
    )
    editor.replace_all()
    assert parser.parse_args(calls[0]).replace == [find, replacement]


def test_bare_double_dash_shows_validation_in_desktop(
    window: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    tools = window.tools
    tools.combo.setCurrentIndex(tools.combo.findData("edit"))
    form = tools.forms["edit"]
    form.fields["project"].setText("p")
    form.fields["text"].setText("--")
    expected = tr.DASH_SEPARATOR.format(field=tr.FIELDS["text"])
    with pytest.raises(ValueError, match=expected):
        tools.command_line()

    editor = window.editor
    editor.text.setPlainText("--")
    monkeypatch.setattr(editor, "_cue", lambda: "1")
    messages: list[str] = []
    editor.message.connect(messages.append)
    editor.set_text()
    assert messages == [expected]


def test_future_command(qtbot: QtBot) -> None:
    parser = argparse.ArgumentParser()
    future = parser.add_subparsers().add_parser("future")
    future.add_argument("--allow-language-mismatch", action="store_true")
    future.add_argument("--scale", type=float)
    future.add_argument("--color", choices=("red", "blue"))
    form = Form("future", registry(parser)["future"])
    qtbot.addWidget(form)
    form.fields["allow_language_mismatch"].setChecked(True)
    form.fields["scale"].setText("1.5")
    form.fields["color"].setCurrentText("blue")
    assert form.arguments() == [
        "future",
        "--allow-language-mismatch",
        "--scale=1.5",
        "--color=blue",
    ]


def test_cancel_restart(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The helper waits on the first attempt and exits normally on retry."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "klipper.py").write_text("""
import time
from pathlib import Path
marker = Path('ready')
if not marker.exists():
    marker.touch()
    print('{"completed":1,"total":2}',flush=True)
    time.sleep(30)
else:
    print('done',end='')
""")
    job = Job()
    lines = []
    job.line.connect(lines.append)
    with qtbot.waitSignal(job.event, timeout=5000) as event:
        job.start(["auto", "s"])
    assert event.args == [{"completed": 1, "total": 2}]
    ticks = []
    QTimer.singleShot(30, lambda: ticks.append(job.running))
    qtbot.waitUntil(lambda: bool(ticks))
    assert ticks == [True]
    with qtbot.waitSignal(job.finished, timeout=5000) as stopped:
        job.cancel()
    assert stopped.args == [130]
    with qtbot.waitSignal(job.finished, timeout=5000) as restarted:
        job.restart()
    assert restarted.args == [0] and lines[-1] == "done"


@pytest.fixture
def window(qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Window:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("KLIPPER_OUTPUT_DIR", str(tmp_path / "çıktılar"))
    monkeypatch.setenv("KLIPPER_HOME", str(tmp_path / "settings"))
    widget = Window(
        settings=QSettings(str(tmp_path / "ui.ini"), QSettings.Format.IniFormat),
        check=False,
    )
    qtbot.addWidget(widget)
    widget.show()
    return widget


@pytest.fixture
def local_adapter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Inject ASR only into child interpreters, never into shipping code."""
    (tmp_path / "sitecustomize.py").write_text("""
from klipper import asr
from klipper.cli import session
from klipper.asr.adapters import DEFAULT_MODEL, Model, Token
from klipper.domain import Range
from pathlib import Path

class Adapter:
    adapter_version = engine_version = 'test'
    def __init__(self, model_id=DEFAULT_MODEL):
        self.model = Model(model_id,'local',{})
    def detect_language(self, wav):
        return 'tr', 0.95
    def recognize(self, wav, *, language, initial_prompt):
        with open('asr-calls', 'a') as calls:
            calls.write('call\\n')
        if Path('empty').exists():
            return []
        return [Token(text=text, range=Range(start_ms=start,end_ms=start+500))
                for text,start in [('Nasıl',5000),('başladınız?',11000),('Atölyeyi',14000),
                ('açmak',18000),('şart.',27000),('Çalışmalıyız.',45400)]]

session.MLXWhisper = asr.MLXWhisper = Adapter
""")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))


def wait_job(qtbot: QtBot, window: Window) -> None:
    qtbot.waitUntil(lambda: not window.job.running, timeout=60000)
    assert window.last_code == 0, window.log.toPlainText()


def test_auto_and_navigation(
    qtbot: QtBot, window: Window, recording: Path, local_adapter: None
) -> None:
    """Run real auto, including render, then preview a source-relative range."""
    window.choose(recording)
    window.home.use.click()
    window.home.auto.click()
    wait_job(qtbot, window)
    assert window.pages.currentWidget() is window.results
    (clip,) = window.results.paths
    assert clip.is_file() and clip.parent.samefile(
        Path.cwd() / "çıktılar" / recording.stem
    )
    assert json.loads(clip.with_suffix(".json").read_bytes())["permission"]["use"]
    assert window.results.player.media is None or Path(
        window.results.player.media.source().toLocalFile()
    ).samefile(clip)
    window.nav[window.review].click()
    review = window.review
    assert review.items.count() == 1
    assert review.timeline.intervals == [review.candidate.range]
    review.reject.click()
    assert not review.approve.isEnabled()
    review.reject.click()
    assert review.approve.isEnabled()
    window.nav[window.home].click()
    assert review.folder.parent.name in window.home.list.item(0).text()
    assert window.home.list.count() == 1
    window.home.list.itemActivated.emit(window.home.list.item(0))
    assert window.pages.currentWidget() is review
    # A second row can be measured without changing the first row's saved edit.
    project = store.open_project(review.folder)
    project.candidates.append(
        review.candidate.model_copy(
            update={
                "id": "answer",
                "origin": "manuel",
                "range": Range(start_ms=14000, end_ms=45900),
                "flags": [CandidateFlag(kind="olumsuzluk", match="değil")],
            }
        )
    )
    store.save_project(review.folder, project)
    window.open_project(review.folder)
    qtbot.keyClick(window, Qt.Key.Key_2)
    assert review.candidate.id == "answer" and review.player.start == 14000
    assert "değil" in review.details.toPlainText()
    review.before.click()
    assert (review.player.start, review.player.end) == (4000, 14000)
    review.player.pause()
    saved = (review.folder / "project.json").read_bytes()

    def fill_measurement() -> None:
        form = window.findChild(Form, "measurement")
        form.fields["edits"].setText("2")
        form.fields["active_min"].setText("1.5")
        form.parentWidget().findChild(QPushButton, "primary").click()

    QTimer.singleShot(0, fill_measurement)
    window.action("measure")
    wait_job(qtbot, window)
    assert review.candidate.id in (review.folder / "olcum.csv").read_text()
    assert (review.folder / "project.json").read_bytes() == saved


def test_step_context_and_approval(
    qtbot: QtBot, window: Window, recording: Path, local_adapter: None, tmp_path: Path
) -> None:
    pytest.importorskip("PySide6.QtMultimedia")
    pytest.importorskip("PySide6.QtMultimediaWidgets")
    from shutil import copyfile

    source = tmp_path / "s.mp4"
    copyfile(recording, source)
    window.choose(source)
    window.home.step.click()
    wait_job(qtbot, window)
    for action in ("transcribe", "suggest"):
        window.action(action)
        wait_job(qtbot, window)
    review = window.review
    player = review.player
    assert review.candidate and player.start == 5000
    review.after.click()
    assert (player.start, player.end) == (45900, 55900)
    qtbot.waitUntil(lambda: 45900 <= player.media.position() <= 47900, timeout=5000)
    review.before.click()
    assert (player.start, player.end) == (0, 5000)
    qtbot.keyClick(window, Qt.Key.Key_1)
    assert (player.start, player.end) == (5000, 45900)
    review.question.click()
    wait_job(qtbot, window)
    assert review.project.ui_state.include_question
    review.proof.click()
    wait_job(qtbot, window)
    assert "quick-" in player.media.source().fileName()
    assert not review.export.isEnabled()
    review.approve.click()
    wait_job(qtbot, window)
    assert review.export.isEnabled()
    review.export.click()
    wait_job(qtbot, window)
    assert window.pages.currentWidget() is window.results
    assert window.results.paths[0].is_file()


def test_empty_auto(
    qtbot: QtBot, window: Window, recording: Path, local_adapter: None
) -> None:
    Path("empty").touch()
    window.choose(recording)
    window.home.auto.click()
    wait_job(qtbot, window)
    assert window.pages.currentWidget() is window.review
    assert "Konuşma metninde cümle yok" in window.review.empty.text()
    assert not window.review.approve.isEnabled()


def test_tools_error_and_retry(
    qtbot: QtBot, window: Window, recording: Path, tmp_path: Path
) -> None:
    """Check a typed section, help options and Turkish CLI failure reporting."""
    from shutil import copyfile

    source = tmp_path / "source.mp4"
    copyfile(recording, source)
    window.choose(source)
    bar = window.home.bar
    if bar.media:
        qtbot.waitUntil(lambda: bar.duration > 0)
        qtbot.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.rect().center())
        assert "-" in window.home.section.text()
    window.home.section.setText("0:10-1:00")
    window.home.step.click()
    wait_job(qtbot, window)
    assert window.review.project.source.section.start_ms == 10000
    window.show_page(window.tools)
    window.tools.combo.setCurrentIndex(window.tools.combo.findData("suggest"))
    window.tools.submit()
    qtbot.waitUntil(lambda: not window.job.running)
    assert "Konuşma metni yok" in window.log.toPlainText()
    assert window.job.failure["error"] == "transcript_missing"
    assert window.log.isVisible()
    assert window.retry.isEnabled()
    window.retry.click()
    qtbot.waitUntil(lambda: not window.job.running)
    assert window.job.args.count("--json-progress") == 1
    assert "Konuşma metni yok" in window.state.text()


def test_editor_corrections_and_export(
    qtbot: QtBot, window: Window, recording: Path, local_adapter: None, tmp_path: Path
) -> None:
    """Corrections drop approval, snap to words, skip ASR and export the proof."""
    from shutil import copyfile

    source = tmp_path / "s.mp4"
    copyfile(recording, source)
    window.choose(source)
    window.home.use.click()
    window.home.step.click()
    wait_job(qtbot, window)
    for action in ("transcribe", "suggest"):
        window.action(action)
        wait_job(qtbot, window)
    review, editor = window.review, window.editor
    folder = review.folder
    calls = Path("asr-calls").read_text()
    transcript = (folder / "transcript.json").read_bytes()
    assert calls

    review.edit.click()
    wait_job(qtbot, window)
    assert window.pages.currentWidget() is editor
    editor.quick_auto.setChecked(False)
    assert editor.state.edit.range == review.candidate.range
    assert editor.state.edit.range.start_ms == 5000

    editor.approve.click()
    wait_job(qtbot, window)
    assert editor.state.approved and editor.badge.text() == tr.APPROVED
    assert editor.export.isEnabled()
    revision = editor.state.project.revision

    # Every correction raises the revision and drops the approval.
    editor.more_start.click()
    wait_job(qtbot, window)
    assert window.pages.currentWidget() is editor
    assert editor.state.edit.range.start_ms == 11000
    assert editor.state.project.revision == revision + 1
    assert not editor.state.approved and editor.badge.text() == tr.APPROVAL
    assert not editor.export.isEnabled()
    assert store.open_project(folder).edit.approved_revision is None
    assert "cümle ortasında" in editor.warnings.text()

    # A click inside a word seats the boundary on the word; Alt cuts freely.
    words = editor.words
    qtbot.mouseClick(words.viewport(), Qt.MouseButton.LeftButton, pos=words.point(2))
    wait_job(qtbot, window)
    assert editor.state.edit.range.start_ms == 14000
    qtbot.mouseClick(
        words.viewport(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.AltModifier,
        words.point(2),
    )
    wait_job(qtbot, window)
    assert 14000 < editor.state.edit.range.start_ms < 14500
    qtbot.mouseClick(
        words.viewport(), Qt.MouseButton.LeftButton, pos=words.point(0, 0.8)
    )
    wait_job(qtbot, window)
    assert editor.state.edit.range.start_ms == 5000
    assert editor.edits == 4

    # Caption text corrections reuse the saved transcript.
    editor.tabs.setCurrentIndex(1)
    editor.table.setCurrentCell(0, 1)
    editor.text.setPlainText("Nasıl başladınız")
    editor.save_text.click()
    wait_job(qtbot, window)
    assert editor.state.manual and editor.state.cues[0].text == "Nasıl başladınız"
    assert editor.table.item(0, 2).text().startswith("⚠ hız")  # 16 chars in 0.78 s
    assert Path("asr-calls").read_text() == calls
    assert (folder / "transcript.json").read_bytes() == transcript
    assert "LUFS" in editor.format.toolTip()

    # Saving unchanged text is not counted and keeps the revision.
    revision = editor.state.project.revision
    editor.save_text.click()
    wait_job(qtbot, window)
    assert editor.state.project.revision == revision and editor.edits == 5

    # A line saved from an outdated screen is rejected and the view reloads.
    editing.apply(folder, None, editing.Changes(end_words=-1))
    editor.table.setCurrentCell(0, 1)
    editor.text.setPlainText("Eski ekran")
    editor.save_text.click()
    qtbot.waitUntil(lambda: not window.job.running, timeout=60000)
    assert "başka yerde değişti" in window.state.text()
    assert editor.state.project.revision == revision + 1
    assert all(cue.text != "Eski ekran" for cue in editor.state.cues)
    assert editor.edits == 5
    editing.apply(folder, None, editing.Changes(end_words=1))

    # An export from a stale approved screen is rejected, too.
    editor.reload()
    editor.approve.click()
    wait_job(qtbot, window)
    assert editor.state.approved
    editing.apply(folder, None, editing.Changes(style="sade"))
    QTimer.singleShot(
        0,
        lambda: (
            editor.findChild(QDialog, "export")
            .findChild(QPushButton, "primary")
            .click()
        ),
    )
    window.export()
    qtbot.waitUntil(lambda: not window.job.running, timeout=60000)
    assert "başka yerde değişti" in window.state.text()
    assert not editor.state.approved and not store.open_project(folder).exports
    assert window.pages.currentWidget() is editor

    editor.approve.click()
    wait_job(qtbot, window)
    assert editor.state.approved
    proof = json.loads((folder / "cache" / "proofs" / "full.json").read_bytes())
    targets, measured = [], []

    def export() -> None:
        dialog = editor.findChild(QDialog, "export")
        targets.append(dialog.findChild(QLabel, "target").text())
        dialog.findChild(QPushButton, "primary").click()

    def measure() -> None:
        form = window.findChild(Form, "measurement")
        if form is None:
            QTimer.singleShot(50, measure)
            return
        measured.append((form.fields["edits"].text(), form.fields["active_min"].text()))
        form.parentWidget().reject()

    QTimer.singleShot(0, export)
    QTimer.singleShot(0, measure)
    window.export()
    wait_job(qtbot, window)
    qtbot.waitUntil(lambda: bool(measured))
    assert "c1.mp4" in targets[0]
    (clip,) = window.results.paths
    assert window.pages.currentWidget() is window.results
    assert hashlib.sha256(clip.read_bytes()).hexdigest() == proof["sha256"]
    assert (
        json.loads(clip.with_suffix(".json").read_bytes())["sha256"] == proof["sha256"]
    )
    assert "Nasıl başladınız" in clip.with_suffix(".srt").read_text()
    assert measured[0][0] == "5"

    # The review screen pins its selection to the revision it shows.
    window.show_page(review)
    window.open_project(folder)
    shown = review.project.revision
    editing.apply(folder, None, editing.Changes(style="reels"))
    review.approve.click()
    qtbot.waitUntil(lambda: not window.job.running, timeout=60000)
    assert "başka yerde değişti" in window.state.text()
    assert window.job.args[0] == "review"
    assert review.project.revision == shown + 1
    assert store.open_project(folder).edit.approved_revision is None
    review.approve.click()
    wait_job(qtbot, window)
    assert store.open_project(folder).edit.approved_revision == review.project.revision


def test_editor_framing(
    qtbot: QtBot, window: Window, recording: Path, local_adapter: None, tmp_path: Path
) -> None:
    """The Kadraj tab crops, protects regions and falls back to fit without ASR."""
    from shutil import copyfile

    source = tmp_path / "s.mp4"
    copyfile(recording, source)
    window.choose(source)
    window.home.use.click()
    window.home.step.click()
    wait_job(qtbot, window)
    for action in ("transcribe", "suggest"):
        window.action(action)
        wait_job(qtbot, window)
    review, editor = window.review, window.editor
    folder = review.folder
    calls = Path("asr-calls").read_text()
    transcript = (folder / "transcript.json").read_bytes()
    review.edit.click()
    wait_job(qtbot, window)
    editor.quick_auto.setChecked(False)
    editor.tabs.setCurrentIndex(2)
    assert "v0.4" not in tr.FRAMING_NOTE + tr.CROP
    view = editor.source_view
    assert view.pixmap is not None  # a real frame of the source
    assert editor.state.edit.layout == "fit" and view.crop is None

    editor.approve.click()
    wait_job(qtbot, window)
    revision = editor.state.project.revision
    assert editor.state.approved

    # An approval whose proof no longer matches the render recipe is not shown
    # as approved (e.g. a proof made before the loudness change).
    manifest = folder / "cache" / "proofs" / "full.json"
    saved = manifest.read_bytes()
    data = json.loads(saved)
    manifest.write_text(json.dumps({**data, "render_key": "0" * 64}))
    editor.reload()
    assert editor.badge.text() == tr.REPROOF and not editor.export.isEnabled()
    manifest.write_bytes(saved)
    editor.reload()
    assert editor.badge.text() == tr.APPROVED

    editor.layout_box.setCurrentIndex(editor.layout_box.findData("crop"))
    editor.choose_layout()
    wait_job(qtbot, window)
    edit = editor.state.edit
    assert edit.layout == "crop" and edit.crop_rect is not None
    assert editor.state.project.revision == revision + 1
    assert not editor.state.approved and editor.badge.text() == tr.APPROVAL
    assert view.crop is not None

    # Drag the crop to the left edge and draw a logo outside it.
    before = view.crop
    centre = view.box(before).center()
    qtbot.mousePress(view, Qt.MouseButton.LeftButton, pos=centre.toPoint())
    qtbot.mouseRelease(view, Qt.MouseButton.LeftButton, pos=view.at(0.0, 0.5).toPoint())
    assert view.crop[0] < before[0]
    editor.draw_region.click()
    assert view.drawing
    qtbot.mousePress(view, Qt.MouseButton.LeftButton, pos=view.at(0.75, 0.05).toPoint())
    qtbot.mouseRelease(
        view, Qt.MouseButton.LeftButton, pos=view.at(0.95, 0.3).toPoint()
    )
    assert len(view.regions) == 1 and editor.frame.fallback
    editor.save_frame.click()
    wait_job(qtbot, window)
    state = editor.state
    assert len(state.edit.protected_regions) == 1
    assert state.edit.crop_rect.x < before[0]
    assert state.framing.fallback and state.framing.layout == "fit"
    assert "fit" in editor.frame_warnings.text()

    editor.clear_regions.click()
    editor.save_frame.click()
    wait_job(qtbot, window)
    assert editor.state.edit.protected_regions == []
    assert editor.state.framing.layout == "crop"
    assert not editor.state.framing.fallback

    editor.layout_box.setCurrentIndex(editor.layout_box.findData("fit"))
    editor.choose_layout()
    wait_job(qtbot, window)
    assert editor.state.edit.layout == "fit" and editor.state.edit.crop_rect is None
    assert Path("asr-calls").read_text() == calls
    assert (folder / "transcript.json").read_bytes() == transcript


@pytest.mark.parametrize("steps", [6, 40])
def test_wheel_crop_is_always_savable(qtbot: QtBot, steps: int) -> None:
    """Shrinking with the wheel keeps the render's even-pixel 9:16 rectangle."""
    from klipper.application import framing
    from klipper.desktop.editor import SourceView, rect_text, snap_crop
    from klipper.domain import NormalizedRect

    view = SourceView()
    qtbot.addWidget(view)
    view.source = (160, 90)
    view.crop = snap_crop(framing.default_crop(160, 90), 160, 90)
    for _ in range(steps):
        view.resize_crop(1 / 1.05)
    x, y, w, h = (float(v) for v in rect_text(view.crop).split(","))
    sent = NormalizedRect(x=x, y=y, width=w, height=h)
    framing.check_crop(sent, 160, 90)
    assert framing.snap(sent, 160, 90)[2] >= 50  # the minimum on a 90 px frame


def test_preview_uses_display_size(qtbot: QtBot) -> None:
    """A 720x576 SAR 2:1 crop fills the 9:16 preview like the render."""
    from klipper.application import framing
    from klipper.desktop.editor import Frame, snap_crop

    frame = Frame()
    qtbot.addWidget(frame)
    frame.resize(180, 320)
    frame.show_source(1440, 576, 1382)
    crop = snap_crop(framing.default_crop(1440, 576), 1440, 576)
    frame.show_framing(None, crop, [])
    image = frame.grab().toImage()
    for point in ((3, 3), (176, 3), (3, 300), (176, 300)):
        assert image.pixelColor(*point).name() == "#36557a"


@pytest.mark.parametrize("value", ["0", "-1", "1.5", "abc", "1000", "21474836480"])
def test_limit_field_rejects_what_the_cli_rejects(qtbot: QtBot, value: str) -> None:
    """The tool form validates --max with the CLI's own parser function."""
    parser = build_parser()
    form = Form("auto", registry(parser)["auto"])
    qtbot.addWidget(form)
    form.fields["source"].setText("s")
    field = form.fields["maximum"]
    field.setText(value)
    assert not field.hasAcceptableInput()
    with pytest.raises(ValueError):
        form.arguments()
    with pytest.raises(SystemExit):
        parser.parse_args(["auto", "s", "--max", value])


def test_home_auto_passes_no_fixed_limit(qtbot: QtBot, tmp_path: Path) -> None:
    """The main menu runs auto without a hidden clip count (automatic)."""
    from klipper.desktop.home import Home

    home = Home(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    qtbot.addWidget(home)
    home.source = tmp_path / "v.mp4"
    with qtbot.waitSignal(home.requested) as signal:
        home.submit(True)
    argv = signal.args[0]
    assert argv[0] == "auto" and "--max" not in argv
    assert "--no-use-permission" in argv
    assert "üç" not in tr.INTRO


# --- v1.1 interface: navigation, Ana Menü parity, settings, progress ---------


def fill(form: Form, argv: list[str]) -> None:
    """Enter an argv into a generated form the way a person would."""
    _, *tokens = argv
    for action in form.actions:
        field = form.fields[action.dest]
        if action.option_strings:
            flag = next((opt for opt in action.option_strings if opt in tokens), None)
            if not flag:
                continue
            if isinstance(field, QCheckBox):
                field.setChecked(not flag.startswith("--no-"))
                continue
            value = tokens[tokens.index(flag) + 1]
        else:
            if not tokens:
                continue
            value = tokens.pop(0)
        if isinstance(field, QComboBox):
            field.setCurrentIndex(field.findData(value))
        else:
            field.setText(value)


def test_projectless_start_hides_project_tabs(window: Window) -> None:
    assert window.nav[window.home].text() == "Ana Menü"
    assert window.nav[window.home].isVisible()
    for page in (window.review, window.editor, window.results):
        assert not window.nav[page].isVisible()
    assert [tab.text() for tab in window.nav.values()] == [
        "Ana Menü",
        "Adaylar",
        "Düzenle",
        "Klipler",
    ]
    assert window.windowTitle() == tr.TITLE
    # Gelişmiş lives in the ⋯ menu, not in the tab bar.
    assert window.more.menu().actions()[0].text() == tr.TOOLS_MENU
    window.advanced.trigger()
    assert window.pages.currentWidget() is window.tools
    assert not any(tab.isChecked() for tab in window.nav.values())
    assert not window.log.isVisible()
    assert window.home.stack.currentIndex() == 0
    assert "en fazla üç" not in tr.INTRO.casefold()


def test_home_advanced_and_cli_agree(
    qtbot: QtBot, window: Window, recording: Path, local_adapter: None, tmp_path: Path
) -> None:
    """Equal input on the three surfaces gives equal candidates and settings."""
    import subprocess
    import sys

    home = window.home
    window.choose(recording)
    assert home.stack.currentIndex() == 1
    home.section.setText("0:00-1:05")
    home.use.setChecked(True)
    home.explicit_output = tmp_path / "a"
    if "sensitivity" in home.options:
        home.limit.setValue(4)
        home.sensitivity.setCurrentIndex(home.sensitivity.findData("generous"))
    parser = build_parser()
    for automatic, name in ((True, "auto"), (False, "init")):
        argv = home.arguments(automatic)
        form = window.tools.forms[name]
        fill(form, argv)
        assert parser.parse_args(form.arguments()) == parser.parse_args(argv)
    argv = home.arguments(True)
    home.auto.click()
    wait_job(qtbot, window)
    folder = window.review.folder
    mine = store.open_project(folder)
    assert folder.parent == tmp_path / "a" / recording.stem
    assert mine.candidates
    other = [*argv]
    other[other.index("--out") + 1] = str(tmp_path / "b")
    subprocess.run(
        [sys.executable, "-m", "klipper", *other], check=True, capture_output=True
    )
    theirs = store.open_project(tmp_path / "b" / recording.stem / ".klipper")
    assert [c.range for c in theirs.candidates] == [c.range for c in mine.candidates]
    assert [c.sentence_ids for c in theirs.candidates] == [
        c.sentence_ids for c in mine.candidates
    ]
    assert theirs.permission == mine.permission and mine.permission.use
    assert theirs.source.section == mine.source.section
    assert mine.source.section.end_ms == 65000
    # Candidate IDs are stable: the terminal's suggest on the same project keeps them.
    subprocess.run(
        [sys.executable, "-m", "klipper", "suggest", str(folder)],
        check=True,
        capture_output=True,
    )
    assert [c.id for c in store.open_project(folder).candidates] == [
        c.id for c in mine.candidates
    ]


def test_output_priority_matches_cli(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from klipper.application.layout import output_root
    from klipper.desktop import preferences as prefs

    settings = QSettings(str(tmp_path / "p.ini"), QSettings.Format.IniFormat)
    parser = build_parser()

    def cli_root(explicit: Path | None = None) -> Path:
        argv = ["auto", "v.mp4", *prefs.out_args(settings, explicit)]
        return output_root(parser.parse_args(argv).out)

    monkeypatch.delenv("KLIPPER_OUTPUT_DIR", raising=False)
    assert prefs.output(settings) == (output_root(), "default")
    assert prefs.out_args(settings) == [] and cli_root() == output_root()
    settings.setValue(prefs.OUTPUT, str(tmp_path / "saved"))
    assert prefs.output(settings) == (tmp_path / "saved", "saved")
    assert cli_root() == tmp_path / "saved"
    monkeypatch.setenv("KLIPPER_OUTPUT_DIR", str(tmp_path / "env"))
    assert prefs.output(settings) == (tmp_path / "env", "environment")
    assert cli_root() == tmp_path / "env"
    assert prefs.output(settings, tmp_path / "mine") == (tmp_path / "mine", "explicit")
    assert cli_root(tmp_path / "mine") == tmp_path / "mine"


def test_settings_set_new_run_defaults(
    qtbot: QtBot, window: Window, recording: Path, tmp_path: Path
) -> None:
    from klipper.desktop import preferences as prefs
    from klipper.desktop.settings import Settings

    assert "deep_analysis" in window.home.options
    dialog = Settings(window.settings, window, deep=True)
    qtbot.addWidget(dialog)
    assert dialog.limit.text() == tr.LIMIT_AUTO  # Kayra: automatic by default
    assert not dialog.permission.isChecked()
    assert prefs.deep_analysis(window.settings)  # Kayra: deep analysis on
    assert not dialog.deep.isHidden() and dialog.deep.isChecked()
    dialog.deep.setChecked(False)
    dialog.limit.setValue(3)
    dialog.sensitivity.setCurrentIndex(dialog.sensitivity.findData("selective"))
    dialog.permission.setChecked(True)
    dialog.chosen = tmp_path / "klipler"
    dialog.save()
    assert prefs.limit(window.settings) == 3
    assert prefs.saved_output(window.settings) == tmp_path / "klipler"
    window.choose(recording)
    home = window.home
    assert home.limit.value() == 3 and home.use.isChecked()
    # Deep analysis off in Ayarlar: this run asks for fast selection.
    assert not home.deep.isHidden() and not home.deep.isChecked()
    assert home.arguments(True)[-1] == "--fast"
    home.deep.setChecked(True)
    assert "--fast" not in home.arguments(True)  # --deep is the CLI default
    assert home.note.text() == tr.LIMIT_NOTE.format(count=3)
    # KLIPPER_OUTPUT_DIR (set by the fixture) outranks the saved folder.
    assert "--out" not in home.arguments(True)
    assert home.output.text().endswith(recording.stem)
    home.limit.setValue(0)
    assert home.limit.text() == tr.LIMIT_AUTO
    assert home.note.text() == tr.LIMIT_NOTE_AUTO
    assert "--max" not in home.arguments(True)


def test_render_budget_asks_then_retries_with_yes(
    window: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A render_budget event leads to a dialog, then the same call plus --yes."""
    launched = []
    monkeypatch.setattr(window, "launch", launched.append)
    answers = iter([True, False])
    asked = []

    def ask(message: str) -> bool:
        asked.append(message)
        return next(answers)

    monkeypatch.setattr(window, "ask_budget", ask)
    window.job.args = ["auto", "v.mp4", "--json-progress"]
    for _ in range(2):  # first answer: Hazırla, second: Vazgeç
        window.data, window.paths, window.queue = {}, [], []
        window.budget = None
        window.event_data(
            {"message": "…", "code": "render_budget", "estimate_s": 900, "clips": 40}
        )
        window.finished(1)
    assert launched == [["auto", "v.mp4", "--json-progress", "--yes"]]
    assert "40 klip" in asked[0] and "15 dk" in asked[0]
    assert len(launched) == 1
    assert window.state.text() == tr.BUDGET_SKIPPED


def test_progress_names_the_phase_and_time_left(
    window: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    from klipper.desktop import window as module

    clock = iter([100.0, 130.0, 160.0])
    monkeypatch.setattr(module.time, "monotonic", lambda: next(clock))
    window.job.args = ["auto", "v.mp4"]
    first = window.stage_text({"stage": "transcribe", "completed": 1, "total": 5})
    assert first == "Konuşma metne dökülüyor · 1/5 bölüm"
    second = window.stage_text({"stage": "transcribe", "completed": 2, "total": 5})
    assert second.endswith("~2 dk kaldı")
    render = window.stage_text({"stage": "render", "completed": 0, "total": 3})
    assert render == "Klipler oluşturuluyor · 0/3 klip"
    assert window.stage_text({"stage": "suggest"}) == "Ana fikirler aranıyor…"


def test_reasons_read_as_plain_turkish() -> None:
    from klipper.desktop.review import why

    assert why(
        ["Temiz başlangıç +1", "Konu eşleşmesi +3", "Soru eksik (neden) +0", "x -1"]
    ) == ["✓  Temiz başlangıç", "✓  Konu eşleşmesi", "–  x"]
    assert why(["Güven 0,82", "Anahtar cümle: “a”", "Hikâye veya anekdot"]) == [
        "✓  Hikâye veya anekdot"
    ]


def test_review_displays_strength_without_exposing_legacy_points(
    window: Window, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    review = window.review
    monkeypatch.setattr(review, "replay", lambda: None)
    fixture = Path(__file__).resolve().parents[1] / "fixtures" / "project.json"
    project = Project.model_validate_json(fixture.read_bytes())
    candidate = project.candidates[0]
    candidate.score = 7
    cache = tmp_path / "cache" / "selection.json"
    cache.parent.mkdir()
    cache.write_text(
        json.dumps(
            {
                "version": 1,
                "selector": "deep",
                "candidates": [{"id": candidate.id, "title": "Uzun başlık " * 35}],
            }
        ),
        encoding="utf-8",
    )
    review.open(tmp_path, project, [])
    assert "Uzun başlık" in review.items.item(0).text()
    assert review.items.wordWrap()
    assert (
        review.items.horizontalScrollBarPolicy()
        == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    )
    assert review.items.verticalScrollMode() == QListView.ScrollMode.ScrollPerPixel
    assert review.items.resizeMode() == QListView.ResizeMode.Adjust
    assert "Güç —" in review.details.toPlainText()
    assert review.details.toolTip() == "eski ölçek"
    assert candidate.score == 7

    candidate.score = 0.72
    review.open(tmp_path, project, [])
    assert "Güç Orta ●●●●○" in review.details.toPlainText()
    assert review.details.toolTip() == "Puan 0,72"
    assert "0,72" not in review.details.toPlainText()


@pytest.mark.parametrize(
    ("metadata", "score", "label", "tooltip"),
    [
        (None, 0, "—", "eski ölçek"),
        ({"version": 1}, 1, "—", "eski ölçek"),
        ({"version": 1}, -1, "—", "eski ölçek"),
        ({"version": 1, "selector": []}, 0.72, "Güçlü", "Puan 0,72"),
        ({"version": 1, "selector": "rules"}, 1, "Güçlü", "Puan 1,00"),
    ],
)
def test_review_handles_missing_and_invalid_selector_metadata(
    window: Window,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    metadata: dict[str, object] | None,
    score: float,
    label: str,
    tooltip: str,
) -> None:
    review = window.review
    monkeypatch.setattr(review, "replay", lambda: None)
    fixture = Path(__file__).resolve().parents[1] / "fixtures" / "project.json"
    project = Project.model_validate_json(fixture.read_bytes())
    candidate = project.candidates[0]
    candidate.score = score
    if metadata is not None:
        cache = tmp_path / "cache" / "selection.json"
        cache.parent.mkdir()
        cache.write_text(json.dumps(metadata), encoding="utf-8")
    review.open(tmp_path, project, [])
    assert f"Güç {label}" in review.details.toPlainText()
    assert review.details.toolTip() == tooltip
    assert review.items.item(0).toolTip() == tooltip
    assert candidate.score == score


def test_review_discovers_user_template_and_reads_its_loudness(
    window: Window, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from klipper.desktop.review import fill_templates

    styles = tmp_path / "settings" / "sablonlar"
    styles.mkdir(parents=True, exist_ok=True)
    original = available_styles()["reels"].read_text(encoding="utf-8")
    (styles / "custom.yaml").write_text(
        original.replace("lufs: -14", "lufs: -19"), encoding="utf-8"
    )
    review = window.review
    monkeypatch.setattr(review, "replay", lambda: None)
    fixture = Path(__file__).resolve().parents[1] / "fixtures" / "project.json"
    review.open(tmp_path, Project.model_validate_json(fixture.read_bytes()), [])
    fill_templates(review.style_box, "custom")
    assert review.style_box.currentData() == "custom"
    assert "−19 LUFS" in review.format.toolTip()
    review.style_box.setCurrentIndex(review.style_box.findData("reels"))
    assert "−14 LUFS" in review.format.toolTip()


def test_deep_fallback_is_shown_after_the_run(
    window: Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The fallback reason stays in the status line, not only in the log."""
    from klipper.desktop import preferences as prefs

    launched: list[list[str]] = []

    def start(args: list[str]) -> None:
        window.job.args = args.copy()
        launched.append(args)

    monkeypatch.setattr(window.job, "start", start)
    window.launch(["suggest", "p"])
    window.event_data(
        {
            "message": "Derin analiz kullanılamadı: x; hızlı seçim kullanıldı.",
            "code": "deep_fallback",
            "fallback_reason": "Qwen3 8B (4-bit) indirilmemiş",
        }
    )
    window.event_data({"message": "3 aday"})
    assert window.deep_notice == (
        "Derin analiz kullanılamadı: Qwen3 8B (4-bit) indirilmemiş; "
        "hızlı seçim kullanıldı."
    )
    window.launch(["suggest", "p"])
    assert window.deep_notice is None
    # The Adaylar "suggest" button follows the saved preference.
    window.settings.setValue(prefs.DEEP, False)
    monkeypatch.setattr(window, "run", launched.append)
    window.review.folder = Path("/tmp/proje/.klipper")
    window.action("suggest")
    assert launched[-1] == ["suggest", "/tmp/proje/.klipper", "--fast"]
    window.settings.setValue(prefs.DEEP, True)
    window.action("suggest")
    assert launched[-1] == ["suggest", "/tmp/proje/.klipper"]

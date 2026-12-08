"""Live section rendering."""

import asyncio
import io
import sys

from rich.spinner import Spinner
from rich.style import Style
from rich.text import Text

from wok.ui import Section, Summary, _render, run_parallel


def test_section_spinner_persists_and_advances(monkeypatch) -> None:
    created: list[Spinner] = []

    def tracking(
        name: str, text: str = "", *, style: str | None = None, speed: float = 1.0
    ) -> Spinner:
        spinner = Spinner(name, text=text, style=style, speed=speed)
        created.append(spinner)
        return spinner

    monkeypatch.setattr("wok.ui.Spinner", tracking)
    section = Section("umbrella")
    _render([section])
    _render([section])
    assert created == [section.spinner]
    assert str(section.spinner.render(1.0)) != str(section.spinner.render(1.2))


def _text(sections: list[Section]) -> list[str]:
    return [
        str(item) if isinstance(item, Text) else "<spinner>"
        for item in _render(sections).renderables
    ]


def _finished(name: str, summary: Summary | None, *, ok: bool = True) -> Section:
    section = Section(name)
    section.done = True
    section.ok = ok and (summary is None or summary.ok)
    section.summary = summary
    return section


def test_render_success_with_summary_is_one_line() -> None:
    section = _finished("sub", Summary("already up to date"))
    section.feed("noise\n")
    assert _text([section]) == ["✓ sub: already up to date"]


def test_render_success_without_summary_is_hidden() -> None:
    section = _finished("umbrella", None)
    section.feed("committed\n")
    assert _text([section]) == []


def test_render_failure_shows_summary_and_log_tail() -> None:
    section = _finished("sub", Summary("failed to push", ok=False), ok=False)
    for number in range(10):
        section.feed(f"line {number}\n")
    lines = _text([section])
    assert lines[0] == "✗ sub: failed to push"
    assert lines[1:] == [f"  line {number}" for number in range(2, 10)]


def test_render_failure_without_summary() -> None:
    section = _finished("sub", None, ok=False)
    section.feed("boom\n")
    assert _text([section]) == ["✗ sub", "  boom"]


def test_render_not_ok_summary_renders_as_failure() -> None:
    section = _finished("sub", Summary("merge conflicts", ok=False))
    assert _text([section]) == ["✗ sub: merge conflicts"]


def test_render_running_section_uses_spinner() -> None:
    assert _text([Section("sub")]) == ["<spinner>"]


class _Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


async def _work(item: str) -> str:
    return item.upper()


def _summarize(item: str, result: str | BaseException) -> Summary | None:
    if isinstance(result, BaseException):
        return Summary(f"failed {item}", ok=False)
    return Summary(f"did {result}")


def _run(stderr: io.StringIO, out: io.StringIO) -> list[str | BaseException]:
    return asyncio.run(run_parallel(["a", "b"], _work, 2, summary=_summarize, out=out))


def test_run_parallel_live_tty_stdout_is_silent(monkeypatch) -> None:
    stderr, out = _Tty(), _Tty()
    monkeypatch.setattr(sys, "stderr", stderr)
    assert _run(stderr, out) == ["A", "B"]
    assert out.getvalue() == ""
    rendered = stderr.getvalue()
    assert "✓ a: did A" in rendered
    assert "✓ b: did B" in rendered


def test_run_parallel_live_non_tty_stdout_gets_lines(monkeypatch) -> None:
    stderr, out = _Tty(), io.StringIO()
    monkeypatch.setattr(sys, "stderr", stderr)
    _run(stderr, out)
    assert out.getvalue() == "- 'a': did A\n- 'b': did B\n"


def test_run_parallel_plain_stderr_gets_lines_and_blocks(monkeypatch) -> None:
    stderr, out = io.StringIO(), _Tty()
    monkeypatch.setattr(sys, "stderr", stderr)
    _run(stderr, out)
    assert out.getvalue() == "- 'a': did A\n- 'b': did B\n"
    assert "== a (ok) ==" in stderr.getvalue()
    assert "== b (ok) ==" in stderr.getvalue()


def test_run_parallel_stream_mode_writes_lines(monkeypatch) -> None:
    stderr, out = _Tty(), _Tty()
    monkeypatch.setattr(sys, "stderr", stderr)
    asyncio.run(
        run_parallel(["a"], _work, 1, summary=_summarize, out=out, interactive=True)
    )
    assert out.getvalue() == "- 'a': did A\n"
    assert "== a ==" in stderr.getvalue()


def test_run_parallel_failure_writes_failed_line_in_order(monkeypatch) -> None:
    async def work(item: str) -> str:
        if item == "a":
            raise ValueError("bad")
        return item

    stderr, out = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stderr", stderr)
    results = asyncio.run(
        run_parallel(["a", "b"], work, 2, summary=_summarize, out=out)
    )
    assert isinstance(results[0], ValueError)
    assert out.getvalue() == "- 'a': failed a\n- 'b': did b\n"
    assert "== a (failed) ==" in stderr.getvalue()


def test_progress_updates_overwrite_in_place() -> None:
    section = Section("sub")
    section.feed("A:  33%\r")
    section.feed("A:  66%\r")
    assert section.display_lines()[-1] == "A:  66%"
    assert section.display_lines() == ["A:  66%"]
    section.feed("A: 100%, done.\n")
    assert section.lines == ["A: 100%, done."]
    assert section.display_lines() == ["A: 100%, done."]
    assert section.full_log() == "A: 100%, done."


def test_progress_with_crlf_is_recorded_once() -> None:
    section = Section("sub")
    section.feed("text\r\n")
    assert section.lines == ["text"]
    assert section.display_lines() == ["text"]


def test_progress_in_split_chunks() -> None:
    section = Section("sub")
    section.feed("Writing 5")
    section.feed("0%\r")
    assert section.display_lines() == ["Writing 50%"]
    assert section.full_log() == "Writing 50%"


def test_render_keeps_ansi_colors_without_escape_characters() -> None:
    section = Section("sub")
    section.feed("\x1b[31mremote: boom\x1b[m\x1b[K\n")
    assert section.lines == ["\x1b[31mremote: boom\x1b[m"]
    rendered = _render([section]).renderables[1]
    assert isinstance(rendered, Text)
    assert rendered.plain == "  remote: boom"
    assert "\x1b" not in rendered.plain
    styles = [span.style for span in rendered.spans]
    assert all(isinstance(style, Style) for style in styles)
    colors = [
        style.color.number
        for style in styles
        if isinstance(style, Style) and style.color
    ]
    assert colors == [1]
    assert rendered.spans[0].start == 2

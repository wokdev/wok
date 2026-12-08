"""Live per-repo sections and ordered parallel execution."""

from __future__ import annotations

import asyncio
import contextlib
import sys
from collections.abc import Awaitable, Callable, Sequence
from contextvars import ContextVar
from typing import NamedTuple, TextIO, TypeVar

from rich.console import Console, Group
from rich.live import Live
from rich.spinner import Spinner
from rich.text import Text

from wok.runtime import disable_prompt, inherit_tty
from wok.runtime import interactive as runtime_interactive

T = TypeVar("T")
R = TypeVar("R")

section_var: ContextVar[Section | None] = ContextVar("wok_section", default=None)

_VISIBLE_LINES = 8


class Summary(NamedTuple):
    """One-line outcome of a repository's work.

    `ok=False` marks results that are not exceptions but are still bad, such as
    merge conflicts or skipped repositories.
    """

    text: str
    ok: bool = True


class Section:
    """Rolling log for one repository."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.lines: list[str] = []
        self._current = ""
        self._progress = ""
        self.done = False
        self.ok = True
        self.error: BaseException | None = None
        self.summary: Summary | None = None
        self.spinner = Spinner("dots", text=name)

    @property
    def failed(self) -> bool:
        return not self.ok

    def feed(self, text: str) -> None:
        """Treat each carriage return as an update to the current line."""
        self._current += text.replace("\x1b[K", "")
        while "\n" in self._current or "\r" in self._current:
            newline = self._current.find("\n")
            carriage = self._current.find("\r")
            if carriage != -1 and (newline == -1 or carriage < newline):
                if carriage:
                    self._progress = self._current[:carriage]
                self._current = self._current[carriage + 1 :]
                continue
            line, self._current = self._current.split("\n", 1)
            line = line.split("\r")[-1] or self._progress
            if line:
                self.lines.append(line)
            self._progress = ""

    def _live_line(self) -> str:
        """Unfinished line: pending text, else the last progress update."""
        return self._current.split("\r")[-1] or self._progress

    def display_lines(self, limit: int = _VISIBLE_LINES) -> list[str]:
        visible = list(self.lines)
        if live := self._live_line():
            visible.append(live)
        return visible[-limit:]

    def full_log(self) -> str:
        visible = list(self.lines)
        if live := self._live_line():
            visible.append(live)
        return "\n".join(visible)


def _log_line(line: str) -> Text:
    """Indent a log line and keep the colors the tool emitted."""
    return Text("  ") + Text.from_ansi(line)


def _render(sections: Sequence[Section]) -> Group:
    renderables: list[Spinner | Text] = []
    for section in sections:
        if not section.done:
            renderables.append(section.spinner)
            renderables.extend(_log_line(line) for line in section.display_lines())
            continue
        text = section.summary.text if section.summary is not None else None
        if section.ok:
            if text is not None:
                renderables.append(Text(f"✓ {section.name}: {text}"))
            continue
        title = f"✗ {section.name}" if text is None else f"✗ {section.name}: {text}"
        renderables.append(Text(title, style="red"))
        renderables.extend(_log_line(line) for line in section.display_lines())
    return Group(*renderables)


def _print_block(section: Section) -> None:
    status = "failed" if section.failed else "ok"
    print(f"== {section.name} ({status}) ==", file=sys.stderr)
    log = section.full_log()
    if log:
        print(log, file=sys.stderr)


async def run_parallel(
    items: Sequence[T],
    fn: Callable[[T], Awaitable[R]],
    jobs: int,
    *,
    label: Callable[[T], str] = str,
    interactive: bool | None = None,
    summary: Callable[[T, R | BaseException], Summary | None] | None = None,
    out: TextIO | None = None,
) -> list[R | BaseException]:
    """Run `fn` over items with a semaphore.

    Results stay in input order. A terminal shows Rich sections; otherwise each
    repo prints one plain block as it finishes. Explicit `-j1` streams actions
    under a `== repo ==` header instead of using sections.

    `summary` turns each result into a one-line outcome. Live sections collapse
    into it. When `out` is given, every outcome is also written there as
    `- 'name': text` in input order, unless Live is used and `out` is a terminal.
    """
    jobs = max(1, jobs)
    stream = runtime_interactive() if interactive is None else interactive
    semaphore = asyncio.Semaphore(jobs)
    use_live = not stream and sys.stderr.isatty()
    sections = [Section(label(item)) for item in items]

    async def one(item: T, section: Section) -> R:
        async with semaphore:
            if stream:
                print(f"== {section.name} ==", file=sys.stderr, flush=True)
            token_section = section_var.set(None if stream else section)
            token_inherit = inherit_tty.set(stream)
            token_prompt = disable_prompt.set(not stream)
            try:
                result = await fn(item)
            except Exception as exc:
                section.ok = False
                section.error = exc
                section.summary = summary(item, exc) if summary else None
                raise
            else:
                section.summary = summary(item, result) if summary else None
                if section.summary is not None and not section.summary.ok:
                    section.ok = False
                return result
            finally:
                section.done = True
                section_var.reset(token_section)
                inherit_tty.reset(token_inherit)
                disable_prompt.reset(token_prompt)
                if not use_live and not stream:
                    _print_block(section)

    async def gather() -> list[R | BaseException]:
        return await asyncio.gather(
            *(
                one(item, section)
                for item, section in zip(items, sections, strict=True)
            ),
            return_exceptions=True,
        )

    if not use_live:
        results = await gather()
        _write_summaries(sections, out, suppress=False)
        return results

    console = Console(file=sys.stderr, force_terminal=True)
    with Live(_render(sections), console=console, refresh_per_second=8) as live:
        stop = asyncio.Event()

        async def refresher() -> None:
            while not stop.is_set():
                live.update(_render(sections))
                try:
                    await asyncio.wait_for(stop.wait(), timeout=0.1)
                except TimeoutError:
                    continue

        task = asyncio.create_task(refresher())
        results = await gather()
        stop.set()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        live.transient = not any(
            section.summary is not None or not section.ok for section in sections
        )
        live.update(_render(sections))

    _write_summaries(sections, out, suppress=out is not None and out.isatty())
    return results


def _write_summaries(
    sections: Sequence[Section], out: TextIO | None, *, suppress: bool
) -> None:
    if out is None or suppress:
        return
    for section in sections:
        if section.summary is not None:
            out.write(f"- '{section.name}': {section.summary.text}\n")


async def run_section(
    name: str,
    fn: Callable[[], Awaitable[R]],
    *,
    summary: Callable[[R | BaseException], Summary | None] | None = None,
    out: TextIO | None = None,
) -> R:
    """Run one unit of work in its own section and return its result."""

    async def call(_item: str) -> R:
        return await fn()

    def one_summary(_item: str, result: R | BaseException) -> Summary | None:
        return summary(result) if summary else None

    results = await run_parallel(
        [name], call, 1, summary=one_summary if summary else None, out=out
    )
    result = results[0]
    if isinstance(result, BaseException):
        raise result
    return result

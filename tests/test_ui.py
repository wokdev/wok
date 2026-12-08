"""Live section rendering."""

from rich.spinner import Spinner

from wok.ui import Section, _render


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

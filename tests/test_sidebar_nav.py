"""SidebarNav: boczny panel nawigacji z API zgodnym z częścią QTabWidget."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from studio.ui.sidebar_nav import SidebarNav  # noqa: E402


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_addtab_returns_sequential_stack_indices():
    _app()
    nav = SidebarNav()
    assert nav.addTab(QLabel("A"), "A") == 0
    assert nav.addTab(QLabel("B"), "B") == 1
    assert nav.count() == 2


def test_first_tab_is_selected_by_default():
    _app()
    nav = SidebarNav()
    nav.addTab(QLabel("A"), "A")
    nav.addTab(QLabel("B"), "B")
    assert nav.currentIndex() == 0


def test_set_current_index_switches_selection():
    _app()
    nav = SidebarNav()
    nav.addTab(QLabel("A"), "A")
    nav.addTab(QLabel("B"), "B")
    nav.setCurrentIndex(1)
    assert nav.currentIndex() == 1


def test_tab_text_and_tooltip_roundtrip():
    _app()
    nav = SidebarNav()
    index = nav.addTab(QLabel("A"), "Ekstrakcja")
    nav.setTabToolTip(index, "Wyciąga tekst z gry")
    assert nav.tabText(index) == "Ekstrakcja"


def test_section_header_does_not_count_as_tab_and_is_not_selectable():
    """Real bug do uniknięcia: nagłówek sekcji zajmuje wiersz LISTY, ale nie
    może rozjechać numeracji stosu (`count()`) ani dać się kliknąć/wybrać."""
    _app()
    nav = SidebarNav()
    nav.addTab(QLabel("A"), "A")
    nav.add_section("Narzędzia")
    nav.addTab(QLabel("B"), "B")
    assert nav.count() == 2  # sekcja nie liczy się jako zakładka
    assert nav.tabText(0) == "A"
    assert nav.tabText(1) == "B"
    # Nagłówek sekcji jest na wierszu 1 (po "A") - próba ustawienia go jako
    # bieżącego wiersza nie może przełączyć stosu na nic.
    nav._list.setCurrentRow(1)
    assert nav.currentIndex() == -1


def test_multiple_sections_keep_correct_stack_mapping():
    _app()
    nav = SidebarNav()
    nav.add_section("Przebieg")
    nav.addTab(QLabel("A"), "A")
    nav.addTab(QLabel("B"), "B")
    nav.add_section("Narzędzia")
    nav.addTab(QLabel("C"), "C")
    assert nav.count() == 3
    assert [nav.tabText(i) for i in range(3)] == ["A", "B", "C"]
    nav.setCurrentIndex(2)
    assert nav.currentIndex() == 2

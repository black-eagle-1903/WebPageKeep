from __future__ import annotations

import pytest

from webpagekeep.domain.models import ContentSelection, SelectionItem
from webpagekeep.services.content_selection import (
    ContentSelectionError,
    apply_content_selection,
)


def item(selector: str, tag: str = "div", label: str = "") -> SelectionItem:
    return SelectionItem(selector=selector, tag_name=tag, label=label)


def test_include_keeps_selected_node_and_required_ancestor_structure() -> None:
    html = """<!doctype html><html><head><title>Example</title></head><body>
      <header><h1>Site navigation</h1></header>
      <main><article id="article"><h2>Keep this title</h2><p>Keep this paragraph</p></article>
      <aside>Remove this sidebar</aside></main><footer>Remove footer</footer>
    </body></html>"""

    result, warnings = apply_content_selection(
        html,
        ContentSelection(mode="include", items=(item("#article", "article"),)),
    )

    assert "Keep this title" in result
    assert "Keep this paragraph" in result
    assert "Site navigation" not in result
    assert "Remove this sidebar" not in result
    assert "Remove footer" not in result
    assert "<main" in result
    assert warnings == ()


def test_include_keeps_multiple_selected_sections() -> None:
    html = """<html><body><main><section id="one">First</section>
      <section id="two">Second</section><section id="three">Third</section></main></body></html>"""

    result, _warnings = apply_content_selection(
        html,
        ContentSelection(
            mode="include",
            items=(item("#one", "section"), item("#three", "section")),
        ),
    )

    assert "First" in result
    assert "Third" in result
    assert "Second" not in result


def test_include_parent_selection_makes_nested_selection_redundant() -> None:
    html = '<html><body><article id="article"><p id="paragraph">Text</p><p>More</p></article><aside>Other</aside></body></html>'

    result, _warnings = apply_content_selection(
        html,
        ContentSelection(
            mode="include",
            items=(item("#paragraph", "p"), item("#article", "article")),
        ),
    )

    assert "Text" in result
    assert "More" in result
    assert "Other" not in result


def test_exclude_removes_selected_sections_and_preserves_other_content() -> None:
    html = '<html><body><main><article>Keep</article><aside id="ad">Advertisement</aside></main><footer>Footer</footer></body></html>'

    result, warnings = apply_content_selection(
        html,
        ContentSelection(mode="exclude", items=(item("#ad", "aside"),)),
    )

    assert "Keep" in result
    assert "Footer" in result
    assert "Advertisement" not in result
    assert warnings == ()


def test_exclude_can_remove_an_iframe_and_warn_when_one_remains() -> None:
    html = '<html><body><main>Text<iframe id="ad-frame" src="https://ads.example"></iframe><iframe id="video" src="https://video.example"></iframe></main></body></html>'

    result, warnings = apply_content_selection(
        html,
        ContentSelection(mode="exclude", items=(item("#ad-frame", "iframe"),)),
    )

    assert "ad-frame" not in result
    assert "video" in result
    assert any("iframe/frame" in warning for warning in warnings)


def test_invalid_selector_is_reported_but_valid_selector_is_applied() -> None:
    html = '<html><body><main><p id="keep">Keep</p><p id="remove">Remove</p></main></body></html>'

    result, warnings = apply_content_selection(
        html,
        ContentSelection(
            mode="exclude",
            items=(item("#remove", "p"), item("[invalid", "p")),
        ),
    )

    assert "Keep" in result
    assert "Remove" not in result
    assert any("Seçici uygulanamadı" in warning for warning in warnings)


def test_include_requires_at_least_one_selection() -> None:
    with pytest.raises(ContentSelectionError, match="en az bir bölüm"):
        apply_content_selection("<html><body><p>Text</p></body></html>", ContentSelection(mode="include"))


def test_selection_that_no_longer_matches_stops_instead_of_saving_full_page() -> None:
    html = "<html><body><p>Do not silently save the full page</p></body></html>"
    with pytest.raises(ContentSelectionError, match="bulunamadı"):
        apply_content_selection(
            html,
            ContentSelection(mode="include", items=(item("#stale", "div"),)),
        )


def test_include_selected_iframe_keeps_element_and_reports_unarchived_document() -> None:
    html = '<html><body><main><iframe id="video-frame" src="https://video.example"></iframe><aside>Sidebar</aside></main></body></html>'

    result, warnings = apply_content_selection(
        html,
        ContentSelection(mode="include", items=(item("body > main > iframe#video-frame", "iframe"),)),
    )

    assert 'id="video-frame"' in result
    assert "Sidebar" not in result
    assert any("iframe/frame" in warning for warning in warnings)

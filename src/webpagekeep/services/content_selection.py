from __future__ import annotations

from collections.abc import Iterable

from bs4 import BeautifulSoup, Tag

from webpagekeep.domain.models import ContentSelection


class ContentSelectionError(ValueError):
    """Raised when a requested content selection cannot be applied safely."""


def apply_content_selection(
    html: str,
    selection: ContentSelection,
) -> tuple[str, tuple[str, ...]]:
    """Apply the preview selection to serialized HTML.

    Include mode keeps selected elements and the ancestor containers required to
    preserve their layout. Unselected sibling branches are removed. Exclude mode
    removes the selected elements from the document.
    """

    if not selection.items:
        if selection.mode == "include":
            raise ContentSelectionError(
                "Yalnızca seçilen içerik kaydedilecek modunda en az bir bölüm seçilmelidir."
            )
        return html, ()

    soup = BeautifulSoup(html, "html.parser")
    body = soup.body
    if body is None:
        raise ContentSelectionError("HTML belgesinde seçimin uygulanabileceği bir body bölümü bulunamadı.")

    warnings: list[str] = []
    matched = _resolve_selectors(soup, selection.selectors, warnings)
    if not matched:
        raise ContentSelectionError(
            "Önizlemede seçilen bölümler son HTML belgesinde bulunamadı; özgün içerik korunması için kayıt durduruldu."
        )

    if selection.mode == "exclude":
        matched = _remove_redundant_descendants(matched)
        protected_ids = {id(body)}
        if soup.html is not None:
            protected_ids.add(id(soup.html))
        if soup.head is not None:
            protected_ids.add(id(soup.head))

        removed = 0
        for element in matched:
            if id(element) in protected_ids or element.parent is None:
                warnings.append(
                    f"Güvenlik nedeniyle kök HTML öğesi kaldırılamadı: <{element.name}>."
                )
                continue
            element.decompose()
            removed += 1
        if removed == 0:
            raise ContentSelectionError("Seçilen öğelerin hiçbiri güvenli biçimde kaldırılamadı.")
    elif selection.mode == "include":
        selected = _remove_redundant_descendants(matched)
        selected_ids = {id(element) for element in selected}
        keep_path_ids: set[int] = set()
        for element in selected:
            current: Tag | None = element
            while isinstance(current, Tag) and current is not body:
                keep_path_ids.add(id(current))
                parent = current.parent
                current = parent if isinstance(parent, Tag) else None

        _prune_to_selected_paths(body, selected_ids, keep_path_ids)
    else:
        raise ContentSelectionError(f"Bilinmeyen seçim modu: {selection.mode!r}")

    if soup.select_one("iframe, frame") is not None:
        warnings.append(
            "Seçimde kalan iframe/frame öğeleri korundu; alt belgelerin tek HTML dosyasına arşivlenmesi henüz desteklenmiyor."
        )

    return str(soup), tuple(dict.fromkeys(warnings))


def _resolve_selectors(
    soup: BeautifulSoup,
    selectors: Iterable[str],
    warnings: list[str],
) -> list[Tag]:
    matched: list[Tag] = []
    seen: set[int] = set()
    for selector in selectors:
        try:
            elements = soup.select(selector)
        except Exception as exc:  # soupsieve raises its own selector syntax exception
            warnings.append(f"Seçici uygulanamadı ({selector!r}): {exc}")
            continue
        if not elements:
            warnings.append(f"Seçilen öğe HTML içinde bulunamadı: {selector}")
        for element in elements:
            if id(element) not in seen:
                seen.add(id(element))
                matched.append(element)
    return matched


def _remove_redundant_descendants(elements: list[Tag]) -> list[Tag]:
    selected_ids = {id(element) for element in elements}
    result: list[Tag] = []
    for element in elements:
        parent = element.parent
        redundant = False
        while isinstance(parent, Tag):
            if id(parent) in selected_ids:
                redundant = True
                break
            parent = parent.parent
        if not redundant:
            result.append(element)
    return result


def _prune_to_selected_paths(
    parent: Tag,
    selected_ids: set[int],
    keep_path_ids: set[int],
) -> None:
    for child in list(parent.contents):
        if not isinstance(child, Tag):
            child.extract()
            continue
        child_id = id(child)
        if child_id not in keep_path_ids:
            child.decompose()
        elif child_id not in selected_ids:
            _prune_to_selected_paths(child, selected_ids, keep_path_ids)

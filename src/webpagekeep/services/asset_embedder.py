from __future__ import annotations

import base64
import mimetypes
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Tag
from playwright.async_api import APIRequestContext


_CSS_IMPORT_RE = re.compile(
    r"@import\s+(?:url\(\s*)?(?P<quote>[\"']?)(?P<url>[^\"')\s;]+)"
    r"(?P=quote)\s*\)?(?P<media>[^;]*);",
    re.IGNORECASE,
)
_CSS_URL_RE = re.compile(
    r"url\(\s*(?P<quote>[\"']?)(?P<url>[^\"')]+)(?P=quote)\s*\)",
    re.IGNORECASE,
)

_RESOURCE_ATTRIBUTES: dict[str, tuple[str, ...]] = {
    "img": ("src",),
    "source": ("src",),
    "audio": ("src",),
    "video": ("src", "poster"),
    "track": ("src",),
    "embed": ("src",),
    "input": ("src",),
    "object": ("data",),
}
_LINK_ASSET_RELATIONS = {
    "icon",
    "shortcut",
    "apple-touch-icon",
    "apple-touch-icon-precomposed",
    "mask-icon",
    "preload",
    "modulepreload",
}


class AssetEmbedder:
    """Rewrite a captured HTML document so fetched resources are data URIs.

    The browser context's API request client is used so cookies established during
    navigation are available when the page's assets are fetched.
    """

    def __init__(
        self,
        request: APIRequestContext,
        *,
        max_asset_bytes: int = 50 * 1024 * 1024,
        max_css_import_depth: int = 5,
    ) -> None:
        self._request = request
        self._max_asset_bytes = max_asset_bytes
        self._max_css_import_depth = max_css_import_depth
        self._cache: dict[str, tuple[bytes, str] | None] = {}
        self.embedded_count = 0
        self.warnings: list[str] = []

    async def embed_document(
        self,
        html: str,
        base_url: str,
        *,
        keep_scripts: bool,
    ) -> str:
        soup = BeautifulSoup(html, "html.parser")

        # A remote <base> would make relative references resolve against the live
        # site when this file is opened. Asset URLs are made absolute or embedded.
        for base in soup.find_all("base"):
            base.decompose()

        # A copied CSP can prohibit data: resources and make an otherwise
        # self-contained document appear unstyled or blank.
        for meta in soup.find_all("meta"):
            http_equiv = str(meta.get("http-equiv", "")).lower()
            if http_equiv == "content-security-policy" or http_equiv == "refresh":
                meta.decompose()

        if not keep_scripts:
            for script in soup.find_all("script"):
                script.decompose()
            for noscript in soup.find_all("noscript"):
                noscript.decompose()
            self._remove_script_capabilities(soup)
        else:
            await self._embed_external_scripts(soup, base_url)

        await self._embed_stylesheets(soup, base_url, keep_scripts=keep_scripts)
        await self._embed_inline_styles(soup, base_url)
        await self._embed_html_resources(soup, base_url)
        self._absolutize_navigation_links(soup, base_url)

        iframe_count = len(soup.find_all("iframe"))
        if iframe_count:
            self.warnings.append(
                f"{iframe_count} iframe bulundu; iframe içeriği ayrı bir belge olduğu için "
                "bu ilk sürümde tam olarak arşivlenmiyor."
            )
        canvas_count = len(soup.find_all("canvas"))
        if canvas_count:
            self.warnings.append(
                f"{canvas_count} canvas öğesi bulundu; canvas/WebGL piksel içeriği bu sürümde arşivlenmiyor."
            )

        serialized = str(soup)
        if serialized.lstrip().lower().startswith("<!doctype"):
            return serialized
        return "<!DOCTYPE html>\n" + serialized

    @staticmethod
    def _remove_script_capabilities(soup: BeautifulSoup) -> None:
        for tag in soup.find_all(True):
            for attribute in list(tag.attrs):
                if attribute.lower().startswith("on"):
                    del tag.attrs[attribute]

            for attribute in ("href", "src", "action", "formaction", "xlink:href"):
                value = tag.get(attribute)
                if isinstance(value, str) and value.strip().lower().startswith("javascript:"):
                    del tag.attrs[attribute]

    async def _embed_external_scripts(self, soup: BeautifulSoup, base_url: str) -> None:
        for script in soup.find_all("script", src=True):
            source = str(script.get("src", "")).strip()
            if not source or source.startswith("data:"):
                continue
            absolute_url = urljoin(base_url, source)
            fetched = await self._fetch_resource(absolute_url)
            if fetched is None:
                # Keep an absolute URL as a best-effort fallback, and report that
                # this particular script is not available offline.
                script["src"] = absolute_url
                continue

            body, _mime = fetched
            encoding = self._charset_from_script(script) or "utf-8"
            script.clear()
            script.string = body.decode(encoding, errors="replace")
            for attribute in ("src", "integrity", "crossorigin", "referrerpolicy"):
                script.attrs.pop(attribute, None)

    @staticmethod
    def _charset_from_script(script: Tag) -> str | None:
        charset = script.get("charset")
        return str(charset) if charset else None

    async def _embed_stylesheets(
        self,
        soup: BeautifulSoup,
        base_url: str,
        *,
        keep_scripts: bool,
    ) -> None:
        for link in list(soup.find_all("link", href=True)):
            relations = {str(item).lower() for item in (link.get("rel") or [])}
            href = str(link.get("href", "")).strip()
            if not href or href.startswith("data:"):
                continue

            absolute_url = urljoin(base_url, href)
            if "stylesheet" in relations:
                fetched = await self._fetch_resource(absolute_url)
                if fetched is None:
                    link["href"] = absolute_url
                    continue

                body, _mime = fetched
                css_text = body.decode("utf-8", errors="replace")
                rewritten_css = await self._rewrite_css(css_text, absolute_url)
                style_tag = soup.new_tag("style")
                for attribute in ("media", "title", "type", "disabled"):
                    if attribute in link.attrs:
                        style_tag.attrs[attribute] = link.attrs[attribute]
                style_tag.string = rewritten_css
                link.replace_with(style_tag)
                continue

            if relations.intersection(_LINK_ASSET_RELATIONS):
                # Preload links are only useful for known resource types. Other
                # link relationships are navigation/document metadata, not assets.
                as_type = str(link.get("as", "")).lower()
                if "preload" in relations or "modulepreload" in relations:
                    if not keep_scripts and (as_type == "script" or "modulepreload" in relations):
                        continue
                    if as_type not in {"font", "image", "style", "script", "fetch"} and "modulepreload" not in relations:
                        continue
                data_uri = await self._resource_as_data_uri(absolute_url)
                if data_uri:
                    link["href"] = data_uri
                    for attribute in ("integrity", "crossorigin", "referrerpolicy"):
                        link.attrs.pop(attribute, None)
                else:
                    link["href"] = absolute_url

    async def _embed_inline_styles(self, soup: BeautifulSoup, base_url: str) -> None:
        for style in soup.find_all("style"):
            css_text = style.string if style.string is not None else style.get_text()
            style.clear()
            style.string = await self._rewrite_css(css_text, base_url)

        for tag in soup.find_all(style=True):
            original_style = str(tag.get("style", ""))
            tag["style"] = await self._rewrite_css(original_style, base_url)

    async def _embed_html_resources(self, soup: BeautifulSoup, base_url: str) -> None:
        for tag_name, attributes in _RESOURCE_ATTRIBUTES.items():
            for tag in soup.find_all(tag_name):
                for attribute in attributes:
                    raw_value = tag.get(attribute)
                    if not isinstance(raw_value, str) or not raw_value.strip():
                        continue
                    data_uri = await self._resource_as_data_uri(urljoin(base_url, raw_value.strip()))
                    if data_uri:
                        tag[attribute] = data_uri
                    elif not raw_value.strip().startswith(("data:", "blob:", "#")):
                        tag[attribute] = urljoin(base_url, raw_value.strip())

        # SVG uses href (and, in older documents, xlink:href) for image assets.
        for image_tag in soup.find_all("image"):
            for attribute in ("href", "xlink:href"):
                raw_value = image_tag.get(attribute)
                if isinstance(raw_value, str) and raw_value.strip():
                    data_uri = await self._resource_as_data_uri(urljoin(base_url, raw_value.strip()))
                    if data_uri:
                        image_tag[attribute] = data_uri
                    elif not raw_value.strip().startswith(("data:", "blob:", "#")):
                        image_tag[attribute] = urljoin(base_url, raw_value.strip())

        for tag in soup.find_all(srcset=True):
            tag["srcset"] = await self._rewrite_srcset(str(tag.get("srcset", "")), base_url)

    async def _rewrite_srcset(self, srcset: str, base_url: str) -> str:
        # A data URL contains one comma of its own. Join that comma to the
        # preceding token before splitting ordinary srcset candidates.
        raw_parts = srcset.split(",")
        candidates: list[str] = []
        index = 0
        while index < len(raw_parts):
            part = raw_parts[index].strip()
            if not part:
                index += 1
                continue
            if part.lower().startswith("data:") and index + 1 < len(raw_parts):
                part = part + "," + raw_parts[index + 1].strip()
                index += 2
            else:
                index += 1

            pieces = part.split()
            if not pieces:
                continue
            raw_url = pieces[0]
            descriptor = " ".join(pieces[1:])
            if raw_url.startswith(("data:", "blob:", "#")):
                new_url = raw_url
                if raw_url.startswith("blob:"):
                    self.warnings.append(f"Geçici blob: srcset kaynağı gömülemedi: {raw_url}")
            else:
                embedded = await self._resource_as_data_uri(urljoin(base_url, raw_url))
                new_url = embedded or urljoin(base_url, raw_url)
            candidates.append(f"{new_url} {descriptor}".strip())

        return ", ".join(candidates)

    def _absolutize_navigation_links(self, soup: BeautifulSoup, base_url: str) -> None:
        for tag in soup.find_all(["a", "area"]):
            href = tag.get("href")
            if not isinstance(href, str) or not href.strip():
                continue
            if href.startswith("#") or href.lower().startswith(("mailto:", "tel:", "data:", "javascript:")):
                continue
            tag["href"] = urljoin(base_url, href)

        for frame in soup.find_all("iframe", src=True):
            source = frame.get("src")
            if isinstance(source, str) and source.strip() and not source.startswith(("data:", "about:")):
                frame["src"] = urljoin(base_url, source)

        for form in soup.find_all("form"):
            action = form.get("action")
            if isinstance(action, str) and action.strip() and not action.startswith("#"):
                form["action"] = urljoin(base_url, action)

    async def _rewrite_css(self, css_text: str, base_url: str, depth: int = 0) -> str:
        if depth > self._max_css_import_depth:
            self.warnings.append("CSS @import iç içe geçme sınırı aşıldı; bazı kaynaklar dışarıda kalabilir.")
            return css_text

        # Resolve @import first. Its fetched stylesheet is rewritten against its
        # own URL before it is represented as a data: stylesheet.
        import_matches = list(_CSS_IMPORT_RE.finditer(css_text))
        for match in reversed(import_matches):
            raw_url = match.group("url").strip()
            if raw_url.startswith(("data:", "blob:", "#")):
                if raw_url.startswith("blob:"):
                    self.warnings.append(f"Geçici blob: CSS kaynağı gömülemedi: {raw_url}")
                continue
            absolute_url = urljoin(base_url, raw_url)
            fetched = await self._fetch_resource(absolute_url)
            if fetched is None:
                continue
            body, _mime = fetched
            imported_css = body.decode("utf-8", errors="replace")
            imported_css = await self._rewrite_css(imported_css, absolute_url, depth + 1)
            data_uri = self._to_data_uri(imported_css.encode("utf-8"), "text/css")
            media = match.group("media").strip()
            replacement = f'@import url("{data_uri}")'
            if media:
                replacement += f" {media}"
            replacement += ";"
            css_text = css_text[: match.start()] + replacement + css_text[match.end() :]

        # Rewrite url(...) references in rules, including fonts and background images.
        matches = list(_CSS_URL_RE.finditer(css_text))
        for match in reversed(matches):
            raw_url = match.group("url").strip()
            if not raw_url or raw_url.startswith(("data:", "blob:", "#")):
                continue
            absolute_url = urljoin(base_url, raw_url)
            data_uri = await self._resource_as_data_uri(absolute_url)
            if not data_uri:
                replacement_value = absolute_url
            else:
                replacement_value = data_uri
            replacement = f'url("{replacement_value}")'
            css_text = css_text[: match.start()] + replacement + css_text[match.end() :]

        return css_text

    async def _resource_as_data_uri(self, url: str) -> str | None:
        if url.startswith("data:"):
            return url
        if url.startswith("blob:"):
            self.warnings.append(f"Geçici blob: kaynağı gömülemedi: {url}")
            return None
        if url.startswith("#"):
            return None
        parts = urlsplit(url)
        if parts.scheme.lower() not in {"http", "https"}:
            return None

        fetched = await self._fetch_resource(url)
        if fetched is None:
            return None
        body, mime_type = fetched
        return self._to_data_uri(body, mime_type)

    async def _fetch_resource(self, url: str) -> tuple[bytes, str] | None:
        if url in self._cache:
            return self._cache[url]

        try:
            response = await self._request.get(url, timeout=25_000, fail_on_status_code=False)
            if not response.ok:
                self.warnings.append(f"Kaynak alınamadı ({response.status}): {url}")
                self._cache[url] = None
                return None

            body = await response.body()
            if len(body) > self._max_asset_bytes:
                self.warnings.append(f"Kaynak boyut sınırını aştığı için gömülmedi: {url}")
                self._cache[url] = None
                return None

            content_type = response.headers.get("content-type", "").split(";", 1)[0].strip()
            if not content_type or content_type == "application/octet-stream":
                guessed, _encoding = mimetypes.guess_type(urlsplit(url).path)
                content_type = guessed or content_type or "application/octet-stream"

            result = (body, content_type)
            self._cache[url] = result
            self.embedded_count += 1
            return result
        except Exception as exc:  # Network failures should not abort the whole capture.
            self.warnings.append(f"Kaynak alınırken hata oluştu ({url}): {exc}")
            self._cache[url] = None
            return None

    @staticmethod
    def _to_data_uri(body: bytes, mime_type: str) -> str:
        encoded = base64.b64encode(body).decode("ascii")
        return f"data:{mime_type};base64,{encoded}"

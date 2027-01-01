from __future__ import annotations

import base64
import mimetypes
from urllib.parse import urldefrag, urljoin, urlsplit

from bs4 import BeautifulSoup, Tag
from tinycss2 import ast as css_ast
import tinycss2
from playwright.async_api import APIRequestContext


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
        max_total_fetch_bytes: int = 100 * 1024 * 1024,
        max_fetches: int = 600,
        max_css_import_depth: int = 5,
        preloaded_resources: dict[str, tuple[bytes, str]] | None = None,
    ) -> None:
        self._request = request
        self._max_asset_bytes = max_asset_bytes
        self._max_total_fetch_bytes = max_total_fetch_bytes
        self._max_fetches = max_fetches
        self._max_css_import_depth = max_css_import_depth
        self._fetched_bytes = 0
        self._fetch_count = 0
        self._fetch_limit_warning_added = False
        self._cache: dict[str, tuple[bytes, str] | None] = {
            self._cache_key(url): resource
            for url, resource in (preloaded_resources or {}).items()
        }
        self._embedded_urls: set[str] = set()
        self._css_fallback_urls: set[str] = set()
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
        self._promote_lazy_resource_attributes(soup)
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
        for script in soup.find_all("script"):
            source_value = script.get("src") or script.get("data-rocket-src")
            if not isinstance(source_value, str) or not source_value.strip():
                continue

            source = source_value.strip()
            if source.startswith("data:"):
                continue
            absolute_url = urljoin(base_url, source)
            self._restore_lazy_script_type(script)
            script_type = str(script.get("type", "")).strip().lower()

            # Inlining a module changes the base URL used by its relative import
            # specifiers. Keep module/import-map scripts as absolute external refs
            # rather than silently breaking their dependency graph.
            if script_type in {"module", "importmap", "speculationrules"}:
                script["src"] = absolute_url
                self._remove_rocket_attributes(script)
                self.warnings.append(
                    f"Modül/import-map betiği tek dosyaya güvenle alınamadı: {absolute_url}"
                )
                continue

            fetched = await self._fetch_resource(absolute_url)
            if fetched is None:
                # Keep an absolute URL as a best-effort fallback, and report that
                # this particular script is not available offline.
                script["src"] = absolute_url
                self._remove_rocket_attributes(script)
                self.warnings.append(f"Betik çevrimdışı kullanım için gömülemedi: {absolute_url}")
                continue

            body, _mime = fetched
            encoding = self._charset_from_script(script) or "utf-8"
            script.clear()
            script.string = body.decode(encoding, errors="replace")
            for attribute in ("src", "integrity", "crossorigin", "referrerpolicy"):
                script.attrs.pop(attribute, None)
            self._remove_rocket_attributes(script)
            self._note_embedded(absolute_url)

    @staticmethod
    def _remove_rocket_attributes(script: Tag) -> None:
        for attribute in list(script.attrs):
            if attribute.lower().startswith("data-rocket-"):
                script.attrs.pop(attribute, None)

    @staticmethod
    def _restore_lazy_script_type(script: Tag) -> None:
        """Restore WP Rocket's deferred script type before archiving it."""
        original_type = script.get("data-rocket-type")
        current_type = str(script.get("type", "")).strip().lower()
        if original_type is not None:
            restored = str(original_type).strip()
            if restored:
                script["type"] = restored
            else:
                script.attrs.pop("type", None)
        elif current_type == "text/rocketlazyloadscript":
            script.attrs.pop("type", None)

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
                self._note_embedded(absolute_url)
                continue

            if relations.intersection(_LINK_ASSET_RELATIONS):
                # Preload links are only useful for known resource types. Other
                # link relationships are navigation/document metadata, not assets.
                as_type = str(link.get("as", "")).lower()
                if "modulepreload" in relations:
                    if keep_scripts:
                        # Module scripts remain external for now so relative imports
                        # keep their original base URL. Their preload must do the same.
                        link["href"] = absolute_url
                    else:
                        link.decompose()
                    continue
                if "preload" in relations and as_type == "script":
                    # External classic scripts are inlined above; if scripts are
                    # disabled, their preload is unnecessary as well.
                    link.decompose()
                    continue
                if "preload" in relations and as_type == "fetch" and not keep_scripts:
                    link.decompose()
                    continue
                if "preload" in relations and as_type not in {"font", "image", "style", "fetch"}:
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
            tag["style"] = await self._rewrite_css(original_style, base_url, declaration=True)

    @staticmethod
    def _promote_lazy_resource_attributes(soup: BeautifulSoup) -> None:
        """Promote common lazy-load data attributes to ordinary resource attrs."""
        source_attributes = (
            "data-rocket-lazy-src",
            "data-lazy-src",
            "data-src",
            "data-original-src",
            "data-original",
            "data-lazyload-src",
        )
        srcset_attributes = (
            "data-rocket-lazy-srcset",
            "data-lazy-srcset",
            "data-srcset",
        )
        lazy_attributes = set(source_attributes + srcset_attributes)

        for tag in soup.find_all(["img", "source"]):
            lazy_src = next(
                (
                    str(tag.get(attribute)).strip()
                    for attribute in source_attributes
                    if isinstance(tag.get(attribute), str) and str(tag.get(attribute)).strip()
                ),
                None,
            )
            current_src = str(tag.get("src", "")).strip()
            if lazy_src and (
                not current_src
                or current_src.startswith(("data:", "about:blank"))
                or current_src == "#"
            ):
                tag["src"] = lazy_src

            lazy_srcset = next(
                (
                    str(tag.get(attribute)).strip()
                    for attribute in srcset_attributes
                    if isinstance(tag.get(attribute), str) and str(tag.get(attribute)).strip()
                ),
                None,
            )
            if lazy_srcset:
                tag["srcset"] = lazy_srcset

            for attribute in lazy_attributes:
                tag.attrs.pop(attribute, None)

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

    async def _rewrite_css(
        self,
        css_text: str,
        base_url: str,
        depth: int = 0,
        *,
        declaration: bool = False,
    ) -> str:
        if depth > self._max_css_import_depth:
            self.warnings.append("CSS @import iç içe geçme sınırı aşıldı; bazı kaynaklar dışarıda kalabilir.")
            return css_text

        if declaration:
            tokens = tinycss2.parse_component_value_list(css_text, skip_comments=False)
            await self._rewrite_css_components(tokens, base_url, depth)
            return tinycss2.serialize(tokens)

        rules = tinycss2.parse_stylesheet(css_text, skip_whitespace=False, skip_comments=False)
        for rule in rules:
            if getattr(rule, "type", None) == "at-rule" and getattr(rule, "lower_at_keyword", "") == "import":
                await self._rewrite_css_import(rule, base_url, depth)
                continue
            await self._rewrite_css_components(getattr(rule, "prelude", None), base_url, depth)
            await self._rewrite_css_components(getattr(rule, "content", None), base_url, depth)
        return tinycss2.serialize(rules)

    async def _rewrite_css_import(self, rule: object, base_url: str, depth: int) -> None:
        prelude = getattr(rule, "prelude", None)
        if not isinstance(prelude, list):
            return
        target = self._find_import_target(prelude)
        if target is None:
            return
        token, raw_url = target
        raw_url = raw_url.strip()
        if not raw_url or raw_url.startswith(("data:", "blob:", "#")):
            return

        absolute_url = urljoin(base_url, raw_url)
        if urlsplit(absolute_url).scheme.lower() not in {"http", "https"}:
            return
        fetched = await self._fetch_resource(absolute_url)
        if fetched is None:
            return
        body, mime_type = fetched
        if "css" not in mime_type.lower() and not absolute_url.lower().split("?", 1)[0].endswith(".css"):
            return

        imported_css = await self._rewrite_css(
            body.decode("utf-8", errors="replace"),
            absolute_url,
            depth + 1,
        )
        data_uri = self._to_data_uri(imported_css.encode("utf-8"), "text/css")
        self._set_css_url(token, data_uri)
        self._note_embedded(absolute_url)

    @staticmethod
    def _find_import_target(prelude: list[object]) -> tuple[object, str] | None:
        for token in prelude:
            token_type = getattr(token, "type", "")
            if token_type in {"whitespace", "comment"}:
                continue
            if token_type == "string":
                return token, str(getattr(token, "value", ""))
            if token_type == "url":
                return token, str(getattr(token, "value", ""))
            if token_type == "function" and str(getattr(token, "lower_name", "")) == "url":
                value = AssetEmbedder._url_function_value(token)
                if value is not None:
                    return token, value
            return None
        return None

    @staticmethod
    def _url_function_value(token: object) -> str | None:
        arguments = getattr(token, "arguments", None)
        if not isinstance(arguments, list):
            return None
        meaningful = [item for item in arguments if getattr(item, "type", "") not in {"whitespace", "comment"}]
        if len(meaningful) == 1 and getattr(meaningful[0], "type", "") == "string":
            return str(getattr(meaningful[0], "value", ""))
        value = tinycss2.serialize(arguments).strip()
        return value or None

    @staticmethod
    def _set_css_url(token: object, value: str) -> None:
        token_type = getattr(token, "type", "")
        escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\a ")
        if token_type == "url":
            token.value = value
            token.representation = f'url("{escaped}")'
        elif token_type == "string":
            token.value = value
            token.representation = f'"{escaped}"'
        elif token_type == "function" and str(getattr(token, "lower_name", "")) == "url":
            token.arguments = [
                css_ast.StringToken(
                    token.source_line,
                    token.source_column,
                    value,
                    f'"{escaped}"',
                )
            ]

    async def _rewrite_css_components(
        self,
        tokens: object,
        base_url: str,
        depth: int,
    ) -> None:
        if not isinstance(tokens, list):
            return
        for token in tokens:
            token_type = getattr(token, "type", "")
            if token_type == "url" or (
                token_type == "function" and str(getattr(token, "lower_name", "")) == "url"
            ):
                raw_url = (
                    str(getattr(token, "value", ""))
                    if token_type == "url"
                    else self._url_function_value(token)
                )
                if not raw_url:
                    continue
                raw_url = raw_url.strip()
                if raw_url.startswith(("data:", "blob:", "#")):
                    if raw_url.startswith("blob:"):
                        self.warnings.append(f"Geçici blob: CSS kaynağı gömülemedi: {raw_url}")
                    continue
                absolute_url = urljoin(base_url, raw_url)
                if urlsplit(absolute_url).scheme.lower() not in {"http", "https"}:
                    continue
                fetched = await self._fetch_resource(absolute_url)
                if fetched is None:
                    # A relative URL must not be left relative in a saved file:
                    # its base would become the file:// location instead of the
                    # original document URL. Keep an absolute best-effort link and
                    # tell the user that this asset is not available offline.
                    self._set_css_url(token, absolute_url)
                    self._warn_css_fallback(absolute_url)
                    continue

                body, response_mime = fetched
                mime_type = self._css_resource_mime_type(absolute_url, response_mime)
                if not (mime_type.lower().startswith("image/") or "font" in mime_type.lower()):
                    self._set_css_url(token, absolute_url)
                    self._warn_css_fallback(absolute_url)
                    continue

                data_uri = self._to_data_uri(body, mime_type)
                self._set_css_url(token, data_uri)
                self._note_embedded(absolute_url)
                continue

            nested = getattr(token, "arguments", None)
            if not isinstance(nested, list):
                nested = getattr(token, "content", None)
            if isinstance(nested, list):
                await self._rewrite_css_components(nested, base_url, depth)

    @staticmethod
    def _css_resource_mime_type(url: str, response_mime: str) -> str:
        """Prefer a recognized image/font extension over a generic server MIME."""
        declared = response_mime.strip().lower()
        if declared not in {"", "application/octet-stream", "binary/octet-stream", "text/plain"}:
            return declared

        guessed, _encoding = mimetypes.guess_type(urlsplit(url).path)
        if guessed and (guessed.startswith("image/") or "font" in guessed.lower()):
            return guessed
        return declared or guessed or "application/octet-stream"

    def _warn_css_fallback(self, url: str) -> None:
        """Report a CSS asset that remains external, once per absolute URL."""
        key = self._cache_key(url)
        if key in self._css_fallback_urls:
            return
        self._css_fallback_urls.add(key)
        self.warnings.append(
            f"CSS kaynağı çevrimdışı HTML içine gömülemedi; mutlak URL olarak bırakıldı: {url}"
        )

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
        self._note_embedded(url)
        return self._to_data_uri(body, mime_type)

    async def _fetch_resource(self, url: str) -> tuple[bytes, str] | None:
        cache_key = self._cache_key(url)
        if cache_key in self._cache:
            return self._cache[cache_key]
        if self._fetch_count >= self._max_fetches:
            self._warn_fetch_limit("Ek kaynak isteği sınırına ulaşıldı; bazı kaynaklar gömülmedi.")
            self._cache[cache_key] = None
            return None
        self._fetch_count += 1

        try:
            response = await self._request.get(url, timeout=25_000, fail_on_status_code=False)
            if not response.ok:
                self.warnings.append(f"Kaynak alınamadı ({response.status}): {url}")
                self._cache[cache_key] = None
                return None

            body = await response.body()
            if len(body) > self._max_asset_bytes:
                self.warnings.append(f"Kaynak boyut sınırını aştığı için gömülmedi: {url}")
                self._cache[cache_key] = None
                return None
            if self._fetched_bytes + len(body) > self._max_total_fetch_bytes:
                self._warn_fetch_limit("Ek kaynaklar için toplam indirme sınırına ulaşıldı; bazı kaynaklar gömülmedi.")
                self._cache[cache_key] = None
                return None
            self._fetched_bytes += len(body)

            content_type = response.headers.get("content-type", "").split(";", 1)[0].strip()
            if not content_type or content_type in {"application/octet-stream", "binary/octet-stream"}:
                guessed, _encoding = mimetypes.guess_type(urlsplit(url).path)
                content_type = guessed or content_type or "application/octet-stream"

            result = (body, content_type)
            self._cache[cache_key] = result
            return result
        except Exception as exc:  # Network failures should not abort the whole capture.
            self.warnings.append(f"Kaynak alınırken hata oluştu ({url}): {exc}")
            self._cache[cache_key] = None
            return None

    def _warn_fetch_limit(self, message: str) -> None:
        if not self._fetch_limit_warning_added:
            self.warnings.append(message)
            self._fetch_limit_warning_added = True

    @staticmethod
    def _cache_key(url: str) -> str:
        return urldefrag(url.strip()).url

    def _note_embedded(self, url: str) -> None:
        key = self._cache_key(url)
        if key not in self._embedded_urls:
            self._embedded_urls.add(key)
            self.embedded_count += 1

    @staticmethod
    def _to_data_uri(body: bytes, mime_type: str) -> str:
        encoded = base64.b64encode(body).decode("ascii")
        return f"data:{mime_type};base64,{encoded}"

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from webpagekeep.domain.models import ContentSelection, SelectionItem

ProgressCallback = Callable[[str], None]


class PreviewCancelledError(Exception):
    """Raised when the user cancels or closes the preview browser."""


PREVIEW_SELECTOR_SCRIPT = r"""() => {
    if (window.__webpagekeepPickerInstalled) return { iframeCount: 0 };
    window.__webpagekeepPickerInstalled = true;

    const host = document.createElement('div');
    host.id = '__webpagekeep_preview_host__';
    host.style.cssText = 'all:initial;position:fixed;top:12px;right:12px;z-index:2147483647;';
    (document.body || document.documentElement).appendChild(host);
    const shadow = host.attachShadow({ mode: 'open' });

    shadow.innerHTML = `
      <style>
        :host { all: initial; }
        * { box-sizing: border-box; }
        .panel {
          width: 360px; max-width: calc(100vw - 24px); max-height: calc(100vh - 24px);
          overflow: hidden; display: flex; flex-direction: column;
          color: #eaf0f8; background: #172235; border: 1px solid #3a4b65;
          border-radius: 12px; box-shadow: 0 12px 40px rgba(0,0,0,.34);
          font: 13px/1.4 Segoe UI, Arial, sans-serif;
        }
        header {
          flex: 0 0 auto;
          padding: 13px 15px 10px;
          border-bottom: 1px solid #33435a;
        }
        .brand { font-size: 15px; font-weight: 700; letter-spacing: .1px; }
        .hint { margin-top: 4px; color: #b7c4d6; font-size: 11px; }
        .body {
          flex: 1 1 auto;
          min-height: 0;
          max-height: calc(100vh - 160px);
          padding: 11px 13px;
          overflow-x: hidden;
          overflow-y: auto;
          overscroll-behavior: contain;
        }
        .label { margin: 2px 0 7px; color: #aebdd0; font-size: 10px; font-weight: 700; letter-spacing: .7px; text-transform: uppercase; }
        .modes { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }
        button {
          border: 1px solid #536680; border-radius: 7px; padding: 8px 9px;
          color: #eaf0f8; background: #25354b; cursor: pointer;
          font: 600 11px/1.25 Segoe UI, Arial, sans-serif;
        }
        button:hover { background: #344962; }
        button.active { border-color: #8bb8ff; background: #284f80; color: white; }
        button:disabled { opacity: .42; cursor: not-allowed; }
        .section { margin-top: 13px; }
        .list { display: flex; flex-direction: column; gap: 5px; }
        .row { display: flex; align-items: center; gap: 7px; padding: 7px 8px; border-radius: 7px; background: #213047; min-width: 0; }
        .row-main { min-width: 0; flex: 1; }
        .row-title { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; font-weight: 600; }
        .row-sub { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; color: #aebdd0; font-size: 10px; }
        .small { padding: 5px 7px; min-width: 34px; }
        .empty { color: #9eacc0; font-size: 11px; padding: 7px 2px; }
        .notice { margin-top: 9px; padding: 8px 9px; color: #d6e3f5; background: #263b55; border-radius: 7px; font-size: 10px; }
        footer {
          flex: 0 0 auto;
          border-top: 1px solid #33435a;
          padding: 10px 12px;
          display: flex;
          align-items: center;
          gap: 7px;
        }
        .count { color: #b7c4d6; margin-right: auto; font-size: 11px; }
        .cancel { background: transparent; }
        .finish { border-color: #348a69; background: #176447; }
        .finish:hover { background: #207b58; }
        .finish:disabled { background: #25354b; border-color: #536680; }
      </style>
      <section class="panel" role="region" aria-label="WebPageKeep içerik seçimi">
        <header>
          <div class="brand">WebPageKeep · İçerik seçimi</div>
          <div class="hint">Sayfada bir öğeye tıklayarak seçin. Üst kapsayıcıyı seçmek için Shift + tıklayın.</div>
        </header>
        <div class="body">
          <div class="label">Seçim biçimi</div>
          <div class="modes">
            <button type="button" data-mode="include" class="active">Yalnızca seçtiklerimi kaydet</button>
            <button type="button" data-mode="exclude">Seçtiklerimi çıkar</button>
          </div>
          <div class="section">
            <div class="label">Seçilen öğeler</div>
            <div class="list" id="selected-list"><div class="empty">Henüz bir öğe seçilmedi.</div></div>
          </div>
          <div class="section">
            <div class="label">Iframe / gömülü belgeler</div>
            <div class="list" id="frame-list"><div class="empty">Iframe bulunamadı.</div></div>
          </div>
          <div class="notice" id="notice">Not: Iframe öğesini seçebilir veya çıkarabilirsiniz. Iframe içindeki belgenin arşivlenmesi sonraki geliştirme aşamasında eklenecek.</div>
        </div>
        <footer>
          <span class="count" id="selection-count">0 öğe</span>
          <button type="button" class="cancel" id="cancel">Vazgeç</button>
          <button type="button" class="finish" id="finish" disabled>Seçimi onayla ve kaydet</button>
        </footer>
      </section>
    `;

    const panel = shadow.querySelector('.panel');
    const selectedList = shadow.querySelector('#selected-list');
    const frameList = shadow.querySelector('#frame-list');
    const countLabel = shadow.querySelector('#selection-count');
    const finishButton = shadow.querySelector('#finish');
    const state = { mode: 'include', items: [] };

    const highlightStyle = document.createElement('style');
    highlightStyle.id = '__webpagekeep_selection_styles__';
    highlightStyle.textContent = `
      [data-wpk-selection="include"] { outline: 3px solid #16a36a !important; outline-offset: -3px !important; }
      [data-wpk-selection="exclude"] { outline: 3px solid #e34c55 !important; outline-offset: -3px !important; }
    `;
    (document.head || document.documentElement).appendChild(highlightStyle);

    const hoverBox = document.createElement('div');
    hoverBox.style.cssText = 'position:fixed;left:0;top:0;width:0;height:0;display:none;pointer-events:none;border:2px solid #4c9bff;background:rgba(76,155,255,.10);box-sizing:border-box;border-radius:2px;z-index:2147483646;';
    shadow.appendChild(hoverBox);

    function cssPath(element) {
      const parts = [];
      let current = element;
      while (current && current.nodeType === 1 && current !== document.body) {
        let part = current.localName;
        const parentElement = current.parentElement;
        if (current.id) {
          part += '#' + CSS.escape(current.id);
        } else if (parentElement) {
          const peers = Array.from(parentElement.children).filter(item => item.localName === current.localName);
          if (peers.length > 1) part += `:nth-of-type(${peers.indexOf(current) + 1})`;
        }
        parts.unshift(part);
        current = parentElement;
      }
      return parts.length ? 'body > ' + parts.join(' > ') : 'body';
    }

    function elementLabel(element) {
      const raw = element.getAttribute('aria-label') || element.getAttribute('title') ||
        element.getAttribute('alt') || element.innerText || element.id ||
        (typeof element.className === 'string' ? element.className : '') || element.localName;
      return String(raw).replace(/\\s+/g, ' ').trim().slice(0, 92) || element.localName;
    }

    function makeItem(element) {
      const tag = element.localName.toLowerCase();
      return {
        selector: cssPath(element),
        tag_name: tag,
        label: elementLabel(element),
        is_frame: tag === 'iframe' || tag === 'frame'
      };
    }

    function refreshMarks() {
      document.querySelectorAll('[data-wpk-selection]').forEach(element => element.removeAttribute('data-wpk-selection'));
      for (const item of state.items) {
        try {
          document.querySelectorAll(item.selector).forEach(element => element.setAttribute('data-wpk-selection', state.mode));
        } catch (_) {}
      }
    }

    function renderSelected() {
      selectedList.replaceChildren();
      if (!state.items.length) {
        const empty = document.createElement('div');
        empty.className = 'empty';
        empty.textContent = 'Henüz bir öğe seçilmedi.';
        selectedList.appendChild(empty);
      }
      state.items.forEach((item, index) => {
        const row = document.createElement('div'); row.className = 'row';
        const main = document.createElement('div'); main.className = 'row-main';
        const title = document.createElement('div'); title.className = 'row-title';
        title.textContent = `<${item.tag_name}> ${item.label}`;
        const sub = document.createElement('div'); sub.className = 'row-sub'; sub.textContent = item.selector;
        main.append(title, sub);
        const remove = document.createElement('button'); remove.className = 'small'; remove.type = 'button';
        remove.textContent = '×'; remove.title = 'Seçimi kaldır';
        remove.addEventListener('click', () => { state.items.splice(index, 1); renderAll(); });
        row.append(main, remove); selectedList.appendChild(row);
      });
      countLabel.textContent = `${state.items.length} öğe seçildi`;
      finishButton.disabled = state.mode === 'include' && state.items.length === 0;
    }

    function renderAll() {
      refreshMarks();
      renderSelected();
      renderFrames();
      shadow.querySelectorAll('[data-mode]').forEach(button => {
        button.classList.toggle('active', button.dataset.mode === state.mode);
      });
    }

    function toggleItem(item) {
      const index = state.items.findIndex(existing => existing.selector === item.selector);
      if (index >= 0) state.items.splice(index, 1);
      else state.items.push(item);
      renderAll();
    }

    function renderFrames() {
      frameList.replaceChildren();
      const frames = Array.from(document.querySelectorAll('iframe, frame'));
      if (!frames.length) {
        const empty = document.createElement('div'); empty.className = 'empty';
        empty.textContent = 'Iframe bulunamadı.'; frameList.appendChild(empty); return;
      }
      frames.forEach((frame, index) => {
        const item = makeItem(frame);
        const row = document.createElement('div'); row.className = 'row';
        const main = document.createElement('div'); main.className = 'row-main';
        const title = document.createElement('div'); title.className = 'row-title';
        title.textContent = frame.title || frame.name || `Iframe ${index + 1}`;
        const sub = document.createElement('div'); sub.className = 'row-sub';
        sub.textContent = frame.getAttribute('src') || 'src belirtilmemiş';
        main.append(title, sub);
        const selected = state.items.some(existing => existing.selector === item.selector);
        const button = document.createElement('button'); button.className = 'small'; button.type = 'button';
        button.textContent = selected ? 'Kaldır' : 'Seç';
        button.addEventListener('click', () => {
          frame.scrollIntoView({ block: 'center', behavior: 'auto' });
          toggleItem(item);
        });
        row.append(main, button); frameList.appendChild(row);
      });
    }

    function pickable(element) {
      if (!(element instanceof Element) || !document.body.contains(element)) return null;
      if (['html', 'body', 'head', 'script', 'style', 'link', 'meta', 'noscript'].includes(element.localName)) return null;
      if (element.id === host.id || host.contains(element)) return null;
      return element;
    }

    function onMove(event) {
      if (event.composedPath && event.composedPath().includes(host)) { hoverBox.style.display = 'none'; return; }
      const element = pickable(document.elementFromPoint(event.clientX, event.clientY));
      if (!element) { hoverBox.style.display = 'none'; return; }
      const rect = element.getBoundingClientRect();
      hoverBox.style.display = 'block';
      hoverBox.style.left = `${Math.max(0, rect.left)}px`;
      hoverBox.style.top = `${Math.max(0, rect.top)}px`;
      hoverBox.style.width = `${Math.max(0, Math.min(rect.width, innerWidth - rect.left))}px`;
      hoverBox.style.height = `${Math.max(0, Math.min(rect.height, innerHeight - rect.top))}px`;
    }

    function onClick(event) {
      if (event.composedPath && event.composedPath().includes(host)) return;
      let element = pickable(event.target);
      if (!element) return;
      if (event.shiftKey && element.parentElement && element.parentElement !== document.body) {
        element = pickable(element.parentElement) || element;
      }
      event.preventDefault(); event.stopPropagation(); event.stopImmediatePropagation();
      toggleItem(makeItem(element));
    }

    window.addEventListener('mousemove', onMove, true);
    window.addEventListener('click', onClick, true);
    shadow.querySelectorAll('[data-mode]').forEach(button => {
      button.addEventListener('click', () => {
        if (state.mode !== button.dataset.mode) {
          state.mode = button.dataset.mode;
          state.items = [];
          shadow.querySelector('#notice').textContent = 'Seçim modu değişti; önceki seçimler temizlendi. Yeni mod için bölümleri yeniden seçin.';
          renderAll();
        }
      });
    });

    shadow.querySelector('#cancel').addEventListener('click', () => {
      window.__webpagekeep_complete({ cancelled: true });
    });
    finishButton.addEventListener('click', () => {
      window.__webpagekeep_complete({
        cancelled: false,
        mode: state.mode,
        items: state.items
      });
    });

    window.__wpk_cleanup = () => {
      window.removeEventListener('mousemove', onMove, true);
      window.removeEventListener('click', onClick, true);
      document.querySelectorAll('[data-wpk-selection]').forEach(element => element.removeAttribute('data-wpk-selection'));
      highlightStyle.remove();
      host.remove();
      delete window.__webpagekeepPickerInstalled;
      delete window.__wpk_cleanup;
    };

    renderAll();
    return { iframeCount: document.querySelectorAll('iframe, frame').length };
}"""


async def choose_content_selection(
    page: Any,
    progress: ProgressCallback | None = None,
) -> ContentSelection:
    """Show an in-page selection toolbar and wait for the user's decision."""

    def report(message: str) -> None:
        if progress is not None:
            progress(message)

    completed = asyncio.Event()
    payload: dict[str, Any] = {}

    async def on_complete(_source: Any, result: Any) -> None:
        if isinstance(result, dict):
            payload.update(result)
        completed.set()

    await page.expose_binding("__webpagekeep_complete", on_complete)
    details = await page.evaluate(PREVIEW_SELECTOR_SCRIPT)
    await page.bring_to_front()
    iframe_count = int(details.get("iframeCount", 0)) if isinstance(details, dict) else 0
    report(
        "Önizleme açık: Chromium penceresinde içerik bölümlerini seçin. "
        f"Bulunan iframe/frame: {iframe_count}."
    )
    report("Seçimi onaylamak veya iptal etmek için sayfanın sağ üstündeki WebPageKeep panelini kullanın.")

    while not completed.is_set():
        if page.is_closed():
            raise PreviewCancelledError("Önizleme penceresi kapatıldığı için işlem iptal edildi.")
        await asyncio.sleep(0.15)

    if payload.get("cancelled"):
        raise PreviewCancelledError("Kullanıcı önizleme işlemini iptal etti.")

    mode = payload.get("mode")
    raw_items = payload.get("items", [])
    if mode not in {"include", "exclude"} or not isinstance(raw_items, list):
        raise RuntimeError("Önizleme penceresinden geçersiz seçim verisi alındı.")

    items: list[SelectionItem] = []
    for raw_item in raw_items:
        if not isinstance(raw_item, dict):
            continue
        selector = raw_item.get("selector")
        tag_name = raw_item.get("tag_name")
        label = raw_item.get("label", "")
        if not isinstance(selector, str) or not selector.strip():
            continue
        if not isinstance(tag_name, str) or not tag_name.strip():
            continue
        items.append(
            SelectionItem(
                selector=selector,
                tag_name=tag_name[:32],
                label=str(label)[:120],
                is_frame=bool(raw_item.get("is_frame", False)),
            )
        )

    if mode == "include" and not items:
        raise RuntimeError("Yalnızca seçilen içerik kaydedilecek modunda bölüm seçilmedi.")

    await page.evaluate("() => window.__wpk_cleanup && window.__wpk_cleanup()")
    return ContentSelection(mode=mode, items=tuple(items))

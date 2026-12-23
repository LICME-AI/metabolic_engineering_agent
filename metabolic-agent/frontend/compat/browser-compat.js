/* HTTP compatibility for the packaged frontend; native APIs remain preferred. */
(() => {
  "use strict";

  const cryptoApi = globalThis.crypto;
  if (cryptoApi && typeof cryptoApi.randomUUID !== "function" &&
      typeof cryptoApi.getRandomValues === "function") {
    Object.defineProperty(cryptoApi, "randomUUID", {
      configurable: true,
      writable: true,
      value: function randomUUID() {
        const bytes = cryptoApi.getRandomValues(new Uint8Array(16));
        bytes[6] = (bytes[6] & 0x0f) | 0x40;
        bytes[8] = (bytes[8] & 0x3f) | 0x80;
        const hex = Array.from(bytes, byte => byte.toString(16).padStart(2, "0")).join("");
        return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16),
          hex.slice(16, 20), hex.slice(20)].join("-");
      },
    });
  }

  function copyUsingSelection(text) {
    const active = document.activeElement;
    const selection = document.getSelection();
    const ranges = selection ? Array.from({length: selection.rangeCount},
      (_, index) => selection.getRangeAt(index).cloneRange()) : [];
    const inputSelection = active instanceof HTMLTextAreaElement ||
      (active instanceof HTMLInputElement && active.selectionStart !== null)
      ? [active.selectionStart, active.selectionEnd, active.selectionDirection] : null;
    const input = document.createElement("textarea");
    input.value = text;
    input.readOnly = true;
    input.tabIndex = -1;
    input.setAttribute("aria-hidden", "true");
    input.style.cssText = "position:fixed;left:0;top:0;width:1px;height:1px;opacity:0;";
    document.body.append(input);
    try {
      input.focus({preventScroll: true});
      input.select();
      if (!document.execCommand("copy")) {
        throw new Error("The browser refused selection-based copying");
      }
    } finally {
      input.remove();
      if (active instanceof HTMLElement && active.isConnected) {
        active.focus({preventScroll: true});
        if (inputSelection) active.setSelectionRange(...inputSelection);
      }
      if (selection) {
        selection.removeAllRanges();
        ranges.forEach(range => selection.addRange(range));
      }
    }
  }

  function showManualCopy(text) {
    const active = document.activeElement;
    const dialog = document.createElement("dialog");
    dialog.setAttribute("aria-label", "手动复制文本");
    dialog.style.cssText = "width:min(640px,90vw);padding:24px;border:1px solid #777;border-radius:12px;";
    const title = document.createElement("h2");
    title.textContent = "请手动复制";
    const description = document.createElement("p");
    description.textContent = "浏览器未允许自动复制。请复制下方已选中的文本，或长按文本选择复制。";
    const input = document.createElement("textarea");
    input.setAttribute("aria-label", "待复制文本");
    input.readOnly = true;
    input.value = text;
    input.style.cssText = "display:block;width:100%;min-height:220px;box-sizing:border-box;margin:16px 0;";
    const close = document.createElement("button");
    close.type = "button";
    close.textContent = "关闭";
    close.addEventListener("click", () => dialog.close());
    dialog.addEventListener("close", () => {
      dialog.remove();
      if (active instanceof HTMLElement && active.isConnected) active.focus({preventScroll: true});
    }, {once: true});
    dialog.append(title, description, input, close);
    document.body.append(dialog);
    dialog.showModal();
    input.focus({preventScroll: true});
    input.select();
  }

  async function copyText(value) {
    const text = String(value);
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      try {
        await navigator.clipboard.writeText(text);
        return true;
      } catch (error) {
        console.warn("Native clipboard copy failed; trying selection-based copying.", error);
      }
    }
    try {
      copyUsingSelection(text);
      return true;
    } catch (error) {
      console.warn("Automatic clipboard copy failed; showing text for manual copying.", error);
      showManualCopy(text);
      return false;
    }
  }

  Object.defineProperty(globalThis, "MetabolicBrowserCompat", {
    configurable: false,
    writable: false,
    value: Object.freeze({copyText}),
  });
})();

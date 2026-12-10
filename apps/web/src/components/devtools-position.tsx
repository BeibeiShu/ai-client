"use client";

import { useEffect } from "react";

export function DevToolsPosition() {
  useEffect(() => {
    const style = document.createElement("style");
    style.dataset.appDevtools = "";
    style.textContent = `
      #devtools-indicator {
        position: fixed !important;
        inset: 0 auto 0 12px !important;
        height: fit-content;
        margin-block: auto;
      }

      #nextjs-dev-tools-menu {
        inset: 50% auto auto 60px !important;
        transform: translateY(-50%);
        min-width: min(248px, calc(100vw - 72px)) !important;
        max-width: calc(100vw - 72px);
        max-height: calc(100dvh - 24px);
        overflow: auto !important;
      }
    `;

    function install() {
      const root = document.querySelector("nextjs-portal")?.shadowRoot;
      if (!root) return false;
      root.append(style);
      return true;
    }

    const observer = new MutationObserver(() => {
      if (install()) observer.disconnect();
    });
    if (!install()) observer.observe(document.documentElement, { childList: true, subtree: true });

    return () => {
      observer.disconnect();
      style.remove();
    };
  }, []);

  return null;
}

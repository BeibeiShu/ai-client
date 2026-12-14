const mobileChatQuery = "(width < 48rem)";
const keyboardDismissDistance = 12;

export function bindChatViewport(container: HTMLElement) {
  const view = container.ownerDocument.defaultView;
  const viewport = view?.visualViewport;
  if (!view || !viewport) return;

  const mobile = view.matchMedia(mobileChatQuery);
  const updateViewport = () => {
    if (viewport.scale !== 1) {
      container.style.removeProperty("--chat-viewport-height");
      container.style.removeProperty("--chat-viewport-top");
      return;
    }

    if (mobile.matches && view.scrollY !== 0) {
      view.scrollTo(0, 0);
    }
    container.style.setProperty("--chat-viewport-height", `${viewport.height}px`);
    container.style.setProperty("--chat-viewport-top", `${viewport.offsetTop}px`);
  };

  updateViewport();
  viewport.addEventListener("resize", updateViewport);
  viewport.addEventListener("scroll", updateViewport);
  view.addEventListener("scroll", updateViewport);
  return () => {
    viewport.removeEventListener("resize", updateViewport);
    viewport.removeEventListener("scroll", updateViewport);
    view.removeEventListener("scroll", updateViewport);
  };
}

export type TouchPoint = Pick<Touch, "identifier" | "clientX" | "clientY">;

export function dismissComposerOnSwipe(
  start: TouchPoint | null,
  touch: TouchPoint,
  composer: HTMLTextAreaElement | null,
) {
  if (!start || start.identifier !== touch.identifier || !composer) return;
  if (composer.ownerDocument.activeElement !== composer) return;

  const down = touch.clientY - start.clientY;
  const across = Math.abs(touch.clientX - start.clientX);
  if (down > keyboardDismissDistance && down > across) composer.blur();
}

import assert from "node:assert/strict";
import test from "node:test";
import { bindChatViewport, dismissComposerOnSwipe } from "../src/lib/chat-viewport.ts";

function createViewportFixture({ mobile = true, supported = true } = {}) {
  const viewport = Object.assign(new EventTarget(), { height: 844, offsetTop: 0, scale: 1 });
  const view = Object.assign(new EventTarget(), {
    visualViewport: supported ? viewport : null,
    scrollY: 0,
    matchMedia: () => ({ matches: mobile }),
    scrollTo(x, y) {
      assert.equal(x, 0);
      assert.equal(y, 0);
      this.scrollY = 0;
    },
  });
  const properties = new Map();
  const container = {
    ownerDocument: { defaultView: view },
    style: { setProperty: properties.set.bind(properties), removeProperty: properties.delete.bind(properties) },
  };
  return { container, properties, view, viewport };
}

test("syncs keyboard height and pan events and corrects document scrolling on mobile", () => {
  const { container, properties, view, viewport } = createViewportFixture();
  const unbind = bindChatViewport(container);
  assert.equal(properties.get("--chat-viewport-height"), "844px");

  viewport.height = 520;
  viewport.dispatchEvent(new Event("resize"));
  assert.equal(properties.get("--chat-viewport-height"), "520px");

  viewport.offsetTop = 86;
  viewport.dispatchEvent(new Event("scroll"));
  assert.equal(properties.get("--chat-viewport-top"), "86px");

  view.scrollY = 120;
  view.dispatchEvent(new Event("scroll"));
  assert.equal(view.scrollY, 0);

  Object.assign(viewport, { height: 844, offsetTop: 0 });
  viewport.dispatchEvent(new Event("resize"));
  assert.equal(properties.get("--chat-viewport-height"), "844px");
  assert.equal(properties.get("--chat-viewport-top"), "0px");

  unbind();
  Object.assign(viewport, { height: 400, offsetTop: 30 });
  viewport.dispatchEvent(new Event("resize"));
  viewport.dispatchEvent(new Event("scroll"));
  view.scrollY = 10;
  view.dispatchEvent(new Event("scroll"));
  assert.equal(properties.get("--chat-viewport-height"), "844px");
  assert.equal(properties.get("--chat-viewport-top"), "0px");
  assert.equal(view.scrollY, 10);
});

test("leaves CSS defaults in effect without VisualViewport and during pinch zoom", () => {
  const unsupported = createViewportFixture({ supported: false });
  assert.equal(bindChatViewport(unsupported.container), undefined);
  assert.equal(unsupported.properties.size, 0);

  const { container, properties, view, viewport } = createViewportFixture();
  const unbind = bindChatViewport(container);
  view.scrollY = 72;
  viewport.scale = 1.5;
  viewport.dispatchEvent(new Event("resize"));
  assert.equal(properties.size, 0);
  assert.equal(view.scrollY, 72);

  viewport.scale = 1;
  viewport.dispatchEvent(new Event("resize"));
  assert.equal(properties.get("--chat-viewport-height"), "844px");
  assert.equal(view.scrollY, 0);
  unbind();
});

test("does not reset desktop scrolling", () => {
  const { container, view } = createViewportFixture({ mobile: false });
  const unbind = bindChatViewport(container);
  view.scrollY = 72;
  view.dispatchEvent(new Event("scroll"));
  assert.equal(view.scrollY, 72);
  unbind();
});

test("blurs only the focused composer after a deliberate downward swipe", () => {
  const ownerDocument = { activeElement: null };
  let blurCount = 0;
  const composer = {
    ownerDocument,
    blur() {
      blurCount++;
      ownerDocument.activeElement = null;
    },
  };
  const start = { identifier: 1, clientX: 100, clientY: 200 };
  const down = { ...start, clientY: 213 };
  ownerDocument.activeElement = composer;

  dismissComposerOnSwipe(start, { ...start, clientY: 212 }, composer);
  dismissComposerOnSwipe(start, { ...start, clientY: 160 }, composer);
  dismissComposerOnSwipe(start, { ...down, clientX: 150 }, composer);
  dismissComposerOnSwipe(start, { ...down, identifier: 2 }, composer);
  dismissComposerOnSwipe(null, down, composer);
  assert.equal(blurCount, 0);

  dismissComposerOnSwipe(start, down, composer);
  dismissComposerOnSwipe(start, down, composer);
  assert.equal(blurCount, 1);
});

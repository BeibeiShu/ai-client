import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { registerHooks } from "node:module";
import test from "node:test";
import { Children, createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ts from "typescript";

const components = new URL("../src/components/", import.meta.url);
const menuUrl = new URL("sidebar-account-menu.tsx", components);
const hooks = registerHooks({
  resolve(specifier, context, next) {
    if (!specifier.startsWith("@/components/ui/")) return next(specifier, context);
    return next(new URL(`${specifier.slice("@/components/".length)}.tsx`, components).href, context);
  },
  load(url, context, next) {
    if (!url.startsWith(components.href) || !url.endsWith(".tsx")) return next(url, context);
    const { outputText } = ts.transpileModule(readFileSync(new URL(url), "utf8"), {
      compilerOptions: { jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ESNext },
    });
    return { format: "module", source: outputText, shortCircuit: true };
  },
});
const { SidebarAccountMenu } = await import(menuUrl.href);
hooks.deregister();

function menuActions(props) {
  const [, content] = Children.toArray(SidebarAccountMenu(props).props.children);
  return Object.fromEntries(Children.toArray(content.props.children).filter(({ props: item }) => item.onClick).map(({ props: item }) => [
    item["aria-label"] ?? Children.toArray(item.children).find((child) => typeof child === "string").trim(),
    item.onClick,
  ]));
}

test("renders one account and settings trigger in the sidebar footer", () => {
  const sidebar = readFileSync(new URL("sidebar.tsx", components), "utf8");
  const footer = sidebar.match(/<footer\b[^>]*>([\s\S]*?)<\/footer>/)[1];
  assert.match(footer, /^\s*<SidebarAccountMenu\b[^>]*\/>\s*$/);

  const markup = renderToStaticMarkup(createElement(SidebarAccountMenu, { username: "alex", signedInAccounts: [] }));
  assert.equal((markup.match(/<button\b/g) ?? []).length, 1);
  assert.match(markup, /aria-haspopup="menu"/);
  assert.match(markup, /aria-label="Account and settings for alex"/);
  assert.match(markup, />alex<\/span>/);
});

test("activates account, settings, admin and sign-out callbacks from the menu", () => {
  const selected = [];
  const props = {
    username: "alex",
    openAccount: () => selected.push("account"),
    openSettings: () => selected.push("settings"),
    logout: () => selected.push("logout"),
    signedInAccounts: [{ id: "account-2", username: "sam" }],
    switchAccount: (id) => selected.push(id),
  };
  assert.deepEqual(Object.keys(menuActions(props)), ["Account", "Settings", "Switch to sam", "Add account", "Sign out"]);

  const actions = menuActions({ ...props, openUserManagement: () => selected.push("admin") });
  actions.Account();
  actions.Settings();
  actions["User management"]();
  actions["Switch to sam"]();
  actions["Sign out"]();
  assert.deepEqual(selected, ["account", "settings", "admin", "account-2", "logout"]);
});

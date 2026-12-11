// SPDX-FileCopyrightText: 2026 basecubedev
// SPDX-License-Identifier: AGPL-3.0-or-later
import { getContext, setContext } from "svelte";

const SHELL = Symbol("shell");

/**
 * What the shared menu, top bar and phone bar need from the app that hosts
 * them, handed down once from its root component:
 *
 *   pageSet   createPageSet(...) of the app's pages
 *   nav       createRouter(pageSet): { router, href, setPinned }
 *   short     the word under the mark when the menu is folded
 *   locked    (page) => true when the page needs a sign-in first
 *   mark      optional (pageId) => "error" | "warning" | "info" | "": a page
 *             with something waiting gets a dot and the words for it
 *   shown     optional (page) => false keeps a page out of the menu, the
 *             phone bar and More for now, as pages with nothing to show yet;
 *             its address still opens it, and the bar is not edited meanwhile
 *   session   { authenticated, label, icon, pill, leavesOnSignOut, signIn(),
 *             signOut() }; pill false keeps the label out of the top bar (the
 *             phone sheet still shows it); leavesOnSignOut true says a
 *             sign-out leaves for another view, so the phone sheet closes
 *   links     [{ href, icon, label, testid, external }], opened in place, or in
 *             a new tab when external is true
 *   about     optional { notices, version, tagPrefix, links } for the About page:
 *             notice files beside the bundle beyond the shared ones, the version
 *             when the app knows it better than build.json, the prefix of its
 *             release tags, and extra source links
 *   help      optional { support: { page, label, hint } } for the help panel:
 *             the page that writes a support bundle, and the keys of its
 *             words when they are not the shared "help.support" ones
 */
export function provideShell(shell) {
  setContext(SHELL, shell);
  return shell;
}

export function useShell() {
  return getContext(SHELL);
}

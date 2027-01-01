/* SPDX-FileCopyrightText: 2026 basecubedev */
/* SPDX-License-Identifier: AGPL-3.0-or-later */
import{$ as e,F as t,L as i,mt as r,n}from"./vendor.js";import{Y as a}from"./guides.js";var o=i(`<span class="spinner svelte-3o7o1r"><!></span>`);function s(i,s){let c=n(s,`size`,3,``);var l=o(),u=e(l);a(u,{name:`loader`,get size(){return c()}}),r(l),t(i,l)}export{s as t};
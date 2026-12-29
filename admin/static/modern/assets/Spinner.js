/* SPDX-FileCopyrightText: 2026 basecubedev */
/* SPDX-License-Identifier: AGPL-3.0-or-later */
import{F as e,L as t,Q as n,n as r,pt as i}from"./vendor.js";import{Y as a}from"./guides.js";var o=t(`<span class="spinner svelte-3o7o1r"><!></span>`);function s(t,s){let c=r(s,`size`,3,``);var l=o(),u=n(l);a(u,{name:`loader`,get size(){return c()}}),i(l),e(t,l)}export{s as t};
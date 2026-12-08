# Logo and Chat Icons

The project's mark is the inverter's bolt in a ring of the four energies:
solar top left, home top right, grid bottom right, battery bottom left. It is
drawn once, in `frontend/shared/brand/mark.js`, with the colours of
`frontend/shared/styles/tokens.css`. The browser tab's icon is built from it,
and so is every file in `docs/assets/brand/`, kept there for use outside the
apps: a forum post, a chat, a profile picture.

## Logo

| File | What |
| --- | --- |
| `logo/logo.svg` | the browser tab's icon, scalable |
| `logo/logo-16.png` to `logo/logo-512.png` | 16, 32, 48, 64, 128, 180, 192, 256 and 512 px |
| `logo/favicon.ico` | 16, 32 and 48 px in one file |

![EMS SolarFlow logo](../assets/brand/logo/logo-128.png)

The installable app's icons (`app-icon-192.png`, `app-icon-512.png`, the
maskable one and `apple-touch-icon.png`) live where the front ends' builds
take them from, in `frontend/shared/brand/`, drawn by
`scripts/build_app_icons.mjs` (Inkscape) from the same mark.

## Chat icons

Each icon keeps the ring and puts in its centre what its room is for. The tile
fills the square, since chat clients cut avatars to a circle; the ring sits
inside it. Every icon comes as `chat/<name>.svg` and as PNG in 128, 256 and
512 px (`chat/<name>-512.png`, the one to upload).

The project's Matrix space starts with the first six rooms; the next three
follow when the language rooms get crowded. Topics are in English, the
German room's in German.

| Icon | Room | Topic |
| --- | --- | --- |
| ![space](../assets/brand/chat/space-128.png) | **EMS SolarFlow** (the space) | Local control for Zendure SolarFlow, no cloud. |
| ![welcome](../assets/brand/chat/welcome-128.png) | **Willkommen / Welcome** | Start here: rules, links and which room is for what. |
| ![releases](../assets/brand/chat/releases-128.png) | **Releases** | New versions and latest builds to test. |
| ![german](../assets/brand/chat/german-128.png) | **Deutsch** | Fragen, Hilfe und Austausch auf Deutsch. |
| ![english](../assets/brand/chat/english-128.png) | **English** | Questions, help and chat in English. |
| ![testing](../assets/brand/chat/testing-128.png) | **Testing** | Try latest builds: what works, what doesn't. |
| ![ideas](../assets/brand/chat/ideas-128.png) | **Ideen / Ideas** | Wishes and ideas, talked through before GitHub. |
| ![help](../assets/brand/chat/help-128.png) | **Hilfe / Help** (later) | Setup problems; please add model, version and log. |
| ![devices](../assets/brand/chat/devices-128.png) | **Geräte / Devices** (later) | Which inverters and meters run for you. |
| ![off-topic](../assets/brand/chat/off-topic-128.png) | **Off-Topic** (later) | Everything else about solar and batteries. |
| ![developer](../assets/brand/chat/developer-128.png) | the developer's own account | |

In Welcome and Releases only moderators send messages. The space marks the
first six rooms as suggested, so a new member sees them on joining. Public
rooms stay unencrypted, or a newcomer cannot read what was said before.

## Drawing them again

```bash
node tools/build_brand_assets.mjs          # every SVG, PNG and the ICO
node tools/build_brand_assets.mjs --check  # compares the files with the mark
```

Draw them again after a change to the mark, to its colours in `tokens.css` or
to the Lucide version: `frontend/shared/tests/brand-assets.test.js` fails
until the SVG files match. On a Dependabot pull request the dependency refresh
draws them again when a Lucide update redrew one of the icons
(`docs/developer/ci-release.md`); the
room avatars in the chat then still show the old icon until they are uploaded
again. Playwright's Chromium renders the PNG files
(`npx playwright install chromium`). The tool removes no file: one it no
longer writes, after an icon is renamed or dropped, is removed by hand, and
`--check` names it. A change to the mark also needs `scripts/build_app_icons.mjs`
for the app's icons.

The centre of Welcome, Releases, Testing, Ideas, Devices, Off-Topic and the
developer's icon is a [Lucide](https://lucide.dev) icon (ISC and MIT); DE, EN
and the question mark are DejaVu Sans Bold outlines (Bitstream Vera licence,
`LICENSES/Bitstream-Vera.txt`), so they look the same wherever the file is
opened.

# Flashing the card

> **Video:** [Set Up Your Appliance](https://www.youtube.com/watch?v=1gVK7pp9y0Q)
> ([Deutsch](https://www.youtube.com/watch?v=5TGAYqA6CVc)), the whole setup in
> four minutes · [Install Raspberry Pi](https://www.youtube.com/watch?v=8yq6SYDR6sY),
> the older, longer walkthrough

## Purpose

Writing the appliance image onto an SD card. About twenty minutes, most of it
waiting. The browser part starts afterwards, in [First start](first-start.md).

> **Not confirmed on physical hardware.** The appliance image is derived and
> tested in emulation, not on a Raspberry Pi the maintainer owns — see
> [what that means](index.md#what-not-confirmed-means). This page asks you to
> erase a card, so it is worth knowing before you start.

> **Check that there is something to download before you start.** The
> [download link](https://github.com/basecubedev/ems-solarflow-api-control/releases/tag/appliance-image-latest)
> below appears once a build has published one; until then it is a 404 and no
> appliance image is listed on the
> [Releases page](https://github.com/basecubedev/ems-solarflow-api-control/releases)
> either. The steps below are complete regardless, and the file names are the
> ones a release carries. A local build writes the same names into `dist/`.

> **A new image is built every week**, so the card you flash comes up with a
> current Debian instead of spending its first boot pulling months of updates.
> Take the newest one; there is no reason to prefer an older.

> **Appliance images are published as *pre-releases*.** They are built by the
> project's CI rather than in the approved builder environment that holds the
> release key, so nothing you download carries a signature to check. Writing a
> card verifies no signature either way — [step 2](#2-check-the-download) is the
> check that exists, and it is the one that catches a bad download. What a
> signature would add is proof of *who* built the file, which is a question a
> checksum published beside the file cannot answer. The releases page also
> carries EMS release candidates, marked pre-release for an unrelated reason;
> the appliance images are the entries titled *Appliance image*.

## Before you start

| | |
| --- | --- |
| **Board** | Raspberry Pi 3, 3B+, 4 **or** 5 — you need the image for *your* board, they are not interchangeable. A Pi 3 or 3B+ boots from its card and nothing else; see below |
| **Card** | 16 GB or larger, and a card reader for your computer |
| **Cable** | Ethernet. The first start needs it; WLAN cannot be configured before the appliance runs |
| **Power** | The official supply for your board |

Everything on the card is erased. There is no undo.

## 1. Download the image for your board

**Where to get it.**
[**Download the appliance image**](https://github.com/basecubedev/ems-solarflow-api-control/releases/tag/appliance-image-latest)
— that link always names the newest build and lists one file per board. It is
the only address you need.

Not under **Packages** in the sidebar. That holds the EMS and Admin container
images, which the appliance downloads by itself once it runs; you never fetch
those by hand.

<details>
<summary>Looking for an older build, or arrived on the Releases page instead?</summary>

The [Releases page](https://github.com/basecubedev/ems-solarflow-api-control/releases) lists both products. The appliance images
are the entries **whose title starts with "Appliance image"** — open the one you
want and scroll to **Assets**, a collapsed list at the bottom of the release
notes. EMS releases are on that page too and carry no image, and the green
*Latest* badge is deliberately on one of those: only one of the two products
owns the `v*` tags. An entry titled *Partial build* was made for some boards
only, for a hardware test; the download link above never points at one.

</details>

**One file per board.** They are not interchangeable: the kernel and the
firmware differ.

| Board | File |
| --- | --- |
| Raspberry Pi 5 | `ems-solarflow-appliance-<version>-rpi5-arm64.img.xz` |
| Raspberry Pi 4 | `ems-solarflow-appliance-<version>-rpi4-arm64.img.xz` |
| Raspberry Pi 3 / 3B+ | `ems-solarflow-appliance-<version>-rpi3-arm64.img.xz` |

A **Raspberry Pi 3 boots from its SD card and nothing else**, and no `rpi3`
image is built for anything else. The Pi 4 image boots from an SD card, the
Pi 5 image from an SD card or an NVMe drive. **Neither boots from a USB SSD**:
the image finds its root through a boot-device tag that is set only for SD and
NVMe, so written to a USB SSD it stops in its initramfs and never reaches the
network.

Download the `.img.xz` **and** the `.img.xz.sha256` file beside it. The second
one is how you check the first arrived intact. The download is about 240 MB and
expands to 8.3 GiB on the card. Both Imager and balenaEtcher expand it while
they write, so **do not unpack it yourself.**

The same release also carries the source code of every package in the images,
as `ems-solarflow-appliance-<version>-sources-<n>-of-<N>.tar` with a
`-sources.json` that lists what is in which part, and the license texts of the
Docker programs in the images, whose packages ship none, as
`ems-solarflow-appliance-<version>-docker-notices.txt`, with the source of the
Go modules among them whose license asks for it in
`ems-solarflow-appliance-<version>-docker-module-sources.tar`. You do not need them to
install anything; they are there because the images contain open-source
software whose licenses require its source and notices to be offered beside it.

Not sure which board you have? The Pi 5 has a fan connector next to the USB-C
socket and two camera ports; a Pi 3 has a full-size HDMI socket and is powered
over micro-USB rather than USB-C. If in doubt, the model is printed on the board
itself, next to the GPIO pins.

## 2. Check the download

A truncated or corrupted download produces a card that half-boots and fails in
ways that look like broken hardware. This step takes ten seconds.

**First, make sure the folder holds only this week's download.** A new image is
built every Monday and every build uses the same file names, so a browser saves
the second one as `… (1).img.xz` and leaves the first in place. The commands
below match by pattern, and with two weeks of downloads present they will happily
check one week's checksum against the other week's image — which fails, and looks
exactly like a corrupted download. Move or delete the older pair before you
start.

**Windows** (PowerShell, in the download folder):

```powershell
Get-FileHash ems-solarflow-appliance-*.img.xz -Algorithm SHA256
Get-Content ems-solarflow-appliance-*.img.xz.sha256
```

**macOS**:

```bash
shasum -a 256 -c ems-solarflow-appliance-*.img.xz.sha256
```

**Linux**:

```bash
sha256sum -c ems-solarflow-appliance-*.img.xz.sha256
```

macOS and Linux print `OK` when it matches. On Windows, compare the two lines
by eye — the long hex string has to be identical.

**If they do not match**, first check that the folder really holds one image and
one `.sha256` — a leftover from an earlier week is the more common cause than a
bad download. If it is the only pair there, delete it and download it again. Do
not write a card from a file that failed this check.

## 3. Write the card

Use **Raspberry Pi Imager**. It is the official tool, it is maintained for
Windows, macOS and Linux, and it verifies what it wrote.

1. Install it from [raspberrypi.com/software](https://www.raspberrypi.com/software/).
2. Put the card in the reader.
3. Open Imager. Under **Operating System**, scroll to the bottom and choose
   **Use custom** — then pick the `.img.xz` you downloaded. Imager expands it
   while it writes; there is nothing to unpack first.
4. Under **Storage**, choose your card. *Read this line twice.* Imager lists
   every removable disk, and it will happily erase a backup drive.
5. Press **Write** and confirm. It asks whether to apply OS customisation —
   choose **No**. The appliance configures itself, and Imager's settings do not
   apply to it.
6. Wait. Writing and verifying takes ten to fifteen minutes on a typical card.

When Imager says it is done, eject the card.

> balenaEtcher also works if you already use it. Both are open source. Imager is
> recommended because it verifies what it wrote and is maintained by the board's
> own vendor.

**If your tool cannot read `.xz`** — some older writers, including
Win32DiskImager, only take a plain `.img` — unpack it first and write the
result. You need 8.3 GiB of free space for an unpacked image.

| | |
| --- | --- |
| Windows | [7-Zip](https://www.7-zip.org/): right-click the file, **7-Zip → Extract Here** |
| macOS, Linux | `xz -d <the file you downloaded>.img.xz` |

Note that the `.sha256` file covers the **compressed** download, so check it
before unpacking — afterwards it no longer matches anything you have.

### On a Linux machine with no desktop

If you have no graphical session, write the card from a shell. There is no
undo and no confirmation prompt: the command overwrites whatever you name,
immediately and completely.

```bash
lsblk -o NAME,SIZE,TYPE,MOUNTPOINT,MODEL
```

Find your card by **size and model** — not by the letter, which changes between
plugs. It is the whole disk (`/dev/sdX`, `/dev/mmcblk0`), never a partition
(`/dev/sdX1`). Unmount anything the desktop auto-mounted, then:

```bash
IMG=<the file you downloaded>.img.xz   # the exact names are in the table above
xz -dc "$IMG" | sudo dd of=/dev/sdX bs=4M conv=fsync status=progress
sudo sync
```

`dd` does not verify. Read the card back and compare it against the image,
which is what Imager does for you. The card is larger than the image, so the
comparison is bounded by the image's own uncompressed length:

```bash
xz -dc "$IMG" | sudo cmp -n "$(xz --robot --list "$IMG" \
        | awk -F'\t' '$1=="file" {print $5}')" - /dev/sdX
```

Silence means the card matches the image. Any output means it does not — write
it again before you boot it.

## 4. Start the appliance

In this order:

1. Card into the Pi.
2. **Ethernet cable** into the Pi and into your router.
3. Power last.

The first start takes two to three minutes: it grows the storage to fill your
card and sets up its identity. The activity LED flickers throughout. Leave it
alone until it settles.

If the growth does not finish, the Overview says so ("The root does not fill
the card") and the next start tries again; Diagnostics → Card resize names the
step that failed. On a medium larger than 2 TiB the storage grows to 2 TiB: the
image's partition table (MBR) cannot address more.

### Why the cable is not optional

There is no way to put WLAN credentials on the card before the first start. The
appliance has to be reachable over Ethernet first, and you set up WLAN from its
web interface afterwards — see [Network](network.md).

## 5. Find it and sign in

Continue with [First start](first-start.md): open
`http://ems-solarflow.local:8088`, create the password, and the
[Overview](overview.md)'s next steps take it from there.

## Warnings and common problems

| What you see | What it usually is |
| --- | --- |
| Imager reports a verification error | A failing card or reader. Try another card |
| No activity LED at all | Power supply, or the card is not seated |
| LED flickers, but nothing on the network after five minutes | The cable, or the switch port. Try another port |
| It was on the network, then vanished | The first start brings services up in stages and the page appears only at the end. Wait two minutes |

## Recovery or next steps

- The page does not answer → [When it stops working](recovery.md)
- The page answers → [First start](first-start.md)

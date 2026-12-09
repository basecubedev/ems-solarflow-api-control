# Troubleshooting

Start with the Admin Console if you installed EMS through the recommended path.

## Start here

1. Open the Admin Console.
2. Read the **Overview**: it says whether everything is in order and what needs
   doing, with the way out of each finding.
3. Open **Diagnostics** and run the checks.
4. Follow the shown warning or next step.

The Admin Console runs at `http://127.0.0.1:8090` on the machine where you
installed it. If it runs on another LAN host, use that host's IP instead.

If you installed with Docker Bootstrap before v0.11.0, the Docker command
sections below work as before; to manage the installation from the browser,
[move it to the Admin Console](docker-bootstrap.md#move-to-the-admin-console).

## Common problems

### The Admin Console does not open

Check that the Admin Console container is running.

If you used the installer, start it again from the EMS folder:

```bash
sh install-admin-console.sh
```

Then open:

```text
http://127.0.0.1:8090
```

If the Admin Console runs on another LAN host, use that host IP instead.

### Admin Console says the password file needs repair

The Admin Console and EMS Dashboard share `config/dashboard-auth.json`.

If this file is damaged, the Admin Console will not create a new password
automatically. Repair or remove the file on the EMS host, then reload the Admin
Console.

Do this only if you understand that removing the file resets the local
dashboard/admin password.

### Device discovery does not find my devices

Check that your EMS host is in the same local network as your devices.

The Admin Console uses host networking by default because this usually works
best for local discovery.

If you started with bridge mode, try the default mode again. `--force` is
needed: without it the installer keeps the existing bridge-mode
`docker-compose.admin.yml`:

```bash
sh install-admin-console.sh --force
```

Also check that the device is powered on and reachable from the LAN.

### The EMS dashboard is not reachable

Open the app at `http://<host-ip>:8090`. The EMS's own dashboard answers on
the host itself at `http://127.0.0.1:8080`; from another device it is reached
through the app.

- In the Admin Console, open the **Overview** and use **Open the dashboard**.
- Make sure the EMS container is running and healthy.
- If the page loads but has no data yet, wait for the first control cycle.

### EMS is running but values look wrong

Open **Diagnostics** in the Admin Console and press **Run the checks**. They
explain what EMS is reading and deciding.

Then check the basics:

- Grid meter type and IP address are correct.
- Device IP addresses and serial numbers are correct.
- The grid meter direction is right — import should read positive, export
  negative.
- Battery SOC is above the minimum SOC, so the battery is allowed to discharge.

### No output change / the inverter does not react

If targets look correct but the inverter output does not change:

- Run `emsctl.py diagnose` (Docker: `docker compose exec ems python3 emsctl.py
  diagnose`) and look for template placeholders; the startup log in `docker
  compose logs ems` says the same. While any placeholder is left (a template IP
  such as `198.51.100.100`, `YOUR_SN`, an unused second template device), EMS
  stays in safe mode: it calculates targets but does not write to hardware.
  Diagnose names every field that still needs your own value. Also check that
  `system.dry_run` is `false` and `system.enabled` is `true`. See
  [Safety](safety.md#when-ems-starts-writing).
- Make sure **only one controller** writes Zendure output limits. Do not run
  the Zendure app HEMS, another automation, or a second EMS at the same time.
- Check that the battery is above its minimum SOC.

### Backup or restore failed

- Use **Backups** in the Admin Console.
- Restore always shows a **preview** first; check it before you confirm.
- For an encrypted backup, enter the same password you used to create it. The
  password cannot be recovered.
- Keep backups in the default `data/backups/` folder so the Admin Console can
  find them.

See [Backup and restore](admin-backup-restore.md) for the full workflow.

### Update failed

- Use **Updates** in the Admin Console.
- Review what the update will do and leave **Back up first** on.
- After the update, run the checks under **Diagnostics** and review the result.
- If something looks wrong, restore the backup you made before the update.

See [Admin Maintenance](admin-maintenance.md).

### I need help

Create a support bundle and attach it to your report. It is redacted and does
not contain your passwords, tokens, or serial numbers.

A battery that stopped in frost: create the bundle after the cold night,
before you restart the EMS host, update the EMS or power-cycle the device if
you can. While a
pack is cold, the **Frost recorder** (on by default) keeps what the device
reported and every command the EMS sent it over the local API, and the bundle
carries that record (`frost-trace.jsonl`). It keeps it in RAM by default,
which a restart of the host loses, and under Docker also an update of the
EMS; for a record that survives both, choose
**Disk** on the dashboard's **Diagnose** page or under **Diagnostics &
logging** in the Admin console
([The frost trace](../technical/storage.md#the-frost-trace)).

Create it on the EMS host with the command in the section below, or signed in
to the app with **Support bundle** on its **Diagnostics** page, where **Help**
in the top bar leads (in the EMS's own copy on port 8080: its **Diagnose**
page, see [Diagnostics](dashboard/diagnostics.md#3--export)).

More help: [Getting help](../../README.md#getting-help) and the
[FAQ](faq.md).

## Shell checks on the host

Use these on the host of an installation if you are comfortable with shell
commands.

```bash
docker compose ps
docker compose logs -f ems
docker compose exec ems python3 emsctl.py diagnose
```

Create a redacted support bundle for a report:

```bash
docker compose exec ems python3 emsctl.py diagnose --support-bundle
```

The ZIP is written to `data/support/` next to your config, unless `--output`
names another path.

## Technical details

For command-level diagnostics and deeper failure analysis, see the
[technical troubleshooting reference](../technical/troubleshooting-reference.md).

# Docker Bootstrap (discontinued)

Docker Bootstrap installed the EMS from the shell with `install-docker.sh` or
`install-docker.ps1`, without the Admin Console. It is discontinued since
v0.11.0. The Admin Console and the EMS are one product: a new installation
starts with the [Admin Console](admin-console.md).

The two scripts stay in the repository and in every release: the Admin
Console runs `install-docker.sh` itself to prepare an EMS installation, and
`install-docker.ps1` stays beside it. Run by hand to start the EMS, they refuse
from v0.11.0 and point to the Admin Console installer.

## An existing installation keeps running

An installation made with Docker Bootstrap before v0.11.0 keeps running as it
is. The EMS controls as before, and its dashboard answers at
`http://127.0.0.1:8080`, or `http://<host-ip>:8080` from another machine.
To set up, update and back up from the browser, move it to the Admin Console.

## Move to the Admin Console

The Admin Console uses the same layout (`config/config.json`, `data/`,
`docker-compose.yml`), so it takes over an installation made with Docker
Bootstrap where it stands. Its installer needs Docker Engine with the Compose
v2 plugin, v2.24.0 or newer; see
[what the host needs](hardware-requirements.md#software).

1. In the folder with `docker-compose.yml`, run the Admin Console installer, as
   described in [Admin Console](admin-console.md). It adds its own
   `docker-compose.admin.yml` and leaves the EMS's files as they are.
2. Open `http://<host>:8090` and sign in with the dashboard password. The
   console finds the running installation and opens its maintenance pages;
   the dashboard's pages are part of it. If no sign-in page appears,
   `docker compose -f docker-compose.admin.yml ps` says whether the console
   came up.
3. From then on, update with **Updates** and back up with **Backups** in the
   console, and switch Analytics on or off on the **Features** tab of
   [Settings & devices](admin/maintenance.md#3--change-settings). The
   console's next EMS update publishes the EMS's own port on this host only
   ([published ports](../docker.md#published-ports)); the app is at port 8090.

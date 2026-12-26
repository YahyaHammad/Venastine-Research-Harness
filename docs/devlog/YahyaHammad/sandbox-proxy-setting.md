# The sandbox no longer receives the host's proxy settings

2026-12-26

**Decided:** a sandbox command gets this computer's proxy settings only if `sandbox_pass_proxy` is on, and only if it has
network access. The setting ships off, so Docker and Podman behave alike.

- **A setting, and `/config` warns when it is turned on.** The owner chose both. Behind a proxy, a networked command can
  need those settings, and a key in `config.yaml` is easy to find.
- **The warning does not ask.** This is a deviation from batch 84, where every authority key stops to confirm, and it is
  the owner's explicit choice for this key. The sentence a confirmation would have shown is printed beside the write
  instead. `config_edit.WARNED_KEYS` names the key, so no other one follows by accident.
- **It is still an authority key in the frozen posture.** No settings file, environment variable or tool call can turn it
  on, the banner and the badge say when it is on, and every preset sets it off, as with the backends.
- **A command without network access gets every proxy variable empty.** Docker's `config.json` and Podman's
  `containers.conf` can name a proxy for containers. A networked command keeps that, since someone wrote it for
  containers; a command without network cannot use it.
- **The probe records whether the CLI is Podman.** The podman-docker package installs Podman as `docker`, so the name
  does not say, and Docker refuses Podman's `--http-proxy` as an unknown flag.
- **The setting is for Podman only.** The owner's choice. Docker has its own setting for this, `proxies` in its
  `config.json`, and `config.yaml` points to it.
- **Podman is told either way**, `--http-proxy=true` or `=false`, so `http_proxy` in `containers.conf` does not decide
  what the harness's own setting says.

**Rejected:**

- **Never passing them, with no setting.** It is less code and was the first suggestion. Podman's own settings could name
  the proxy, but on Windows and macOS those are inside Podman's virtual machine, which is hard to find.
- **Passing the address without its user name and password.** A proxy that needs them would still refuse, and the harness
  would have to take addresses apart correctly.
- **Emptying the variables for networked commands too.** It would break a proxy somebody set up for containers on
  purpose.
- **Leaving the runtimes' own settings alone.** Every command would carry a setting it cannot use.
- **Making the setting work under Docker too.** One setting would cover both, but Docker would then have two ways to do
  the same thing. The cost of leaving it out is that turning it on changes nothing for someone on Docker.
- **Clearing the variables from Podman's own environment.** Podman uses them to download the image, and on Windows and
  macOS it reads them inside its virtual machine, not from the process the harness starts.

**Measured** with Podman 4.9.3 and Docker 29.10 on Linux, for a one-shot command, a background session and an interactive
shell. `--http-proxy` is in the source of Podman 2.0, 3.0, 4.9 and 5.7, and it held through `podman --remote`, which is
how Podman runs on Windows and macOS. Neither of those was run.

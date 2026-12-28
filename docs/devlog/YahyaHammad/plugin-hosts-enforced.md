# A plugin is held to the hosts it declares

2026-12-28

**Asked for:** the second of the three pull requests planned after the plugin system went in. A plugin names each host it
contacts and a project agrees to that list, but nothing stopped its code from reaching another address. ROADMAP_v4 §166
has the decisions in full, PN61 to PN66. The owner settled the first five from a written design on 2026-12-26.

**Decided:**

- **A plugin's container has no network, only one local address for each host** (owner). A process of the harness's,
  outside, makes each connection. It is told which of the declared hosts to connect to by number, so nothing the plugin
  sends can name another one. Libraries work unchanged, SSH and gRPC included.
- **The site name is checked without opening the encryption** (owner), because many sites share one address.
- **A name that leads into your own network is shown before you say yes** (owner). One that starts to later is refused,
  and you are asked again.
- **A project allows all of a plugin's hosts or none** (owner), as before.
- **Without a container, Linux enforces or refuses, and Windows and macOS warn in capitals** (owner).
- **`/plugin info` shows what was reached and refused,** and a failed call says what was refused, because a library only
  says "connection reset".
- **A `web` contact goes through your proxy when you have one.** Other kinds connect directly, since a proxy for web
  pages often refuses their ports.
- **The marketplace's CI runs a plugin's own tests under the same rule,** so one that needs an undeclared host fails
  before anyone installs it.

**Rejected:**

- **A relay container on a private network.** A plain one still reached a service on the host, and one relay can't tell
  apart two hosts on the same port.
- **An ordinary proxy.** Every library has to support it, and SSH and instrument protocols don't.
- **Firewall rules on addresses.** They need root, can't be set from Windows into Docker Desktop, and go stale when a
  host's address changes.
- **Not checking the site name.** A plugin could then ask a shared address for any other site there.
- **Opening the encryption.** The harness would see every key, and a plugin would have to trust its certificate.
- **Allowing a private address only for a host you typed.** A lab's own plugin couldn't name the lab's cluster.
- **Always allowing a private address.** An author could move a name onto your network after your yes.
- **Turning single contacts off, for now.** Every author would have to handle a half-working plugin. It can be added
  later without breaking one.
- **No contacts without a container.** It would shut out Windows users without Docker, who already accept a warning in
  capitals.
- **Only a warning everywhere without a container.** Linux would then enforce files but not hosts.
- **Closing quiet connections.** A watched job can say nothing for hours. There can be 64 at once instead.

**Measured** on Docker 29.10: the first call of a tool that contacts something takes 0.3 s longer, once a session. A
round trip gains 0.4 ms, and one connection carries about 300 MB/s.

**Tried by a plugin, in a container and as a process on Linux:** another address, a cloud metadata address, a service on
the same machine, IPv6, UDP, ping, a name it did not declare, and an allowed address asked for another site. Each was
refused.

**Not done:** Docker Desktop has not been tried, nor a contact that is an IPv6 address on a machine that has IPv6.

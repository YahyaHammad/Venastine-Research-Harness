# A guided installer: Quick setup, Full setup, and what's new after an update

2026-12-28

**Asked for:** the installer planned for Vigil, now, "since it would help users now and doesnt need vigil to be made", with
separate "full setup" and "quick setup" routes. ROADMAP_v4 §178 has the decisions in full, GI1 to GI20.

**Decided:**

- **It opens by itself on the first `--tui` launch with no provider,** once, and never without a terminal, in a hosted copy,
  in a checkout or after it was closed. Esc on any screen leaves today's app.
- **Quick setup takes a provider, a key or a sign-in, and a model.** Its last screen says what is on and off, and leads into
  Full setup, which walks through the settings by group with `/config`'s own list and editors.
- **Nothing is written before the last screen,** which lists every change. A key is saved when it is given.
- **After an update it opens only for an everyday or a security setting** that is new, or whose default moved under somebody
  who was using it.
- **`venastine --set name=value`** writes settings for a script, all of them or none, and refuses a security setting.

**Decided while building,** where the section left room:

- **The line-based CLI doesn't open it.** It has no screens. While no provider is set up it says so in one line, with
  `venastine --setup` as the way in. That line is the owner's, 2026-12-28.
- **A plain launch is not a setup.** Asked by the owner the same day: whatever the line-based CLI writes, the next `--tui`
  launch still opens the setup, and an update that came on a plain launch still has its menu there. Nothing had to change
  for it, since only the setup writes `setup.json`, and tests now run plain launches first.
- **An endpoint at a plain `http://` address counts as set up without a key.** That is what a model on this computer is.
- **Full setup walks through every group with an everyday setting,** three more than the section named, and each screen has
  "Skip the rest".
- **Another install's security settings are confirmed in one question,** each with its sentence. No still brings the others.
- **The setup and `/model` share the remembered model,** and the last one used is what opens. The owner chose this,
  2026-12-28, over the setup always winning: recency is the rule `/model` had already. `config.yaml` gets the pair too,
  because the line-based CLI reads only that.
- **A provider that is connected already can be picked without its key.**
- **Two updates in a row are told as one,** with the oldest value and the newest.

**Rejected:**

- **Running at the end of `install.sh`.** `curl | bash` leaves no keyboard to answer with, and npm's install shouldn't ask.
- **A separate wizard program.** A second terminal library, and a second set of editors to keep in step with `/config`.
- **Writing each choice as it is made.** Closing it half way would leave a half-made configuration, and a relaunch a screen.
- **A preset or a spend cap in Quick setup.** Both ask somebody to decide before they have seen the harness work.
- **A menu after every update.** Over the last 80 steps between releases it would have opened on 30, against 18 with this
  rule, and a menu with nothing worth reading teaches people to press Enter.
- **An answers file for scripts.** `config.yaml` is that already.
- **Offering this computer's own shell where no container program answers.** The check says that shell commands stay off.
- **Letting an error in a screen end the app,** which is what Textual does. The setup closes, the log has the error, and the
  app is there.

- **Teaching the line-based CLI to read the remembered model.** `/model` has never changed what a script runs on, and a
  scheduled run shouldn't follow the last thing somebody tried in the TUI.

**Not done:** it has been driven on Linux only, not on Windows (its WSL check included) or macOS. No real provider was signed
in to or asked for its models from the machine it was built on. Which providers list their models without a key
was not measured either, so the four named may not be all.
